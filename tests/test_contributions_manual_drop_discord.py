import tempfile
import unittest
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock,Mock

import discord
from contributions_evidence_archive import EvidenceArchive
from contributions_manual_drop import ManualDropArchive
from contributions_manual_drop_discord import ManualDropPilot,ManualDropModal,install_manual_drop,selected_item
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID
from novus_roles import MEMBER_ROLE_ID,VERIFIED_ROLE_ID
from test_contributions_manual_drop import screenshot,snapshot


class ManualDiscordTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.archive=ManualDropArchive(EvidenceArchive(Path(tmp.name)/"proofs.sqlite3"))
        self.loader=AsyncMock(return_value=snapshot())
        self.pilot=ManualDropPilot(self.archive,self.loader,pilot_user_ids={11},clock=lambda:1000)
        self.member=Obj(id=11,bot=False,roles=[Obj(id=MEMBER_ROLE_ID),Obj(id=VERIFIED_ROLE_ID)])
        self.guild=Obj(id=GUILD_ID,fetch_member=AsyncMock(return_value=self.member))
        self.interaction=Obj(id=123,guild_id=GUILD_ID,guild=self.guild,channel_id=DROPS_CHANNEL_ID,
            user=self.member,created_at=datetime.fromtimestamp(1000,timezone.utc),
            response=AsyncMock(),followup=AsyncMock())
        self.image=screenshot()
        self.attachment=Mock(spec=discord.Attachment)
        self.attachment.id=55
        self.attachment.size=len(self.image.data)
        self.attachment.url="https://cdn.discordapp.com/attachments/1/55/drop.png"
        self.attachment.content_type="image/png"
        self.attachment.read=AsyncMock(return_value=self.image.data)

    async def submit(self,**overrides):
        args=dict(actor_id=11,item=selected_item("20997"),source="Chambers of Xeric",quantity="1",
                  party="Vecs, Trial, Guest",attachments=[self.attachment])
        args.update(overrides)
        return await self.pilot.submit(self.interaction,**args)

    async def test_autocomplete_modal_upload_labels_and_guild_only_registration(self):
        choices=await self.pilot.autocomplete(self.interaction,"twisted bow")
        self.assertEqual(choices[0].value,"20997")
        await self.pilot.open(self.interaction,"20997")
        modal=self.interaction.response.send_modal.call_args.args[0]
        self.assertIsInstance(modal,ManualDropModal)
        self.assertEqual(modal.title,"Drop | Twisted bow")
        components=modal.to_components()
        self.assertEqual(len(components),4)
        self.assertEqual(components[-1]["component"]["type"],discord.ComponentType.file_upload.value)
        self.assertEqual(components[-1]["component"]["min_values"],1)
        self.assertEqual(components[-1]["component"]["max_values"],4)
        tree=Mock()
        command=install_manual_drop(tree,self.pilot)
        self.assertEqual(command.name,"drop")
        self.assertEqual(tree.add_command.call_args.kwargs["guild"].id,GUILD_ID)
        self.assertFalse(tree.add_command.call_args.kwargs["override"])
        tree.sync.assert_not_called()
        self.loader.assert_not_awaited()

    async def test_actual_submit_saves_original_proof_and_receipt_before_reply(self):
        await self.submit()
        receipt,images=self.archive.read("manual-drop:123")
        self.assertEqual(receipt.claim.rsn,"vecs")
        self.assertEqual(receipt.claim.reported_party,("guest","trial","vecs"))
        self.assertEqual(images,(self.image,))
        self.interaction.response.defer.assert_awaited_once()
        self.guild.fetch_member.assert_awaited_once_with(11)
        text=self.interaction.followup.send.call_args.args[0]
        self.assertIn("proof saved",text)
        self.assertIn("Awaiting staff verification",text)
        self.assertTrue(self.interaction.followup.send.call_args.kwargs["ephemeral"])

    async def test_wrong_actor_channel_and_arbitrary_choices_never_open_or_capture(self):
        await self.pilot.open(self.interaction,"Twisted bow")
        self.interaction.response.send_modal.assert_not_awaited()
        await self.submit(actor_id=12)
        self.interaction.response.defer.assert_not_awaited()
        self.interaction.channel_id=1
        self.assertEqual(await self.pilot.autocomplete(self.interaction,"twisted"),[])
        await self.pilot.open(self.interaction,"20997")
        self.interaction.response.send_modal.assert_not_awaited()
        self.attachment.read.assert_not_awaited()
        self.assertEqual(self.archive.page(),[])

    async def test_fresh_membership_revocation_prevents_receipt(self):
        self.guild.fetch_member.return_value=Obj(id=11,bot=False,roles=[Obj(id=VERIFIED_ROLE_ID)])
        await self.submit()
        self.assertEqual(self.archive.page(),[])
        self.assertIn("Could not verify",self.interaction.followup.send.call_args.args[0])

    async def test_untrusted_attachment_origin_or_failed_read_prevents_capture(self):
        self.attachment.url="https://example.com/attachment.png"
        await self.submit()
        self.attachment.read.assert_not_awaited()
        self.assertEqual(self.archive.page(),[])

    async def test_fake_screenshot_no_success_confirmation(self):
        self.attachment.read.return_value=b"x"*self.attachment.size
        await self.submit()
        self.assertEqual(self.archive.page(),[])
        self.assertIn("Proof could not be saved",self.interaction.followup.send.call_args.args[0])
        self.assertNotIn("proof saved",self.interaction.followup.send.call_args.args[0])

    async def test_optional_private_thread_mirror_runs_after_readback(self):
        async def mirror(key):
            self.assertEqual(self.archive.read(key)[1],(self.image,))
            return {"status":"needs_reconciliation"}
        self.pilot.mirror_receipt=AsyncMock(side_effect=mirror)
        await self.submit()
        self.pilot.mirror_receipt.assert_awaited_once_with("manual-drop:123")
        self.assertIn("Private thread copy pending",self.interaction.followup.send.call_args.args[0])
        self.assertEqual(self.archive.read("manual-drop:123")[1],(self.image,))

    def test_no_wildcard_pilot_scope(self):
        with self.assertRaises(ValueError):
            ManualDropPilot(self.archive,self.loader,pilot_user_ids=set())
