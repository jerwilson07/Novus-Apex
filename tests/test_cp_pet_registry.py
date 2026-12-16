import tempfile
import unittest
from pathlib import Path
from test_cp_drop_intake import screenshot,snapshot
from contributions_drop_catalogue import ItemCatalogue,SearchItem
from contributions_drop_intake import ManualIntake,DuplicateProof
from contributions_drop_intake_review import IntakeReview
from contributions_drop_roster import RosterSelection
from contributions_manual_drop import DropDraft
from contributions_pet_registry import PETS,pet_key,pet_points

class PetRegistryTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store=ManualIntake(Path(tmp.name)/"intake.sqlite")
        self.review=IntakeReview(self.store)
        self.catalogue=ItemCatalogue([])
        self.snapshot=snapshot()
    def stage(self,item,attachment,color,selection=None):
        return self.store.stage(DropDraft(1,item,attachment),selection or RosterSelection(1),self.snapshot,screenshot(color))
    def test_named_pets(self):
        self.assertEqual(len(PETS),65)
        self.assertEqual(pet_points(pet_key("Orion")),100)
        self.assertEqual(pet_points(pet_key("Soup")),50)
        self.assertEqual(self.catalogue.search("Olmlet")[0].key,"pet:olmlet")
        self.assertIsNone(self.catalogue.resolve("reward:pvm pet"))
        with self.assertRaises(ValueError):
            pet_points("pet:cat")
    def test_distinct_pet_evidence_not_permanent_reward(self):
        item=self.catalogue.resolve("pet:olmlet")
        first=self.stage(item,99,"red")
        self.assertEqual(self.stage(item,99,"red")["id"],first["id"])
        second=self.stage(item,100,"blue")
        self.assertNotEqual(first["id"],second["id"])
        with self.assertRaises(DuplicateProof):
            self.stage(item,101,"red")
        with self.assertRaises(ValueError):
            self.stage(item,102,"green",RosterSelection(1,(2,)))
        with self.assertRaises(ValueError):
            self.stage(SearchItem("pet:olmlet","Olmlet",reward="skilling pet"),103,"green")
    def test_permanent_reservation_survives_review(self):
        item=self.catalogue.resolve("reward:radiant oathplate")
        first=self.stage(item,99,"red")
        self.review.review(first["id"],actor_id=3,staff_ids={3},action_id=900,decision="request_proof",reason="More evidence")
        with self.assertRaises(DuplicateProof):
            self.stage(item,100,"blue")
        self.review.add_proof(first["id"],owner_id=1,attachment_id=101,data=screenshot("green"))
        self.review.review(first["id"],actor_id=3,staff_ids={3},action_id=901,decision="approve",expected_revision=2)
        with self.assertRaises(DuplicateProof):
            self.stage(item,102,"blue")
