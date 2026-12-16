import tempfile
import unittest
import time
from pathlib import Path
from datetime import datetime,timezone,timedelta
from test_cp_drop_intake import screenshot,snapshot
from contributions_drop_catalogue import ItemCatalogue
from contributions_drop_intake import ManualIntake
from contributions_drop_intake_review import IntakeReview
from contributions_drop_correlation import EventRegistry
from contributions_drop_ledger_bridge import stage_verified_drop
from contributions_dink_bridge import read_observation,stage_verified_dink_drop
from contributions_manual_drop import DropDraft
from contributions_drop_roster import RosterSelection
from contributions_ranking_preview import Participant
from contributions_review_ledger import ReviewLedger
from contributions_valuation import CatalogueEntry,Quote
from dink_feed_ingress import ObservationQueue

class DinkBridgeTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.queue=ObservationQueue(root/"dink_feed_observations.sqlite3")
        self.ledger=ReviewLedger(root/"ledger.sqlite")
        self.registry=EventRegistry(root/"ledger.sqlite")
        self.intake=ManualIntake(root/"intake.sqlite")
        self.review=IntakeReview(self.intake)
        self.snapshot=snapshot()
        self.selection=RosterSelection(1,(2,),1)
        self.now=int(time.time())
        self.data=screenshot("red")
        event={"status":"membership_matched_unverified_origin","type":"LOOT","rsn":"alice","wom_id":11}
        self.queue.record(event,{"items":[{"id":20997,"quantity":1,"priceEach":1}],
            "party":["alice","bob","guest"]},self.data,now=self.now)
        self.obs=read_observation(self.queue,1)
        self.args=dict(snapshot=self.snapshot,entry=CatalogueEntry(20997,"cox"),
            quote=Quote(20997,300_000_000,self.now,self.now),clan=self.selection.resolve(self.snapshot),
            guests=(Participant("guest",None,True),),attestor_id=3,staff_ids={3},
            occurred_at=datetime.fromtimestamp(self.now-60,timezone.utc),
            program_started_at=datetime.fromtimestamp(self.now-86400,timezone.utc),
            expected_digest=self.obs["digest"],distinct_reviewed=True)
    def stage(self,**changes):
        return stage_verified_dink_drop(self.queue,self.ledger,self.registry,1,**(self.args|changes))
    def test_shared_allocation_and_archive(self):
        result=self.stage()
        self.assertEqual(result["awards"],{1:100,2:100})
        record=self.ledger.drop_valuation(result["event_key"])
        self.assertEqual(record["team_size"],3)
        self.assertEqual(record["effective_gp"],300_000_000)
        self.assertEqual(self.stage(quote=None)["status"],"existing_review")
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT screenshot FROM dink_review_archive").fetchone()[0],self.data)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)
    def test_manual_duplicate(self):
        result=self.stage()
        item=ItemCatalogue([{"id":20997,"name":"Twisted bow"}]).resolve("item:20997")
        ident=self.intake.stage(DropDraft(1,item,99),self.selection,self.snapshot,self.data)["id"]
        self.review.review(ident,actor_id=4,staff_ids={4},action_id=123,decision="approve")
        args={k:v for k,v in self.args.items() if k!="expected_digest"}
        args.update(attestor_id=4,staff_ids={4},distinct_reviewed=False,same_event_key=result["event_key"],
                    expected_revision=1,recipient="alice",quote=None)
        linked=stage_verified_drop(self.review,self.ledger,self.registry,ident,**args)
        self.assertEqual(linked["status"],"existing_review")
        self.assertEqual(linked["event_key"],result["event_key"])
        self.assertEqual(linked["awards"],{})
    def test_invalid_proof_or_party(self):
        with self.assertRaises(ValueError):
            self.stage(expected_digest="wrong")
        with self.assertRaises(PermissionError):
            self.stage(attestor_id=2,staff_ids={2})
        with self.assertRaises(ValueError):
            self.stage(clan=(self.args["clan"][1],))
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],0)
