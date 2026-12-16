import tempfile
import unittest
from pathlib import Path
from datetime import datetime,timezone,timedelta
from test_cp_drop_intake import screenshot,snapshot
from contributions_pet_ledger import PetLedger,stage_manual_pet
from contributions_review_ledger import ReviewLedger
from contributions_drop_catalogue import ItemCatalogue
from contributions_drop_intake import ManualIntake
from contributions_drop_intake_review import IntakeReview
from contributions_drop_roster import RosterSelection
from contributions_manual_drop import DropDraft

class PetLedgerTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger=ReviewLedger(Path(tmp.name)/"ledger.sqlite")
        self.pets=PetLedger(self.ledger)
        self.intake=ManualIntake(Path(tmp.name)/"intake.sqlite")
        self.review=IntakeReview(self.intake)
        self.snapshot=snapshot()
        self.identity=self.snapshot.identity(11)
        self.now=datetime.now(timezone.utc)
        self.start=self.now-timedelta(days=1)
        self.item=ItemCatalogue([]).resolve("pet:tzrek-jad")
    def submit(self,attachment,color,action):
        ident=self.intake.stage(DropDraft(1,self.item,attachment),RosterSelection(1),
                                self.snapshot,screenshot(color))["id"]
        self.review.review(ident,actor_id=3,staff_ids={3},action_id=action,decision="approve")
        return ident
    def manual(self,ident,at,**kwargs):
        args=dict(snapshot=self.snapshot,attestor_id=3,staff_ids={3},expected_revision=1,
                  acquired_at=at,program_started_at=self.start,proof_kind="new_acquisition",
                  distinct_reviewed=True)
        return stage_manual_pet(self.review,self.pets,ident,**(args|kwargs))
    def dink(self,source,at,**kwargs):
        args=dict(source=source,attestor_id=4,staff_ids={4},evidence_ref="pet-proof:"+source,
                  acquired_at=at,observed_at=self.now,program_started_at=self.start,
                  proof_kind="new_acquisition",distinct_reviewed=True)
        return self.pets.stage(self.identity,"pet:tzrek-jad",**(args|kwargs))
    def test_two_distinct_jad_pets(self):
        first=self.submit(99,"red",123)
        second=self.submit(100,"blue",124)
        a=self.manual(first,self.now-timedelta(hours=2))
        b=self.manual(second,self.now-timedelta(hours=1))
        self.assertNotEqual(a["event_key"],b["event_key"])
        self.assertEqual(a["points"]+b["points"],200)
        self.assertEqual(self.manual(first,self.now-timedelta(hours=2))["points"],0)
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)
    def test_historical_and_ownership(self):
        first=self.submit(99,"red",123)
        self.assertEqual(self.manual(first,self.start-timedelta(seconds=1))["status"],"historical_excluded")
        for proof in ("owned","reclaimed","metamorphosis"):
            with self.assertRaises(ValueError):
                self.manual(first,self.now-timedelta(hours=1),proof_kind=proof)
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],0)
    def test_manual_dink_duplicate(self):
        at=self.now-timedelta(hours=1)
        first=self.submit(99,"red",123)
        result=self.manual(first,at)
        with self.assertRaises(ValueError):
            self.dink("dink:12",at)
        linked=self.dink("dink:12",at,distinct_reviewed=False,same_event_key=result["event_key"])
        self.assertEqual(linked["status"],"existing_review")
        self.assertEqual(linked["points"],0)
        with self.assertRaises(ValueError):
            self.dink("dink:12",at-timedelta(minutes=1),distinct_reviewed=False,same_event_key=result["event_key"])
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM pet_acquisition_sources").fetchone()[0],2)
