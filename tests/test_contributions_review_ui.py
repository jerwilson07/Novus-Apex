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
        self.assertIn("No Novus Points",denial_dm("Missing proof"))
        with self.assertRaises(ValueError):
            await notify_denial(user,"Missing proof",committed_state="pending")
        user.send.side_effect=discord.Forbidden(Obj(status=403,reason="Forbidden"),"Closed")
        self.assertEqual(await notify_denial(user,"Missing proof",committed_state="denied"),"dm_failed")
        user.send.side_effect=discord.HTTPException(Obj(status=503,reason="Unavailable"),"Server error")
        self.assertEqual(await notify_denial(user,"Missing proof",committed_state="denied"),"dm_unknown")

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

    async def test_reference_layout_equal_splits_and_fixed_rewards(self):
        original=self.original().set_author(name="Player").set_thumbnail(url="https://example.com/item.png")
        avatar="https://cdn.discordapp.com/avatars/123/abc.png"
        card=review_card(original,{11:100,12:100},drop_value_gp=200_000_000,
                         reviewer_name="Reviewer",reviewed_at=datetime(2026,12,14,13,25,tzinfo=timezone.utc),
                         reviewer_avatar_url=avatar)
        self.assertIn("200,000,000 gp",card.description)
        self.assertIn("**Drop value:** 200,000,000 gp (200 NP)\n**Split points:** 100 NP each\n\n<@11> <@12>",card.description)
        self.assertNotIn("**Total NP:**",card.description)
        self.assertEqual(len(card.fields),0)
        self.assertEqual(original.description,"Original drop")
        self.assertIn("100 NP each",card.description)
        self.assertIn("<@11> <@12>",card.description)
        self.assertEqual(card.author.name,"Player")
        self.assertEqual(card.thumbnail.url,"https://example.com/item.png")
        self.assertEqual(card.footer.icon_url,avatar)
        self.assertEqual(card.footer.text,"Approved by @Reviewer | Dec 14, 2026 at 08:25 AM ET")
        fixed=review_card(original,{11:100},fixed_reward=True)
        self.assertIn("Fixed reward",fixed.description)
        self.assertNotIn("0 gp",fixed.description)
        with self.assertRaises(ValueError):
            review_card(original,{11:100},drop_value_gp=0,fixed_reward=True)
        with self.assertRaises(ValueError):
            review_card(original,{11:100},reviewer_name="Reviewer",
                        reviewed_at=datetime.now(timezone.utc),reviewer_avatar_url="https://example.com/avatar.png")

    async def test_reference_layout_unequal_and_solo_splits(self):
        original=self.original()
        card=review_card(original,{11:67,12:67,13:66},drop_value_gp=1_500_000_000)
        self.assertIn("**Drop value:** 1,500,000,000 gp (200 NP)\n**Split points:** 67 / 66 NP",card.description)
        self.assertIn("<@13> · 66 NP",card.description)
        solo=review_card(original,{11:2},drop_value_gp=2_172_583)
        self.assertTrue(solo.description.endswith("**Drop value:** 2,172,583 gp (2 NP)\n**Split points:** 2 NP\n\n<@11>"))
        self.assertEqual(solo.image.url,"attachment://proof.png")
