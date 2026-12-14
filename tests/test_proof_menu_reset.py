import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import bot
import diary
from discord.components import _component_factory


class ProofMenuResetTests(unittest.IsolatedAsyncioTestCase):
    async def test_public_board_reset_keeps_options_and_clears_default(self):
        view=bot.ui.LayoutView(timeout=None)
        picker=bot.BoardProofSelect(0,[bot.discord.SelectOption(label="PB 1",value="1",default=True)])
        view.add_item(bot.ui.ActionRow(picker))
        fresh=NS(id=900,author=NS(id=5),flags=NS(ephemeral=False),
                 components=[_component_factory(c) for c in view.to_components()],
                 edit=AsyncMock())
        i=NS(guild_id=123,message=fresh,channel=NS(fetch_message=AsyncMock(return_value=fresh)))
        with patch.object(bot,"bot",NS(user=NS(id=5))), patch.object(bot,"BOARD_REFRESH_LOCKS",{}):
            await bot.reset_public_proof_picker(i,"pb:proof:pick:0")
        fresh.edit.assert_awaited_once()
        edited=fresh.edit.call_args.kwargs["view"]
        select=next(x for x in edited.walk_children() if isinstance(x,bot.ui.Select))
        self.assertEqual(select.custom_id,"pb:proof:pick:0")
        self.assertEqual([o.value for o in select.options],["1"])
        self.assertFalse(select.options[0].default)

    async def test_ephemeral_browser_is_not_reconstructed(self):
        i=NS(guild_id=123,message=NS(author=NS(id=5),flags=NS(ephemeral=True)),
             channel=NS(fetch_message=AsyncMock()))
        with patch.object(bot,"bot",NS(user=NS(id=5))):
            await bot.reset_public_proof_picker(i,"pb:proof:pick:0")
        i.channel.fetch_message.assert_not_awaited()

    async def test_diary_proof_resets_before_delivery(self):
        option=NS(default=True)
        cog=NS(best=AsyncMock(return_value={"raid":{"id":1}}),show_proof=AsyncMock())
        view=NS(proof=NS(values=["1"],options=[option]),cog=cog,member_id=7)
        i=NS(response=NS(edit_message=AsyncMock()))
        await diary.DiaryView.view_proof(view,i)
        self.assertFalse(option.default)
        i.response.edit_message.assert_awaited_once_with(view=view)
        cog.show_proof.assert_awaited_once_with(i,1)
