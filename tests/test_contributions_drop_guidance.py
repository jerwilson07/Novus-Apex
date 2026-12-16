import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
import discord
from contributions_drop_guidance import checklist,rules_panel,attach_submission_guidance,DropRulesButton
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID

class DropGuidanceTests(unittest.IsolatedAsyncioTestCase):
    async def test_panel_and_private_preview(self):
        embed,view=rules_panel()
        self.assertEqual(embed.colour.value,0xD2AA7A)
        self.assertIn("250 CP",embed.description)
        self.assertIn("Guests count toward the CP split",embed.description)
        self.assertIn("Only Novus participants are displayed",embed.description)
        self.assertTrue(view.is_persistent())
        self.assertEqual(len(view.children),1)
        private=discord.ui.View(timeout=300)
        attach_submission_guidance(private,owner_id=123,kind="radiant",pinned_message_id=456)
        self.assertEqual(private.children[0].label,"Submission Rules")
        self.assertEqual(private.children[1].url,f"https://discord.com/channels/{GUILD_ID}/{DROPS_CHANNEL_ID}/456")
        interaction=NS(guild_id=GUILD_ID,user=NS(id=999),response=NS(send_message=AsyncMock(),send_modal=AsyncMock()))
        await private.children[0].callback(interaction)
        interaction.response.send_message.assert_awaited_once()
        interaction.response.send_modal.assert_not_awaited()
        interaction.user.id=123
        await private.children[0].callback(interaction)
        interaction.response.send_modal.assert_awaited_once()

    async def test_rules_are_contextual(self):
        self.assertIn("all five sigils",checklist("radiant"))
        self.assertNotIn("FFA",checklist("radiant"))
        self.assertIn("end-of-raid scoreboard",checklist("tfa"))
        self.assertIn("scaling accounts",checklist("cox"))
        self.assertIn("verified RSN",checklist("all"))
        self.assertIn("Guests count toward the CP split",checklist("drop"))
        self.assertIn("Only Novus participants are displayed",checklist("cox"))
        self.assertLess(len(checklist("all")),4000)
        with self.assertRaises(ValueError):
            checklist("invalid")
