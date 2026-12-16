import unittest
import json
from datetime import timedelta
from test_contributions_pb_observation import PBObservationTests
from contributions_pb_approval import approval_snapshot,encoded_snapshot
from contributions_pb_review import stage_pb

class PBReviewTests(unittest.TestCase):
    def setUp(self):
        self.f=PBObservationTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        row=self.f.row
        def unique(rows,limit):
            return rows[:limit]
        def ranks(rows):
            return enumerate(rows,1)
        capture=approval_snapshot(row,[],unique_results=unique,competition_ranked=ranks)
        digest,raw=encoded_snapshot(capture)
        self.row=dict(row,approval_snapshots=[{"digest":digest,"record_json":raw}])
        self.assertEqual(self.f.observe([self.row])["observed"],1)
        with self.f.ledger.transaction() as db:
            self.digest=db.execute("SELECT evidence_digest FROM reviewed_pb_observations WHERE pb_id=42").fetchone()[0]
        self.args=dict(now=int(self.f.now.timestamp()),launch_at=self.f.launch,
            acquired_at=self.f.launch+timedelta(hours=12),historical_member_ids=frozenset({10,20}),
            attestor_id=99,staff_ids={99},verified_evidence=True)
    def stage(self,**kwargs):
        return stage_pb(self.f.ledger,42,self.digest,self.f.snapshot,**(self.args|kwargs))
    def test_full_reward_per_person_and_idempotence(self):
        result=self.stage()
        self.assertEqual([(r["discord_id"],r["points"]) for r in result["queued"]],[(10,50),(20,50)])
        self.assertEqual(self.stage(),result)
        self.assertEqual(self.f.ledger.totals(10)["points"],0)
        with self.assertRaises(ValueError):
            self.f.ledger.decide("pb:42:10","fixture:approve",98,"approve",1,staff_ids={98},
                active_recipient_ids={10},approved_policy_versions={"council-draft-2026-12-14"})
    def test_historical_membership_and_self_review(self):
        self.assertEqual(self.stage(historical_member_ids=frozenset({10}))["held"],[20])
        with self.assertRaises(PermissionError):
            self.stage(attestor_id=10,staff_ids={10})
        self.assertEqual(self.stage(acquired_at=self.f.launch-timedelta(days=1))["status"],"historical_excluded")
    def test_changed_source_is_held(self):
        self.f.observe([dict(self.row,status="denied")])
        with self.assertRaises(ValueError):
            self.stage()
        with self.f.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],0)
