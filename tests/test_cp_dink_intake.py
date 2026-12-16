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
from contributions_dink_intake import DinkIntakeRouter
from contributions_drop_roster import RosterSelection
from contributions_review_ledger import ReviewLedger
from contributions_valuation import CatalogueEntry,Quote
from dink_feed_ingress import ObservationQueue

class DinkIntakeTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.queue=ObservationQueue(root/"dink_feed_observations.sqlite3")
        self.intake=ManualIntake(root/"intake.sqlite")
        self.review=IntakeReview(self.intake)
        self.router=DinkIntakeRouter(self.intake)
        self.catalogue=ItemCatalogue([{"id":20997,"name":"Twisted bow"}])
        self.snapshot=snapshot()
        self.ledger=ReviewLedger(root/"ledger.sqlite")
        self.registry=EventRegistry(root/"ledger.sqlite")
        self.now=int(time.time())
        self.event={"status":"membership_matched_unverified_origin","type":"LOOT","rsn":"alice","wom_id":11}
    def record(self,party=None):
        extra={"items":[{"id":20997,"quantity":1}]}
        if party is not None:
            extra["party"]=party
        self.queue.record(self.event,extra,screenshot("red"),now=self.now)
    def route(self):
        return self.router.route(self.queue,1,20997,self.snapshot,self.catalogue)
    def test_automatic_shared_review(self):
        self.record(["alice","bob"])
        result=self.route()
        self.assertEqual(result["state"],"staged")
        self.assertEqual(self.route(),result)
        ident=result["intake_id"]
        self.review.review(ident,actor_id=3,staff_ids={3},action_id=123,decision="approve")
        now=datetime.fromtimestamp(self.now,timezone.utc)
        staged=stage_verified_drop(self.review,self.ledger,self.registry,ident,
            attestor_id=3,staff_ids={3},expected_revision=1,snapshot=self.snapshot,
            entry=CatalogueEntry(20997,"cox"),quote=Quote(20997,300_000_000,self.now,self.now),
            recipient="alice",clan=RosterSelection(1,(2,)).resolve(self.snapshot),
            occurred_at=now-timedelta(minutes=1),program_started_at=now-timedelta(days=1),
            distinct_reviewed=True)
        self.assertEqual(staged["awards"],{1:150,2:150})
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT source_ref FROM canonical_drop_sources").fetchone()[0],"dink:1:20997")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)
    def test_missing_party_held(self):
        self.record()
        self.assertEqual(self.route()["state"],"held")
    def test_unknown_guest_held(self):
        self.record(["alice","bob","unknown"])
        self.assertEqual(self.route()["state"],"held")

    def test_resolve_held_with_verified_guest(self):
        self.record(["alice","bob","unknown"])
        self.assertEqual(self.route()["state"],"held")
        args=dict(actor_id=3,staff_ids={3},member_ids=(1,2),guest_names=("unknown",))
        with self.assertRaises(ValueError):
            self.router.resolve_held(self.queue,1,20997,self.snapshot,self.catalogue,**(args|{"guest_names":("bob",)}))
        with self.assertRaises(PermissionError):
            self.router.resolve_held(self.queue,1,20997,self.snapshot,self.catalogue,**(args|{"staff_ids":set()}))
        result=self.router.resolve_held(self.queue,1,20997,self.snapshot,self.catalogue,**args)
        self.assertEqual(result["state"],"staged")
        claim=self.intake.evidence(result["intake_id"])["claim"]
        self.assertEqual(claim["party_size"],3)
        self.assertEqual(claim["guest_count"],1)
        self.assertEqual(self.route(),result)
        import sqlite3
        with sqlite3.connect(self.intake.path) as db:
            self.assertEqual(db.execute("SELECT actor_id,guests_json FROM dink_party_resolutions").fetchone(),(3,'["unknown"]'))
