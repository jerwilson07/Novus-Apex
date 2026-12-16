import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock,Mock
from test_cp_drop_intake import screenshot,snapshot
from test_cp_drop_command import proof
from contributions_drop_catalogue import ItemCatalogue
from contributions_drop_intake import ManualIntake
from contributions_drop_intake_review import IntakeReview
from contributions_drop_proof_upload import ProofUploadView,ProofUploadModal,restore_proof_views
from contributions_drop_review_card import deliver_private_notifications
from contributions_manual_drop import DropDraft
from contributions_drop_roster import RosterSelection

class ProofUploadTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.intake=ManualIntake(Path(tmp.name)/"intake.sqlite")
        item=ItemCatalogue([{"id":20997,"name":"Twisted bow"}]).resolve("item:20997")
        self.id=self.intake.stage(DropDraft(1,item,99),RosterSelection(1),snapshot(),screenshot("red"))["id"]
        self.review=IntakeReview(self.intake)
        self.review.review(self.id,actor_id=3,staff_ids={3},action_id=123,decision="request_proof",reason="Show date.")
        self.row=self.review.current_proof_requests()[0]
        self.loader=AsyncMock(return_value=screenshot("blue"))
        self.view=ProofUploadView(self.review,self.row,self.loader)
        self.i=NS(guild_id=None,user=NS(id=1),response=NS(send_message=AsyncMock(),defer=AsyncMock(),send_modal=AsyncMock()),followup=NS(send=AsyncMock()))
        self.attachment=proof(id=100,url="https://cdn.discordapp.com/attachments/11/100/proof.png")

    async def test_private_upload(self):
        self.assertTrue(self.view.is_persistent())
        await self.view.open_upload(self.i)
        self.assertIsInstance(self.i.response.send_modal.await_args.args[0],ProofUploadModal)
        self.i.user.id=2
        await self.view.submit(self.i,[self.attachment])
        self.loader.assert_not_awaited()
        self.i.user.id=1
        self.i.guild_id=123
        await self.view.submit(self.i,[self.attachment])
        self.loader.assert_not_awaited()
        self.i.guild_id=None
        await self.view.submit(self.i,[self.attachment])
        self.loader.assert_awaited_once()
        self.assertTrue(self.view.closed)
        self.assertEqual(self.review.evidence_revision(self.id)["revision"],2)
        self.assertEqual(self.review.current_proof_requests(),[])

    async def test_restart_and_stale_request(self):
        bot=NS(add_view=Mock())
        self.assertEqual(restore_proof_views(self.review,bot,self.loader),1)
        self.assertEqual(bot.add_view.call_args.args[0].action_id,123)
        self.review.add_proof(self.id,owner_id=1,attachment_id=100,data=screenshot("blue"),request_action_id=123)
        self.review.review(self.id,actor_id=3,staff_ids={3},action_id=124,decision="request_proof",reason="Show team.",expected_revision=2)
        with self.assertRaises(ValueError):
            self.review.add_proof(self.id,owner_id=1,attachment_id=101,data=screenshot("green"),request_action_id=123)
        await self.view.submit(self.i,[self.attachment])
        self.loader.assert_not_awaited()

    async def test_dm_button(self):
        user=NS(send=AsyncMock())
        bot=NS(fetch_user=AsyncMock(return_value=user))
        await deliver_private_notifications(self.review,bot,proof_loader=self.loader)
        self.assertIsInstance(user.send.await_args.kwargs["view"],ProofUploadView)
        self.assertIn("Show date.",user.send.await_args.args[0])
