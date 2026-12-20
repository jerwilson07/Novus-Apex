import tempfile, unittest, sqlite3
from pathlib import Path
from datetime import datetime,timezone
from contributions_review_ledger import ReviewLedger
from contributions_trial_projection import ReadOnlyLedger
from contributions_migration_ledger_audit import inventory
from contributions_manual_web import MIGRATION_REWARDS

class LedgerAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"review.sqlite"
        self.ledger=ReviewLedger(self.path)
    def submit(self,key,category,awards,decision="approve"):
        self.ledger.submit(key,88,category,datetime.now(timezone.utc),awards,"draft","fixture")
        if decision:
            self.ledger.decide(key,"approve:"+key,99,"approve",1,staff_ids={99},active_recipient_ids=set(awards),approved_policy_versions={"draft"})
    def audit(self):
        before=self.path.read_bytes()
        with ReadOnlyLedger(self.path).transaction() as db:
            result=inventory(db,{10,20},MIGRATION_REWARDS,{**MIGRATION_REWARDS,"twisted ancestral kit":50})
        self.assertEqual(before,self.path.read_bytes())
        return result
    def test_empty_is_verified_empty(self):
        audit,holds=self.audit()
        self.assertEqual(audit["submissions"],0)
        self.assertEqual(audit["point_rows"],0)
        self.assertEqual(audit["integrity_issues"],0)
        self.assertEqual(holds,{})
    def test_only_unknown_unlocks_hold_affected_people(self):
        self.submit("legacy:fang:123","cosmetics",{10:100})
        self.submit("unknown:progression","progression",{20:50},None)
        self.submit("drop:fixture","drops",{10:100})
        self.submit("achievement:fang_ornament_kit:20","cosmetics",{20:100})
        self.submit("achievement:twisted_ancestral_kit:20","cosmetics",{20:50})
        self.submit("old:inactive","cosmetics",{30:50})
        audit,holds=self.audit()
        self.assertEqual(holds,{10:1,20:1})
        self.assertEqual((audit["canonical"],audit["excluded"],audit["noncanonical"],audit["other"]),(1,1,3,1))
        self.assertEqual(audit["net_cp"]["drops"],100)
        self.assertEqual(audit["integrity_issues"],0)
    def test_reversed_is_zero_and_not_overlap(self):
        self.submit("old:rev","cosmetics",{10:50})
        self.ledger.decide("old:rev","reverse:rev",99,"reverse",1,staff_ids={99},active_recipient_ids={10},reason="fixture")
        audit,holds=self.audit()
        self.assertEqual(holds,{})
        self.assertEqual(audit["net_cp"]["cosmetics"],0)
        self.assertEqual(audit["integrity_issues"],0)
        self.assertEqual(audit["point_rows"],2)
    def test_wrong_allocation_fails_integrity_audit(self):
        self.submit("old:malformed","cosmetics",{10:100})
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE reviewed_points SET points=101")
        audit,holds=self.audit()
        self.assertEqual(audit["integrity_issues"],1)
        self.assertEqual(holds,{10:1})
        self.assertEqual(audit["net_cp"]["cosmetics"],0)
