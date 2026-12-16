import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from contributions_dink_review import VerifiedDropEvidence, queue_draft_drop
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID
from contributions_review_ledger import ReviewLedger
from contributions_valuation import CatalogueEntry, Quote

class DinkReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger=ReviewLedger(Path(self.tmp.name)/"review.sqlite3")
        self.now=1000
        self.snapshot=MembershipSnapshot({
            "schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":self.now,"complete":True,
            "roster":[{"wom_id":1,"rsn":"Main"},{"wom_id":2,"rsn":"Trial"},
                      {"wom_id":3,"rsn":"Trial alt"},{"wom_id":4,"rsn":"Unknown"}],
            "links":[{"wom_id":1,"discord_id":11,"primary":True},
                     {"wom_id":2,"discord_id":12,"primary":True},
                     {"wom_id":3,"discord_id":12,"primary":False}],
            "active_discord_ids":[11],"trial_discord_ids":[12],"ineligible_wom_ids":[]
        },now=self.now)
        self.event={"rsn":"trial","source":"fixture","items":[{"id":123,"quantity":1}],
                    "party":["main","trial","guest"],"party_status":"reported_unverified",
                    "reported_team_size":3}
        self.evidence=VerifiedDropEvidence("verified-event-1",2,"fixture",123,1,
            datetime.fromtimestamp(990,timezone.utc),
            (("main",1),("trial",2),("guest",None)),"fixture:proof",True,True)
        self.entry=CatalogueEntry(123,"fixture")
        self.quote=Quote(123,300_000_000,999,999)

    def queue(self,**kw):
        args=dict(ledger=self.ledger,observation=self.event,evidence=self.evidence,
                  snapshot=self.snapshot,entry=self.entry,quote=self.quote,now=self.now,
                  launch_at=datetime.fromtimestamp(900,timezone.utc))
        args.update(kw)
        return queue_draft_drop(**args)

    def test_pending_trial_allocation_and_replay_never_award(self):
        first=self.queue()
        self.assertEqual(first["status"],"pending")
        self.assertEqual(first["awards"],{11:150,12:150})
        self.assertEqual(self.ledger.totals(12)["points"],0)
        self.ledger=ReviewLedger(self.ledger.path)
        self.assertEqual(self.queue(),first)
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],1)
        with self.assertRaises(ValueError):
            self.ledger.decide(first["event_key"],"approve1",99,"approve",1,
                staff_ids={99},active_recipient_ids={11,12},
                approved_policy_versions={first["policy_version"]})
        self.assertEqual(self.ledger.totals(12)["points"],0)

    def test_unverified_claim_or_historical_membership_held(self):
        for field in ("claimed_reward","membership_at_event_verified"):
            self.assertEqual(self.queue(evidence=replace(self.evidence,**{field:False}))["status"],"needs_review")

    def test_unresolved_roster_not_guest_and_same_owner_alt_held(self):
        for name,wid in (("unknown",None),("trial alt",3)):
            proof=replace(self.evidence,party=(("main",1),("trial",2),(name,wid)))
            event=dict(self.event,party=["main","trial",name])
            self.assertEqual(self.queue(evidence=proof,observation=event)["status"],"needs_review")

    def test_missing_party_or_bad_valuation_held(self):
        self.assertEqual(self.queue(evidence=replace(self.evidence,party=()))["status"],"needs_review")
        self.assertEqual(self.queue(quote=None)["status"],"needs_review")
        self.assertEqual(self.queue(quote=Quote(123,300_000_000,1001,999))["status"],"needs_review")
        self.assertEqual(self.queue(observation=dict(self.event,reported_team_size=4))["status"],"needs_review")

    def test_duplicate_conflicting_evidence_cannot_replace_original(self):
        self.queue()
        with self.assertRaises(ValueError):
            self.queue(evidence=replace(self.evidence,evidence_ref="fixture:changed"))
        self.assertEqual(self.ledger.totals(11)["points"],0)


    def test_prelaunch_loot_never_queues(self):
        result=self.queue(launch_at=datetime.fromtimestamp(991,timezone.utc))
        self.assertEqual(result,{"status":"historical_excluded","awards":{}})
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],0)
