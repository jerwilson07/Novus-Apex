import unittest
from datetime import datetime,timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
import discord
from test_cp_final_handoff import HandoffTests
from contributions_drop_ledger_bridge import verified_intake
from contributions_final_review import render_pending
from contributions_thread_archive import ThreadArchive
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID
from novus_roles import STAFF_IDS

class ThreadArchiveTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fixture=HandoffTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f=self.fixture
        self.archive=ThreadArchive(f.ledger,f.review)
        self.thread=NS(id=88,guild=NS(id=GUILD_ID),parent_id=DROPS_CHANNEL_ID,
            type=discord.ChannelType.private_thread,locked=False,archived=True,invitable=False,edit=AsyncMock(),
            fetch_members=AsyncMock(return_value=[NS(id=55),NS(id=4)]))
        self.thread.guild.fetch_member=AsyncMock(return_value=NS(id=4,bot=False,roles=[NS(id=next(iter(STAFF_IDS)))]))
        self.attachment=NS(id=77,size=len(f.data),read=AsyncMock(return_value=f.data))
        self.message=NS(id=66,channel=NS(id=88),author=NS(id=55),attachments=[self.attachment])
        self.thread.send=AsyncMock(return_value=self.message)
        self.bot=f.bot
        self.policy="fixture-approved-v1"
    def prepare(self,key,mid,decision):
        f=self.fixture
        _,_,_,digest=verified_intake(f.review,f.id,3,{3},1)
        ref=f"manual-drop:{f.id}:1:{digest}"
        f.ledger.submit(key,1,"drops",datetime.now(timezone.utc),{1:100,2:100},self.policy,ref,attestor_id=3)
        embed=render_pending("Twisted bow",{"allocation":{1:100,2:100},"drop_value_gp":300_000_000})
        f.ledger.bind_message(key,1,channel_id=DROPS_CHANNEL_ID,message_id=mid,bot_id=55,
            original_embed=embed.to_dict(),archive_ref=ref,drop_value_gp=300_000_000)
        f.ledger.decide(key,f"discord:{mid}",4,decision,1,staff_ids={4},active_recipient_ids={1,2},
            reason="Invalid proof" if decision=="deny" else "",approved_policy_versions={self.policy},
            bound_message=(DROPS_CHANNEL_ID,mid,55),reviewer_name="staff")
    async def test_archive_only_approved_and_exactly_once(self):
        self.prepare("drop:approved",45,"approve")
        self.prepare("drop:denied",46,"deny")
        self.assertEqual(await self.archive.run(self.thread,self.bot,88),[("drop:approved",["archived"])])
        self.thread.edit.assert_awaited_once_with(archived=False)
        self.thread.send.assert_awaited_once()
        self.assertIn("/45)",self.thread.send.await_args.kwargs["content"])
        ref=self.archive.references("drop:approved")[0]
        self.assertEqual((ref["thread_id"],ref["message_id"],ref["attachment_id"]),(88,66,77))
        self.assertEqual(self.archive.references("drop:denied"),[])
        await self.archive.run(self.thread,self.bot,88)
        self.thread.send.assert_awaited_once()
    async def test_ambiguous_upload_not_repeated(self):
        self.prepare("drop:approved",45,"approve")
        self.thread.send.side_effect=TimeoutError()
        self.assertEqual(await self.archive.run(self.thread,self.bot,88),[("drop:approved",["reconciliation_required"])])
        self.assertEqual(await self.archive.run(self.thread,self.bot,88),[("drop:approved",["sending"])])
        self.thread.send.assert_awaited_once()
        self.thread.parent_id=123
        with self.assertRaises(ValueError):
            await self.archive.run(self.thread,self.bot,88)

    async def test_public_thread_rejected(self):
        self.thread.type=discord.ChannelType.public_thread
        with self.assertRaises(ValueError):
            await self.archive.run(self.thread,self.bot,88)
        self.thread.send.assert_not_awaited()

    async def test_non_staff_or_invitable_archive_rejected(self):
        self.prepare("drop:approved",45,"approve")
        self.thread.invitable=True
        with self.assertRaises(ValueError):
            await self.archive.run(self.thread,self.bot,88)
        self.thread.invitable=False
        self.thread.guild.fetch_member.return_value.roles=[]
        with self.assertRaises(ValueError):
            await self.archive.run(self.thread,self.bot,88)
        self.thread.send.assert_not_awaited()
        self.assertEqual(self.archive.references("drop:approved"),[])

    async def test_unavailable_membership_fails_closed(self):
        self.prepare("drop:approved",45,"approve")
        self.thread.fetch_members.side_effect=TimeoutError()
        with self.assertRaises(TimeoutError):
            await self.archive.run(self.thread,self.bot,88)
        self.thread.send.assert_not_awaited()
