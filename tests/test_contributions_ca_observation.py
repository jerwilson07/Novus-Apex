import tempfile
import unittest
from pathlib import Path
from datetime import datetime,timezone
from contributions_policy import GUILD_ID
from contributions_membership import MembershipSnapshot
from contributions_review_ledger import ReviewLedger
from contributions_ca_observation import observe_ca

class CAObservationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger=ReviewLedger(Path(tmp.name)/"cp.sqlite3")
        self.launch=datetime.fromtimestamp(2000,timezone.utc)

    def snapshot(self,now,tier="grandmaster",wid=1):
        return MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":now,"complete":True,"roster":[{"wom_id":wid,"rsn":"Main"}],
            "links":[{"wom_id":wid,"discord_id":10,"primary":True}],
            "active_discord_ids":[10],"trial_discord_ids":[],"ineligible_wom_ids":[],
            "rank_evidence":[{"discord_id":10,"current_rank":"squire","completed_months":3,
                "held_skill_ranks":[],"ca_tier":tier,"prestige_wom_id":wid}]},now=now)

    def test_ca_rewards_stack_once_and_replay_preserves_first_observation(self):
        result=observe_ca(self.ledger,self.snapshot(1900),now=1900,launch_at=self.launch)
        self.assertEqual(result["queued"],2)
        with self.ledger.transaction() as db:
            rows=db.execute("SELECT event_key,occurred_at FROM reviewed_submissions ORDER BY event_key").fetchall()
            self.assertEqual(len(rows),2)
        replay=observe_ca(self.ledger,self.snapshot(2100),now=2100,launch_at=self.launch)
        self.assertEqual(replay["unchanged"],2)
        with self.ledger.transaction() as db:
            self.assertEqual([tuple(r) for r in db.execute("SELECT event_key,occurred_at FROM reviewed_submissions ORDER BY event_key")],[tuple(r) for r in rows])
        self.assertEqual(self.ledger.totals(10)["points"],0)
        with self.assertRaises(ValueError):
            self.ledger.decide("achievement:master_ca:10","try:1",99,"approve",1,
                staff_ids={99},active_recipient_ids={10},approved_policy_versions={"council-draft-2026-12-14"})

    def test_primary_change_is_held_and_stale_evidence_rejected(self):
        self.assertEqual(observe_ca(self.ledger,self.snapshot(2100,"master"),now=2100,launch_at=self.launch)["queued"],1)
        self.assertEqual(observe_ca(self.ledger,self.snapshot(2101,"master",2),now=2101,launch_at=self.launch)["held"],1)
        with self.assertRaises(ValueError):
            observe_ca(self.ledger,self.snapshot(2100),now=2221,launch_at=self.launch)
