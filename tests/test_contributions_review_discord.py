import unittest
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock
import discord
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID
from contributions_review_discord import DiscordReviewAdapter

class DiscordAdapterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.guild=Obj(id=GUILD_ID)
        self.channel=Obj(id=DROPS_CHANNEL_ID,guild=self.guild,fetch_message=AsyncMock())
        self.message=Obj(id=123,author=Obj(id=456),channel=self.channel,guild=self.guild,
                         webhook_id=None,edit=AsyncMock(),delete=AsyncMock())
        self.channel.fetch_message.return_value=self.message
        self.user=Obj(id=10,bot=False,send=AsyncMock())
        self.bot=Obj(user=Obj(id=456),is_ready=Mock(return_value=True),
                     get_channel=Mock(return_value=self.channel),
                     fetch_channel=AsyncMock(return_value=self.channel),
                     fetch_user=AsyncMock(return_value=self.user))
        self.adapter=DiscordReviewAdapter(self.bot)
        self.job=dict(kind="approve",state="approved",channel_id=DROPS_CHANNEL_ID,
                      bot_id=456,message_id=123,submitter=10,reviewer_name="Reviewer",
                      occurred_at="2026-12-14T13:25:00+00:00",allocation={10:100,20:100},
                      drop_value_gp=200_000_000,fixed_reward=False,
                      original_embed={"title":"Drop","description":"Original proof",
                                      "image":{"url":"attachment://proof.png"}})

    def denial(self,dm_state="sent"):
        return dict(self.job,kind="deny",state="denied",dm_state=dm_state,reason="Missing proof")

    async def test_approval_restores_valuation_and_removes_controls(self):
        self.assertTrue(await self.adapter.approve_card(self.job))
        args=self.message.edit.await_args.kwargs
        self.assertIn("200,000,000 gp (200 CP)",args["embed"].description)
        self.assertIn("100 CP each",args["embed"].description)
        self.assertEqual(args["embed"].image.url,"attachment://proof.png")
        self.assertTrue(args["embed"].footer.text.startswith("Approved by @Reviewer"))
        self.assertIsNone(args["view"])
        self.message.delete.assert_not_awaited()

    async def test_approval_missing_value_fails_closed(self):
        with self.assertRaises(ValueError):
            await self.adapter.approve_card(dict(self.job,drop_value_gp=None))
        self.channel.fetch_message.assert_not_awaited()

    async def test_denial_only_private_and_bound_message(self):
        self.assertEqual(await self.adapter.deny_dm(self.denial("sending")),"dm_sent")
        self.bot.fetch_user.assert_awaited_once_with(10)
        self.assertIn("Missing proof",self.user.send.await_args.args[0])
        self.message.delete.assert_not_awaited()
        with self.assertRaises(ValueError):
            await self.adapter.remove_denied_card(self.denial("sending"))
        self.assertTrue(await self.adapter.remove_denied_card(self.denial()))
        self.message.delete.assert_awaited_once()
        self.message.edit.assert_not_awaited()

    async def test_wrong_bot_channel_guild_or_webhook_held(self):
        for job in (dict(self.job,bot_id=999),dict(self.job,channel_id=999),
                    dict(self.job,state="pending")):
            with self.assertRaises(ValueError):
                await self.adapter.approve_card(job)
        self.message.webhook_id=999
        with self.assertRaises(ValueError):
            await self.adapter.remove_denied_card(self.denial())
        self.message.webhook_id=None
        self.message.guild=Obj(id=999)
        with self.assertRaises(ValueError):
            await self.adapter.approve_card(self.job)
        self.message.edit.assert_not_awaited()
        self.message.delete.assert_not_awaited()

    async def test_only_unknown_message_counts_as_completed_removal(self):
        for code in (10008,10003):
            self.channel.fetch_message.side_effect=discord.NotFound(
                Obj(status=404,reason="Not Found"),{"code":code,"message":"Missing"})
            if code==10008:
                self.assertTrue(await self.adapter.remove_denied_card(self.denial()))
            else:
                with self.assertRaises(discord.NotFound):
                    await self.adapter.remove_denied_card(self.denial())
        self.message.delete.assert_not_awaited()
