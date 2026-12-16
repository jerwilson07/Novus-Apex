import tempfile
import time
import unittest
from pathlib import Path
from datetime import datetime,timezone,timedelta
from test_cp_drop_intake import screenshot,snapshot
from contributions_drop_catalogue import ItemCatalogue
from contributions_drop_intake import ManualIntake
from contributions_drop_intake_review import IntakeReview
from contributions_drop_correlation import EventRegistry,source_ref
from contributions_drop_ledger_bridge import stage_verified_drop
from contributions_manual_drop import DropDraft
from contributions_drop_roster import RosterSelection
from contributions_ranking_preview import Participant,load_draft
from contributions_review_ledger import ReviewLedger
from contributions_valuation import CatalogueEntry,Quote

class DropBridgeTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.intake=ManualIntake(Path(tmp.name)/"intake.sqlite")
        self.review=IntakeReview(self.intake)
        path=Path(tmp.name)/"ledger.sqlite"
        self.ledger=ReviewLedger(path)
        self.registry=EventRegistry(path)
        self.item=ItemCatalogue([{"id":20997,"name":"Twisted bow"}]).resolve("item:20997")
        self.selection=RosterSelection(1,(2,),1)
        self.snapshot=snapshot()
        self.clan=self.selection.resolve(self.snapshot)
        self.now=datetime.now(timezone.utc)
        self.id=self.stage_intake(99,"red",123)
        t=int(time.time())
        self.args=dict(attestor_id=3,staff_ids={3},expected_revision=1,snapshot=self.snapshot,
            entry=CatalogueEntry(20997,"Chambers of Xeric"),quote=Quote(20997,1_000_000_000,t,t),
            recipient="alice",clan=self.clan,guests=(Participant("guest",None,True),),
            occurred_at=self.now-timedelta(minutes=1),program_started_at=self.now-timedelta(days=1),
            distinct_reviewed=True)

    def stage_intake(self,attachment,color,action):
        ident=self.intake.stage(DropDraft(1,self.item,attachment),self.selection,self.snapshot,screenshot(color))["id"]
        self.review.review(ident,actor_id=3,staff_ids={3},action_id=action,decision="approve")
        return ident

    def stage(self,ident=None,**changes):
        return stage_verified_drop(self.review,self.ledger,self.registry,ident or self.id,**(self.args|changes))

    def test_proposal_cap_and_replay(self):
        result=self.stage()
        key=result["event_key"]
        self.assertEqual(result["awards"],{1:250,2:250})
        self.assertEqual(result["state"],"pending")
        retained=self.ledger.drop_valuation(key)
        self.assertEqual(retained["effective_gp"],1_000_000_000)
        self.assertEqual(retained["team_size"],3)
        self.assertEqual(self.stage(quote=None)["status"],"existing_review")
        self.assertEqual(self.ledger.drop_valuation(key),retained)
        with self.assertRaises(ValueError):
            self.ledger.decide(key,"draft-approval",4,"approve",1,staff_ids={4},
                               active_recipient_ids={1,2},approved_policy_versions={load_draft()["version"]})
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)

    def test_cross_source_duplicate(self):
        result=self.stage()
        key=result["event_key"]
        linked=self.registry.reserve(source_ref("dink",12,20997),item_id=20997,recipient_wom_id=11,
            recipient_discord_id=1,attestor_id=4,staff_ids={4},same_event_key=key)
        self.assertEqual(linked["event_key"],key)
        second=self.stage_intake(100,"blue",124)
        duplicate=self.stage(second,distinct_reviewed=False,same_event_key=key,quote=None)
        self.assertEqual(duplicate["status"],"existing_review")
        self.assertEqual(duplicate["awards"],{})
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM canonical_drop_sources").fetchone()[0],3)

    def test_reject_unverified_or_inconsistent(self):
        with self.assertRaises(PermissionError):
            self.stage(attestor_id=4,staff_ids={4})
        with self.assertRaises(ValueError):
            self.stage(guests=())
        with self.assertRaises(ValueError):
            self.stage(quote=None)
        with self.assertRaises(ValueError):
            self.stage(distinct_reviewed=False)
        with self.assertRaises(ValueError):
            self.stage(occurred_at=self.now+timedelta(days=1))
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],0)
