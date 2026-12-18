"""Approved ticket UI remains disabled unless explicitly and correctly configured."""
import unittest
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, patch

from contributions_policy import GUILD_ID
from contributions_skill_review_discord import (
    ApprovedSkillConfirmation, configured_approved_skill_authority, show_approved_ticket_review,
)


class ApprovedTicketTests(unittest.IsolatedAsyncioTestCase):
    async def test_both_switches_and_separate_policy_pin_required_before_io(self):
        with patch("contributions_skill_review_discord._configured_reader",side_effect=AssertionError("read source")):
            self.assertIsNone(configured_approved_skill_authority(S(),{}))
            self.assertIsNone(configured_approved_skill_authority(S(),{"CP_SKILL_GRANTS_ENABLED":"true"}))
            self.assertIsNone(configured_approved_skill_authority(S(),{"CP_MEMBERSHIP_APPROVAL_ENABLED":"true"}))
            with self.assertRaises(ValueError):
                configured_approved_skill_authority(S(),{"CP_MEMBERSHIP_APPROVAL_ENABLED":"true",
                    "CP_SKILL_GRANTS_ENABLED":"true"})

    async def test_wrong_ticket_cannot_read_approved_review(self):
        authority=S(preview=AsyncMock())
        i=S(channel=S(),guild=S(id=GUILD_ID),channel_id=100,user=S(id=99),
            response=S(defer=AsyncMock()),followup=S(send=AsyncMock()))
        await show_approved_ticket_review(i,authority,10,"challenger",AsyncMock(return_value=20))
        authority.preview.assert_not_awaited()

    async def test_approved_confirmation_bound_to_original_reviewer_guild_channel(self):
        review=S(guild_id=GUILD_ID,reviewer_id=99,member_id=10)
        view=ApprovedSkillConfirmation(S(),review,100,AsyncMock())
        i=S(guild_id=GUILD_ID,channel_id=100,user=S(id=99),response=S(send_message=AsyncMock()))
        self.assertTrue(await view.interaction_check(i))
        for attribute,value in (("channel_id",101),("guild_id",123),("user",S(id=98))):
            prior=getattr(i,attribute)
            setattr(i,attribute,value)
            self.assertFalse(await view.interaction_check(i))
            setattr(i,attribute,prior)
        self.assertEqual(i.response.send_message.await_count,3)
        view.stop()
