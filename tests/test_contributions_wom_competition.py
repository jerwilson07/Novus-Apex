import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from datetime import datetime,timezone
from contributions_policy import GUILD_ID
from contributions_membership import MembershipSnapshot
from contributions_review_ledger import ReviewLedger
from contributions_wom_competition import VerifiedCompetition,queue_competition

class WOMCompetitionTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger=ReviewLedger(Path(tmp.name)/"review.sqlite3")
        self.now=2000
        self.snapshot=MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":self.now,"complete":True,
            "roster":[{"wom_id":1,"rsn":"Main"},{"wom_id":2,"rsn":"Alt"},
                      {"wom_id":3,"rsn":"Trial"},{"wom_id":4,"rsn":"Third"},
                      {"wom_id":5,"rsn":"Unknown"}],
            "links":[{"wom_id":1,"discord_id":10,"primary":True},{"wom_id":2,"discord_id":10,"primary":False},
                     {"wom_id":3,"discord_id":20,"primary":True},{"wom_id":4,"discord_id":30,"primary":True}],
            "active_discord_ids":[10,30],"trial_discord_ids":[20],"ineligible_wom_ids":[]},now=self.now)
        self.event=VerifiedCompetition(42,"botw","standard_boss",
            datetime.fromtimestamp(1900,timezone.utc),((1,50),(3,10),(4,9),(5,40)),
            frozenset({1}),"wom:verified:42",True,True)

    def queue(self,event=None):
        return queue_competition(self.ledger,event or self.event,self.snapshot,now=self.now,
                                 launch_at=datetime.fromtimestamp(1800,timezone.utc))

    def test_winner_not_stacked_trial_and_minimum_participation(self):
        result=self.queue()
        self.assertEqual([(r["discord_id"],r["points"]) for r in result["queued"]],[(10,50),(20,25)])
        self.assertEqual(result["held"],[{"wom_id":5,"reason":"unresolved roster identity"}])
        self.assertEqual(self.queue(),result)
        self.assertEqual(self.ledger.totals(10)["points"],0)
        with self.assertRaises(ValueError):
            self.ledger.decide("competition:42:10","test:approval",99,"approve",1,
                staff_ids={99},active_recipient_ids={10},approved_policy_versions={"council-draft-2026-12-14"})

    def test_all_botw_boss_types_and_rotw_enforce_exact_minimum(self):
        for offset,activity,kind,minimum in (
                (1,"botw","standard_boss",10),
                (2,"botw","long_or_wave_boss",10),
                (3,"rotw","raid",5)):
            with self.subTest(activity=activity,content_type=kind):
                event=replace(self.event,competition_id=42+offset,activity=activity,content_type=kind,
                    participants=((1,minimum+1),(3,minimum),(4,minimum-1)))
                result=self.queue(event)
                self.assertEqual([(r["discord_id"],r["points"]) for r in result["queued"]],
                                 [(10,50),(20,25)])
                self.assertEqual(self.queue(event),result)
                self.assertEqual(self.ledger.totals(20)["points"],0)

    def test_multiple_positive_accounts_held_without_double_credit(self):
        result=self.queue(replace(self.event,participants=self.event.participants+((2,10),)))
        self.assertEqual([r["discord_id"] for r in result["queued"]],[20])
        self.assertIn({"discord_id":10,"reason":"multiple participating accounts"},result["held"])

    def test_low_kc_does_not_create_unnecessary_review_or_hide_alt_conflicts(self):
        event=replace(self.event,participants=((1,50),(2,1),(3,10),(4,9),(5,9)),
                      historical_wom_ids=frozenset({1,3}))
        result=self.queue(event)
        self.assertEqual([(r["discord_id"],r["points"]) for r in result["queued"]],[(20,25)])
        # The qualifying winner plus a sub-minimum linked alt is still held.
        self.assertEqual(result["held"],[{"discord_id":10,"reason":"multiple participating accounts"}])
        self.assertEqual(self.queue(event),result)

    def test_incomplete_future_duplicate_and_invalid_winner(self):
        self.assertEqual(self.queue(replace(self.event,complete=False))["status"],"needs_review")
        self.assertEqual(self.queue(replace(self.event,membership_at_event_verified=False))["status"],"needs_review")
        for event in (replace(self.event,ended_at=datetime.fromtimestamp(2001,timezone.utc)),
                      replace(self.event,participants=((1,30),(1,40))),
                      replace(self.event,winner_wom_ids=frozenset({99})),
                      replace(self.event,activity="rotw")):
            with self.assertRaises(ValueError):
                self.queue(event)


    def test_prelaunch_competition_never_queues(self):
        result=queue_competition(self.ledger,self.event,self.snapshot,now=self.now,
                                 launch_at=datetime.fromtimestamp(1901,timezone.utc))
        self.assertEqual(result,{"status":"historical_excluded","queued":[],"held":[]})
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],0)
