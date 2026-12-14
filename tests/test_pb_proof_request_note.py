import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import bot


class RequestPBProofTests(unittest.IsolatedAsyncioTestCase):
    async def test_modal_requires_note_and_passes_it_to_decide(self):
        modal=bot.RequestPBProofModal(217,"old-proof")
        self.assertTrue(modal.reason.required)
        self.assertEqual(modal.reason.max_length,500)
        modal.reason._value="  Please include the run date.  "
        i=NS()
        with patch.object(bot,"decide",AsyncMock()) as decide:
            await modal.on_submit(i)
        decide.assert_awaited_once_with(i,217,"request",expected_proof="old-proof",
                                       reason="Please include the run date.")

    async def test_blank_note_does_not_request_proof(self):
        modal=bot.RequestPBProofModal(217,"old-proof")
        modal.reason._value="  "
        i=NS()
        with patch.object(bot,"decide",AsyncMock()) as decide, patch.object(bot,"notice",AsyncMock()) as notice:
            await modal.on_submit(i)
        decide.assert_not_awaited()
        notice.assert_awaited_once()

    async def test_dm_includes_note_for_pending_and_awaiting_proof(self):
        for status in ("pending","awaiting_proof"):
            with self.subTest(status=status):
                record={"id":217,"guild":1,"status":status,"proof":"old-proof",
                        "activity":"TFA","variant":"4-Man","ms":858600,"submitter":123}
                updated=dict(record,status="awaiting_proof")
                store=NS(one=AsyncMock(side_effect=[record,updated]),change=AsyncMock(return_value=True))
                user=NS(send=AsyncMock())
                i=NS(guild_id=1,user=NS(id=456),message=None,response=NS(edit_message=AsyncMock()))
                with patch.object(bot,"store",store), patch.object(bot,"is_staff",return_value=True), \
                     patch.object(bot.Review,"make",AsyncMock(return_value=NS())), \
                     patch.object(bot,"bot",NS(fetch_user=AsyncMock(return_value=user))), \
                     patch.object(bot,"pb_activity_label",return_value="The Fractured Archive · 4-Man"):
                    await bot.decide(i,217,"request",expected_proof="old-proof",
                                     reason="Please include the run date.")
                    bot.bot.fetch_user.assert_awaited_once_with(123)
                store.change.assert_awaited_once_with(217,status,"awaiting_proof",456,
                                                       pb_date=None,expected_proof="old-proof")
                i.response.edit_message.assert_awaited_once()
                description=user.send.call_args.kwargs["embed"].description
                self.assertIn("Please include the run date.",description)
                self.assertIn("`/pbproof`",description)
                self.assertIn("217",description)

    async def test_stale_proof_request_does_not_modify_record(self):
        store=NS(one=AsyncMock(return_value={"guild":1,"status":"pending","proof":"new-proof"}),
                 change=AsyncMock())
        i=NS(guild_id=1)
        with patch.object(bot,"store",store), patch.object(bot,"is_staff",return_value=True), \
             patch.object(bot,"notice",AsyncMock()) as notice:
            await bot.decide(i,217,"request",expected_proof="old-proof",reason="Need date")
        store.change.assert_not_awaited()
        notice.assert_awaited_once()
