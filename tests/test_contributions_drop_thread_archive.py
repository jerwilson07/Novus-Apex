import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock,Mock

import discord
from contributions_drop_intake import manual_claim
from contributions_drop_thread_archive import DropThreadArchive
from contributions_evidence_archive import EvidenceArchive
from contributions_manual_drop import ManualDropArchive
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID
from test_contributions_manual_drop import screenshot,snapshot


class ThreadMirrorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.archive=ManualDropArchive(EvidenceArchive(Path(tmp.name)/"private.sqlite3"))
        self.claim=manual_claim(snapshot(),authenticated_discord_id=11,item_id=20997,quantity=1,
                                source="Chambers of Xeric",party=["Vecs"],now=1000)
        self.image=screenshot()
        self.receipt=self.archive.retain(123,self.claim,[self.image],received_at=1000)
        self.thread=Mock(spec=discord.Thread)
        self.thread.id=777
        self.thread.guild=Obj(id=GUILD_ID)
        self.thread.parent_id=DROPS_CHANNEL_ID
        self.thread.owner_id=42
        self.thread.type=discord.ChannelType.private_thread
        self.thread.archived=False
        self.thread.locked=False
        self.bot=Obj(user=Obj(id=42),is_ready=Mock(return_value=True),fetch_channel=AsyncMock(return_value=self.thread))
        self.attachment=Mock(spec=discord.Attachment)
        self.attachment.id=456
        self.attachment.filename="drop-123-1.png"
        self.attachment.url="https://cdn.discordapp.com/attachments/777/456/drop-123-1.png"
        self.attachment.size=len(self.image.data)
        self.attachment.content_type="image/png"
        self.attachment.read=AsyncMock(return_value=self.image.data)
        self.message=Obj(id=1001,author=Obj(id=42),guild=self.thread.guild,channel=self.thread,
            webhook_id=None,attachments=[self.attachment],content="Proof | manual-drop:123 | 1")
        async def send(**kwargs):
            self.assertEqual(kwargs["content"],self.message.content)
            self.assertEqual(kwargs["file"].filename,self.attachment.filename)
            self.assertEqual(kwargs["file"].fp.read(),self.image.data)
            self.assertFalse(kwargs["allowed_mentions"].everyone)
            return self.message
        self.thread.send=AsyncMock(side_effect=send)
        self.thread.fetch_message=AsyncMock(return_value=self.message)
        self.mirror=DropThreadArchive(self.bot,self.archive,thread_id=777)

    async def test_verified_archive_copy_is_exact_and_idempotent(self):
        first=await self.mirror.mirror(self.receipt.receipt_key)
        self.assertEqual(first,{"status":"verified","copies":[{"index":1,"status":"verified","message_id":1001}]})
        self.mirror=DropThreadArchive(self.bot,self.archive,thread_id=777)
        self.assertEqual(await self.mirror.mirror(self.receipt.receipt_key),first)
        self.thread.send.assert_awaited_once()
        self.assertEqual(self.thread.fetch_message.await_count,2)
        self.assertEqual(self.archive.read(self.receipt.receipt_key)[1],(self.image,))

    async def test_reject_public_or_wrong_parent_thread_before_sending(self):
        self.thread.type=discord.ChannelType.public_thread
        with self.assertRaises(ValueError):
            await self.mirror.mirror(self.receipt.receipt_key)
        self.thread.type=discord.ChannelType.private_thread
        self.thread.parent_id=1
        with self.assertRaises(ValueError):
            await self.mirror.mirror(self.receipt.receipt_key)
        self.thread.send.assert_not_awaited()

    async def test_ambiguous_send_never_reposts_and_preserves_proof(self):
        self.thread.send.side_effect=TimeoutError()
        first=await self.mirror.mirror(self.receipt.receipt_key)
        self.assertEqual(first["status"],"needs_reconciliation")
        self.mirror=DropThreadArchive(self.bot,self.archive,thread_id=777)
        self.assertEqual(await self.mirror.mirror(self.receipt.receipt_key),first)
        self.thread.send.assert_awaited_once()
        self.assertEqual(self.archive.read(self.receipt.receipt_key)[1],(self.image,))

    async def test_wrong_remote_bytes_rechecked_without_another_post(self):
        self.attachment.read.return_value=b"x"*self.attachment.size
        first=await self.mirror.mirror(self.receipt.receipt_key)
        self.assertEqual(first["status"],"needs_reconciliation")
        self.assertEqual(first["copies"][0]["message_id"],1001)
        self.attachment.read.return_value=self.image.data
        second=await self.mirror.mirror(self.receipt.receipt_key)
        self.assertEqual(second["status"],"verified")
        self.thread.send.assert_awaited_once()
