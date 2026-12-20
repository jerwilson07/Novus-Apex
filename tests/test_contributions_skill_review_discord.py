"""Verify the optional Diary review cannot silently enable or escape its ticket."""
import os
import unittest
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, patch
from contributions_skill_review_discord import configured_skill_review, show_ticket_review, SkillReviewConfirmation
from contributions_policy import GUILD_ID


class SkillReviewDiscordTests(unittest.IsolatedAsyncioTestCase):
    async def test_pilot_off_never_loads_the_ledger(self):
        with patch("contributions_skill_review_discord.ReadOnlyLedger",side_effect=AssertionError("ledger opened")):
            self.assertIsNone(configured_skill_review(S(),{}))
            with self.assertRaises(ValueError):
                configured_skill_review(S(),{"CP_SKILL_REVIEW_PREVIEW_ENABLED":"true"})

    async def test_ticket_preview_requires_flag_and_correct_owner(self):
        interaction=S(channel=S(),guild=S(id=GUILD_ID),channel_id=100,user=S(id=99),
            response=S(defer=AsyncMock()),followup=S(send=AsyncMock()))
        service=S(preview=AsyncMock())
        owner=AsyncMock(return_value=20)
        for flag in ("false","true"):
            with patch.dict(os.environ,{"CP_SKILL_REVIEW_PREVIEW_ENABLED":flag}):
                await show_ticket_review(interaction,service,10,"challenger",owner)
        service.preview.assert_not_awaited()
        self.assertEqual(interaction.followup.send.await_count,2)

    async def test_confirmation_bound_to_reviewer_guild_and_ticket(self):
        review=S(guild_id=GUILD_ID,reviewer_id=99,member_id=10)
        view=SkillReviewConfirmation(S(),review,100,AsyncMock())
        interaction=S(guild_id=GUILD_ID,channel_id=100,user=S(id=99),response=S(send_message=AsyncMock()))
        self.assertTrue(await view.interaction_check(interaction))
        for attribute,value in (("channel_id",200),("guild_id",123),("user",S(id=98))):
            prior=getattr(interaction,attribute)
            setattr(interaction,attribute,value)
            self.assertFalse(await view.interaction_check(interaction))
            setattr(interaction,attribute,prior)
        self.assertEqual(interaction.response.send_message.await_count,3)
        view.stop()
