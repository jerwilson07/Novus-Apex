import unittest
from datetime import datetime, timezone
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock
import discord
from contributions_policy import GUILD_ID, DROPS_CHANNEL_ID
from contributions_review_ui import DropReviewView, denial_dm, notify_denial, render_approved, review_card, staff_interaction
from novus_brand_palette import BLUE
from novus_emojis import NOVUS_CHECK
from novus_roles import STAFF_IDS

class ReviewCardTests(unittest.IsolatedAsyncioTestCase):
    def original(self):
        return discord.Embed(title="Twisted bow",description="Original drop").set_image(url="attachment://proof.png")

    async def test_pending_and_approved_card(self):
        original=self.original()
        pending=review_card(original,{11:100,12:50})
        self.assertEqual(pending.colour.value,BLUE)
        self.assertEqual(pending.footer.text,"Pending Review")
        view=DropReviewView(message_id=123,bot_id=456,handler=AsyncMock())
        self.assertEqual([b.label for b in view.children],["Approve","Deny"])
        message=Obj(edit=AsyncMock())
        await render_approved(message,original,{11:100,12:50},reviewer_name="@Reviewer",
            reviewed_at=datetime(2026,12,14,tzinfo=timezone.utc),committed_state="approved")
        args=message.edit.await_args.kwargs
        self.assertIsNone(args["view"])
        self.assertTrue(args["embed"].title.startswith(NOVUS_CHECK))
        self.assertTrue(args["embed"].footer.text.startswith("Approved by @Reviewer"))
        self.assertEqual(args["embed"].colour.value,BLUE)
        self.assertEqual(args["embed"].image.url,"attachment://proof.png")
        self.assertEqual(original.title,"Twisted bow")

    async def test_denial_private_and_no_public_fallback(self):
        user=Obj(send=AsyncMock())
        self.assertEqual(await notify_denial(user,"Missing proof",committed_state="denied"),"dm_sent")
        self.assertIn("Missing proof",user.send.await_args.args[0])
        self.assertIn("No Clan Points",denial_dm("Missing proof"))
        with self.assertRaises(ValueError):
            await notify_denial(user,"Missing proof",committed_state="pending")
        user.send.side_effect=discord.Forbidden(Obj(status=403,reason="Forbidden"),"Closed")
        self.assertEqual(await notify_denial(user,"Missing proof",committed_state="denied"),"dm_failed")

    async def test_reject_uncommitted_approval(self):
        message=Obj(edit=AsyncMock())
        with self.assertRaises(ValueError):
            await render_approved(message,self.original(),{11:10},reviewer_name="Mod",
                reviewed_at=datetime.now(timezone.utc),committed_state="pending")
        message.edit.assert_not_awaited()

    async def test_staff_exact_channel_and_message(self):
        interaction=Obj(guild=Obj(id=GUILD_ID),channel_id=DROPS_CHANNEL_ID,
            message=Obj(id=123,author=Obj(id=456)),
            user=Obj(id=99,bot=False,roles=[Obj(id=next(iter(STAFF_IDS)))]))
        self.assertTrue(staff_interaction(interaction,message_id=123,bot_id=456))
        self.assertFalse(staff_interaction(interaction,message_id=124,bot_id=456))
        self.assertFalse(staff_interaction(interaction,message_id=123,bot_id=457))
        interaction.user.roles=[]
        self.assertFalse(staff_interaction(interaction,message_id=123,bot_id=456))
