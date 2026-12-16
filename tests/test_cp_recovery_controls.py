import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock,Mock
from test_cp_final_review import FinalReviewTests
from test_cp_final_handoff import HandoffTests
from contributions_review_recovery import restore_final_cards
from contributions_drop_review_card import deliver_private_notifications,recover_denied_cards
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID
from contributions_manual_drop import DropDraft
from test_cp_drop_intake import screenshot

class RecoveryControlsTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_final_controls_are_repaired(self):
        f=FinalReviewTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.stage()
        f.bot.add_view=Mock()
        f.message.components=[]
        channel=NS(id=DROPS_CHANNEL_ID,guild=NS(id=GUILD_ID),fetch_message=AsyncMock(return_value=f.message))
        result=await restore_final_cards(f.ledger,channel,f.bot,snapshot_provider=None,policy_provider=None)
        self.assertEqual(result,{"restored":[99],"unresolved":[]})
        self.assertEqual([b.label for b in f.message.edit.await_args.kwargs["view"].children],["Approve","Deny"])
        f.message.components=[NS(children=f.message.edit.await_args.kwargs["view"].children)]
        f.message.edit.reset_mock()
        await restore_final_cards(f.ledger,channel,f.bot,snapshot_provider=None,policy_provider=None)
        f.message.edit.assert_not_awaited()
    async def test_uncertain_private_delivery_and_denial_cleanup(self):
        f=HandoffTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        ident=f.intake.stage(DropDraft(1,f.item,101),f.selection,f.snapshot,screenshot("green"))["id"]
        f.review.bind_card(ident,1,channel_id=DROPS_CHANNEL_ID,message_id=45,bot_id=55)
        f.review.review(ident,actor_id=3,staff_ids={3},action_id=900,decision="deny",reason="Insufficient proof",
                        bound_card=(DROPS_CHANNEL_ID,45,55))
        user=NS(send=AsyncMock(side_effect=TimeoutError()))
        f.bot.fetch_user=AsyncMock(return_value=user)
        await deliver_private_notifications(f.review,f.bot)
        await deliver_private_notifications(f.review,f.bot)
        user.send.assert_awaited_once()
        self.assertEqual(f.review.unresolved_notifications(),[(900,"unknown")])
        f.message.id=45
        f.message.delete=AsyncMock()
        self.assertEqual(await recover_denied_cards(f.review,f.bot,f.channel),{"removed":[45],"unresolved":[]})
        self.assertEqual(await recover_denied_cards(f.review,f.bot,f.channel),{"removed":[],"unresolved":[]})
        f.message.delete.assert_awaited_once()
        self.assertEqual(f.review.evidence_revision(ident)["state"],"denied")
