import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from contributions_drop_command import build_command,valid_attachment,ConfirmButton,DropSubmissionModal
from contributions_drop_roster import RosterSelection
from contributions_drop_catalogue import ItemCatalogue
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID

def proof(**overrides):
    return NS(**({"id":99,"filename":"proof.png","url":"https://cdn.discordapp.com/attachments/11/99/proof.png",
                  "content_type":"image/png","size":512}|overrides))

def snapshot():
    now=int(time.time())
    return MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
        "complete":True,"generated_at":now,"active_discord_ids":[1],"trial_discord_ids":[],
        "ineligible_wom_ids":[],"roster":[{"wom_id":11,"rsn":"alice"}],
        "links":[{"wom_id":11,"discord_id":1,"primary":True}]},now=now)

class DropCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_attachment(self):
        self.assertTrue(valid_attachment(proof()))
        for invalid in (proof(id=100),proof(size=0),proof(size=21*1024*1024),
                        proof(content_type="text/html"),proof(url="https://example.com/attachments/11/99/proof.png")):
            self.assertFalse(valid_attachment(invalid))
    async def test_private_draft(self):
        c=ItemCatalogue([{"id":20997,"name":"Twisted bow"}])
        provider=AsyncMock(return_value=snapshot())
        cmd=build_command(catalogue_provider=lambda:c,snapshot_provider=provider)
        self.assertEqual(cmd.name,"drop")
        i=NS(guild_id=GUILD_ID,user=NS(id=1),response=NS(defer=AsyncMock(),send_message=AsyncMock(),send_modal=AsyncMock()),followup=NS(send=AsyncMock()))
        await cmd.callback(i,"item:20997")
        modal=i.response.send_modal.await_args.args[0]
        self.assertIsInstance(modal,DropSubmissionModal)
        self.assertIsNotNone(modal.members)
        await modal.submit(i,[proof()])
        self.assertEqual([p.name for p in cmd.parameters],["item"])
        kwargs=i.followup.send.await_args.kwargs
        self.assertTrue(kwargs["ephemeral"])
        self.assertEqual(kwargs["view"].selection.ids,(1,))
        await cmd.callback(i,"reward:radiant oathplate")
        personal=i.response.send_modal.await_args.args[0]
        self.assertIsNone(personal.members)
        await personal.submit(i,[proof()])
        self.assertEqual(i.followup.send.await_args.kwargs["view"].children[0].kind,"radiant")
        await cmd.callback(i,"fake")
        self.assertIn("autocomplete",i.response.send_message.await_args.args[0])
        i.response.send_message.reset_mock()
        i.guild_id=999
        await cmd.callback(i,"item:20997")
        modal=i.response.send_modal.await_args.args[0]
        self.assertIsInstance(modal,DropSubmissionModal)
        self.assertIsNotNone(modal.members)
        await modal.submit(i,[proof()])
        i.response.send_message.assert_awaited_once()

    async def test_confirmation_requires_durable_intake_and_eligible_party(self):
        c=ItemCatalogue([{"id":20997,"name":"Twisted bow"}])
        provider=AsyncMock(side_effect=lambda:snapshot())
        intake=AsyncMock(return_value={"status":"pending_attestation","id":7})
        cmd=build_command(catalogue_provider=lambda:c,snapshot_provider=provider,intake_handler=intake)
        i=NS(guild_id=GUILD_ID,user=NS(id=1),response=NS(defer=AsyncMock(),send_message=AsyncMock(),send_modal=AsyncMock()),
             followup=NS(send=AsyncMock()),edit_original_response=AsyncMock())
        await cmd.callback(i,"item:20997")
        modal=i.response.send_modal.await_args.args[0]
        self.assertIsInstance(modal,DropSubmissionModal)
        self.assertIsNotNone(modal.members)
        await modal.submit(i,[proof()])
        view=i.followup.send.await_args.kwargs["view"]
        button=next(b for b in view.children if isinstance(b,ConfirmButton))
        view.selection=RosterSelection(1,(),1)
        await button.callback(i)
        intake.assert_not_awaited()
        view.selection=RosterSelection(1)
        await button.callback(i)
        intake.assert_awaited_once()
        self.assertIn("Submission #7 received",i.edit_original_response.await_args.kwargs["content"])
        self.assertTrue(view.is_finished())
        await button.callback(i)
        intake.assert_awaited_once()
