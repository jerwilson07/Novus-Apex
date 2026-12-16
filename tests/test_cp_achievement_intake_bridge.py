import tempfile
import unittest
from datetime import datetime,timezone,timedelta
from pathlib import Path
from test_cp_drop_intake import screenshot,snapshot
from contributions_drop_catalogue import ItemCatalogue
from contributions_drop_intake import ManualIntake
from contributions_drop_intake_review import IntakeReview
from contributions_drop_ledger_bridge import stage_verified_achievement
from contributions_manual_drop import DropDraft
from contributions_drop_roster import RosterSelection
from contributions_review_ledger import ReviewLedger

class AchievementIntakeBridgeTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.intake=ManualIntake(Path(tmp.name)/"intake.sqlite")
        self.review=IntakeReview(self.intake)
        self.ledger=ReviewLedger(Path(tmp.name)/"ledger.sqlite")
        self.catalogue=ItemCatalogue([])
        self.snapshot=snapshot()
        self.now=datetime.now(timezone.utc)
    def submit(self,reward,owner=1,attachment=99,action=123):
        item=self.catalogue.resolve("reward:"+reward)
        ident=self.intake.stage(DropDraft(owner,item,attachment),RosterSelection(owner),
                                self.snapshot,screenshot("red" if owner==1 else "blue"))["id"]
        self.review.review(ident,actor_id=3,staff_ids={3},action_id=action,decision="approve")
        return ident
    def stage(self,ident,**kwargs):
        args=dict(attestor_id=3,staff_ids={3},expected_revision=1,snapshot=self.snapshot,
                  proof_kind="radiant_armour",historical=True)
        return stage_verified_achievement(self.review,self.ledger,ident,**(args|kwargs))
    def test_historical_and_repeat(self):
        ident=self.submit("radiant oathplate")
        with self.assertRaises(ValueError):
            self.stage(ident,proof_kind="single_sigil")
        with self.assertRaises(PermissionError):
            self.stage(ident,attestor_id=4,staff_ids={4})
        result=self.stage(ident)
        self.assertEqual(result["points"],200)
        self.assertFalse(result["newly_earned"])
        self.assertEqual(result["event_key"],"achievement:1:radiant-oathplate")
        self.assertEqual(self.stage(ident)["status"],"existing_review")
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_unlock_acquisitions").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)
    def test_new_acquisition(self):
        ident=self.submit("radiant oathplate",owner=2)
        with self.assertRaises(ValueError):
            self.stage(ident,historical=False)
        result=self.stage(ident,historical=False,proof_kind="all_five_sigils",
                          acquired_at=self.now-timedelta(hours=1),program_started_at=self.now-timedelta(days=1))
        self.assertTrue(result["newly_earned"])
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_unlock_acquisitions").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)
    def test_historical_exclusion(self):
        ident=self.submit("twisted ancestral kit")
        result=self.stage(ident,proof_kind="verified_unlock")
        self.assertEqual(result["status"],"historical_excluded")
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],0)
