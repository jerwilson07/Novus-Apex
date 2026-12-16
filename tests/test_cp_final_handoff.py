import tempfile
import unittest
import time
from datetime import datetime,timezone,timedelta
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from test_cp_drop_intake import screenshot,snapshot
from contributions_drop_catalogue import ItemCatalogue
from contributions_drop_intake import ManualIntake
from contributions_drop_intake_review import IntakeReview
from contributions_drop_publisher import PublicationQueue
from contributions_drop_ledger_bridge import stage_verified_drop
from contributions_drop_correlation import EventRegistry
from contributions_final_handoff import handoff
from contributions_manual_drop import DropDraft
from contributions_drop_roster import RosterSelection
from contributions_ranking_preview import Participant
from contributions_review_ledger import ReviewLedger
from contributions_valuation import CatalogueEntry,Quote
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID

class HandoffTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.intake=ManualIntake(root/"intake.sqlite")
        self.review=IntakeReview(self.intake)
        self.queue=PublicationQueue(self.review)
        self.ledger=ReviewLedger(root/"ledger.sqlite")
        self.registry=EventRegistry(root/"ledger.sqlite")
        self.snapshot=snapshot()
        self.selection=RosterSelection(1,(2,),1)
        self.data=screenshot("red")
        self.item=ItemCatalogue([{"id":20997,"name":"Twisted bow"}]).resolve("item:20997")
        self.now=datetime.now(timezone.utc)
        self.id=self.make_intake(99,self.data,44,123)
        ts=int(time.time())
        self.stage_args=dict(attestor_id=3,staff_ids={3},expected_revision=1,snapshot=self.snapshot,
          entry=CatalogueEntry(20997,"cox"),quote=Quote(20997,300_000_000,ts,ts),
          recipient="alice",clan=self.selection.resolve(self.snapshot),guests=(Participant("guest",None,True),),
          occurred_at=self.now-timedelta(minutes=1),program_started_at=self.now-timedelta(days=1),
          distinct_reviewed=True)
        self.key=stage_verified_drop(self.review,self.ledger,self.registry,self.id,**self.stage_args)["event_key"]
        self.attachment=NS(filename="proof.png",size=len(self.data),read=AsyncMock(return_value=self.data))
        self.message=NS(id=44,channel=NS(id=DROPS_CHANNEL_ID),author=NS(id=55),
                        attachments=[self.attachment],edit=AsyncMock())
        self.channel=NS(id=DROPS_CHANNEL_ID,guild=NS(id=GUILD_ID),
                        fetch_message=AsyncMock(return_value=self.message),send=AsyncMock())
        self.bot=NS(user=NS(id=55))
    def make_intake(self,attachment,data,message_id,action):
        ident=self.intake.stage(DropDraft(1,self.item,attachment),self.selection,self.snapshot,data)["id"]
        self.review.bind_card(ident,1,channel_id=DROPS_CHANNEL_ID,message_id=message_id,bot_id=55)
        self.review.review(ident,actor_id=3,staff_ids={3},action_id=action,decision="approve",
                           bound_card=(DROPS_CHANNEL_ID,message_id,55))
        return ident
    async def run_handoff(self,ident=None):
        return await handoff(self.queue,self.ledger,self.channel,self.bot,ident or self.id,1,self.key,
                             snapshot_provider=None,policy_provider=None)
    async def test_same_message_and_restart(self):
        self.assertEqual(await self.run_handoff(),"ready_for_final_review")
        card=self.ledger.pending_card(44)
        self.assertEqual(card["allocation"],{1:100,2:100})
        edit=self.message.edit.await_args.kwargs
        self.assertEqual(edit["embed"].image.url,"attachment://proof.png")
        self.assertNotIn("attachments",edit)
        self.assertEqual([b.label for b in edit["view"].children],["Approve","Deny"])
        self.assertNotIn("Guests",[f.name for f in edit["embed"].fields])
        self.assertEqual(await self.run_handoff(),"ready_for_final_review")
        self.channel.send.assert_not_awaited()
        self.assertEqual(self.ledger.pending_card(44)["original_embed"],card["original_embed"])
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_message_bindings").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)
    async def test_mismatched_proof_and_duplicate(self):
        self.attachment.read.return_value=screenshot("green")
        with self.assertRaises(ValueError):
            await self.run_handoff()
        self.assertIsNone(self.ledger.pending_card(44))
        second=self.make_intake(100,screenshot("blue"),45,124)
        with self.assertRaises(ValueError):
            await self.run_handoff(second)
        self.message.edit.assert_not_awaited()
        self.channel.send.assert_not_awaited()

    async def test_manual_teammate_report_displays_actual_recipient(self):
        data=screenshot("blue")
        ident=self.make_intake(109,data,45,129)
        result=stage_verified_drop(self.review,self.ledger,self.registry,ident,
            **(self.stage_args|{"recipient":"bob"}))
        self.key=result["event_key"]
        self.message.id=45
        self.attachment.size=len(data)
        self.attachment.read.return_value=data
        self.assertEqual(await self.run_handoff(ident),"ready_for_final_review")
        card=self.ledger.pending_card(45)
        self.assertEqual(card["allocation"],{1:100,2:100})
        self.assertEqual(card["original_embed"]["description"],"<@2> received **Twisted bow**")
        self.assertEqual(self.ledger.drop_valuation(self.key)["recipient_wom_id"],22)
        self.channel.send.assert_not_awaited()
