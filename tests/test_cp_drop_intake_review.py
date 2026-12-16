import tempfile
import unittest
from pathlib import Path
from test_cp_drop_intake import screenshot,snapshot
from contributions_drop_catalogue import ItemCatalogue
from contributions_drop_intake import ManualIntake
from contributions_drop_intake_review import IntakeReview
from contributions_manual_drop import DropDraft
from contributions_drop_roster import RosterSelection

class IntakeReviewTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.intake=ManualIntake(Path(tmp.name)/"intake.sqlite")
        item=ItemCatalogue([{"id":20997,"name":"Twisted bow"}]).resolve("item:20997")
        self.id=self.intake.stage(DropDraft(1,item,99),RosterSelection(1,(2,),1),snapshot(),screenshot("red"))["id"]
        self.review=IntakeReview(self.intake)
    def decide(self,decision,action=123,**kwargs):
        return self.review.review(self.id,**(dict(actor_id=3,staff_ids={3},action_id=action,decision=decision)|kwargs))
    def test_request_proof_and_revisions(self):
        with self.assertRaises(ValueError):
            self.decide("request_proof")
        result=self.decide("request_proof",reason="Show the end-of-raid scoreboard.")
        self.assertEqual(result["state"],"proof_requested")
        self.assertEqual(self.decide("request_proof",reason="Show the end-of-raid scoreboard.")["status"],"already_recorded")
        notices=self.review.pending_notifications()
        self.assertEqual(notices[0]["owner_id"],1)
        self.assertEqual(notices[0]["reason"],"Show the end-of-raid scoreboard.")
        self.assertTrue(self.review.record_notification(123,"sent"))
        self.assertFalse(self.review.record_notification(123,"sent"))
        self.assertEqual(self.review.pending_notifications(),[])
        with self.assertRaises(PermissionError):
            self.review.add_proof(self.id,owner_id=2,attachment_id=100,data=screenshot("blue"))
        with self.assertRaises(ValueError):
            self.review.add_proof(self.id,owner_id=1,attachment_id=100,data=screenshot("red"))
        result=self.review.add_proof(self.id,owner_id=1,attachment_id=100,data=screenshot("blue"))
        self.assertEqual(result["revision"],2)
        evidence=self.review.evidence_revision(self.id)
        self.assertEqual(evidence["screenshot"],screenshot("red"))
        self.assertEqual(evidence["additional_proof"][0]["screenshot"],screenshot("blue"))
        with self.assertRaises(ValueError):
            self.decide("approve",action=124)
        self.assertEqual(self.decide("approve",action=124,expected_revision=2)["state"],"ready_for_ledger")
    def test_deny_and_staff_gate(self):
        for actor in (1,2,4):
            with self.assertRaises(PermissionError):
                self.decide("approve",actor_id=actor,staff_ids={1,2,3})
        self.assertEqual(self.decide("deny",reason="Invalid proof")["state"],"denied")
        self.assertEqual(self.review.pending_notifications()[0]["reason"],"Invalid proof")
        with self.assertRaises(ValueError):
            self.decide("approve",action=124)
        self.assertEqual(self.intake.evidence(self.id)["screenshot"],screenshot("red"))
