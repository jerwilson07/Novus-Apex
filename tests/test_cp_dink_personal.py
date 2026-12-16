import tempfile
import unittest
import time
from pathlib import Path
from datetime import datetime,timezone,timedelta
from test_cp_drop_intake import screenshot,snapshot
from contributions_drop_catalogue import ItemCatalogue
from contributions_drop_intake import ManualIntake
from contributions_drop_intake_review import IntakeReview
from contributions_dink_personal import PersonalDinkRouter,personal_keys
from contributions_pet_ledger import PetLedger,stage_manual_pet
from contributions_review_ledger import ReviewLedger
from dink_feed_ingress import ObservationQueue

class PersonalRoutingTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.queue=ObservationQueue(root/"dink_feed_observations.sqlite3")
        self.intake=ManualIntake(root/"intake.sqlite")
        self.review=IntakeReview(self.intake)
        self.router=PersonalDinkRouter(self.intake)
        self.catalogue=ItemCatalogue([])
        self.snapshot=snapshot()
        self.ledger=ReviewLedger(root/"ledger.sqlite")
        self.pets=PetLedger(self.ledger)
        self.now=int(time.time())
        self.event={"status":"membership_matched_unverified_origin","rsn":"alice","wom_id":11}
    def test_repeat_pet_and_original_source(self):
        event=dict(self.event,type="PET")
        self.queue.record(event,{"petName":"Tzrek-jad"},screenshot("red"),now=self.now)
        self.queue.record(event,{"petName":"Tzrek-jad"},screenshot("blue"),now=self.now)
        key="pet:tzrek-jad"
        for i in (1,2):
            result=self.router.route(self.queue,i,key,self.snapshot,self.catalogue)
            self.assertEqual(result["state"],"staged")
            self.assertEqual(self.router.route(self.queue,i,key,self.snapshot,self.catalogue),result)
            ident=result["intake_id"]
            self.review.review(ident,actor_id=3,staff_ids={3},action_id=100+i,decision="approve")
            now=datetime.fromtimestamp(self.now,timezone.utc)
            staged=stage_manual_pet(self.review,self.pets,ident,snapshot=self.snapshot,attestor_id=3,staff_ids={3},
                expected_revision=1,acquired_at=now-timedelta(seconds=i),program_started_at=now-timedelta(days=1),
                proof_kind="new_acquisition",distinct_reviewed=True)
            self.assertEqual(staged["points"],100)
        with self.ledger.transaction() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT source_ref FROM pet_acquisition_sources ORDER BY source_ref")],["dink:1","dink:2"])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)
    def test_permanent_duplicate(self):
        event=dict(self.event,type="COLLECTION")
        self.queue.record(event,{"itemName":"Infernal cape"},screenshot("red"),now=self.now)
        self.queue.record(event,{"itemName":"Infernal cape"},screenshot("blue"),now=self.now)
        a=self.router.route(self.queue,1,"reward:infernal cape",self.snapshot,self.catalogue)
        b=self.router.route(self.queue,2,"reward:infernal cape",self.snapshot,self.catalogue)
        self.assertEqual(b,{"state":"duplicate_candidate","intake_id":a["intake_id"]})
    def test_exact_classification(self):
        self.assertEqual(personal_keys({"type":"COLLECTION","extra":{"itemName":"Purifying sigil"}}),())
        self.assertEqual(personal_keys({"type":"COMBAT_ACHIEVEMENT","extra":{"justCompletedTier":"Grandmaster"}}),("reward:grandmaster ca",))
        self.assertEqual(personal_keys({"type":"PET","extra":{"petName":"Unknown"}}),())
        self.assertEqual(personal_keys({"type":"CHAT","extra":{"achievement":"radiant oathplate","evidence":"creation_game_message"}}),("reward:radiant oathplate",))
