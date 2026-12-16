import tempfile
import unittest
from pathlib import Path
from datetime import datetime,timezone
from contributions_review_ledger import ReviewLedger

class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"review.sqlite3"
        self.db=ReviewLedger(self.path)
        self.at=datetime(2026,12,12,tzinfo=timezone.utc)
        self.db.submit("dink:one",10,"drops",self.at,{10:30,20:30},"test-policy","fixture:proof")
    def decision(self,action="approve",aid="a",actor=99,revision=1,**kw):
        opts={"staff_ids":{10,20,99},"active_recipient_ids":{10,20},"approved_policy_versions":{"test-policy"}}
        opts.update(kw)
        return self.db.decide("dink:one",aid,actor,action,revision,**opts)
    def test_pending_zero_atomic_approval_replay_and_reversal(self):
        self.assertEqual(self.db.totals(10)["points"],0)
        self.assertEqual(self.decision(),"approved")
        self.assertEqual(self.db.totals(10)["points"],30)
        self.assertEqual(self.db.totals(20)["points"],30)
        self.db=ReviewLedger(self.path)
        self.assertEqual(self.decision(),"duplicate")
        self.assertEqual(self.db.totals(10)["points"],30)
        self.assertEqual(self.decision("reverse","b",reason="Duplicate evidence identified"),"reversed")
        self.assertEqual(self.db.totals(10)["points"],0)
        self.assertEqual(self.db.totals(20)["points"],0)
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],4)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM reviewed_actions").fetchone()[0],2)
    def test_reject_self_approval_unapproved_policy_and_departed_member(self):
        for actor in (10,20,77):
            with self.assertRaises(PermissionError):
                self.decision(actor=actor)
        with self.assertRaises(ValueError):
            self.decision(approved_policy_versions=set())
        with self.assertRaises(ValueError):
            self.decision(active_recipient_ids={10})
        self.assertEqual(self.db.totals(10)["points"],0)
    def test_correction_revision_and_replay(self):
        self.assertEqual(self.decision("correction","a",reason="Missing proof"),"correction")
        self.assertEqual(self.db.correct("dink:one",10,1,{10:25},"test-policy","fixture:updated"),2)
        with self.assertRaises(ValueError):
            self.decision("approve","b",revision=1)
        self.assertEqual(self.decision("approve","b",revision=2),"approved")
        self.assertEqual(self.db.totals(10)["points"],25)
        self.assertEqual(self.db.totals(20)["points"],0)
        with self.db.transaction() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM reviewed_proposals").fetchone()[0],2)
    def test_denial_and_conflicting_source_event(self):
        self.assertEqual(self.decision("deny","a",reason="Invalid evidence"),"denied")
        self.assertEqual(self.db.submit("dink:one",10,"drops",self.at,{10:30,20:30},"test-policy","fixture:proof"),"denied")
        with self.assertRaises(ValueError):
            self.db.submit("dink:one",10,"drops",self.at,{10:300},"test-policy","fixture:proof")
        self.assertEqual(self.db.totals(10)["points"],0)
