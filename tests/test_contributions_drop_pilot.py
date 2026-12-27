import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock,Mock,patch

from contributions_drop_pilot import configured_drop_pilot,managed
from contributions_review_runtime import ReviewRuntime,VolumeLease
from contributions_review_ledger import ReviewLedger
from contributions_evidence_archive import EvidenceArchive
from contributions_dink_archive import DinkImportArchive
from contributions_drop_intake import manual_claim
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID
from novus_roles import STAFF_IDS
from test_contributions_drop_verification import EVENT,ITEM,NOW,WHEN,LAUNCH,PRICES
from test_contributions_manual_drop import snapshot,screenshot

CONFIG={
    "CP_DROP_PILOT_ENABLED":"true",
    "CP_REVIEW_RUNTIME_ENABLED":"true",
    "CP_REVIEW_RUNTIME_MODE":"recovery_only",
    "CP_APEX_EVIDENCE_HTTPS_HOST":"sync-pilot.up.railway.app",
    "CP_APEX_RANK_HTTPS_URL":"https://sync-pilot.up.railway.app/contributions/rank-evidence",
    "CP_APEX_EVIDENCE_HTTPS_TOKEN":"ab"*32,
    "CP_LAUNCH_AT":"2026-12-17T00:00:00Z",
    "CP_DROP_PILOT_USER_IDS":"11,12",
    "CP_DROP_PILOT_STAFF_IDS":"99",
    "CP_DROP_PILOT_WIKI_USER_AGENT":"Novus isolated drop pilot (test fixture)",
}

class FakeTree:
    def __init__(self):
        self.commands={}
        self.sync=AsyncMock()
    def get_command(self,name,*,guild):
        return self.commands.get((guild.id,name))
    def add_command(self,command,*,guild,override=False):
        assert guild.id==GUILD_ID and not override
        assert self.get_command(command.name,guild=guild) is None
        self.commands[guild.id,command.name]=command
    def remove_command(self,name,*,guild):
        return self.commands.pop((guild.id,name),None)


class PilotConfigTests(unittest.TestCase):
    def test_off_by_default_and_strict_positive_scopes(self):
        self.assertIsNone(configured_drop_pilot({}))
        self.assertIsNone(configured_drop_pilot({"CP_DROP_PILOT_ENABLED":"false","CP_DROP_PILOT_USER_IDS":"*"}))
        config=configured_drop_pilot(CONFIG)
        self.assertEqual(config.member_ids,{11,12})
        self.assertEqual(config.staff_ids,{99})
        self.assertIsNone(config.thread_id)
        for change in (
            {"CP_REVIEW_RUNTIME_ENABLED":"false"},
            {"CP_REVIEW_RUNTIME_MODE":"live"},
            {"CP_DROP_PILOT_USER_IDS":"11,11"},
            {"CP_DROP_PILOT_STAFF_IDS":"*"},
            {"CP_DROP_PILOT_USER_IDS":",".join(str(n) for n in range(1,12))},
            {"CP_DROP_PILOT_STAFF_IDS":"0"},
            {"CP_LAUNCH_AT":"2026-12-17T00:00:00"},
            {"CP_APEX_RANK_HTTPS_URL":"https://other.up.railway.app/contributions/rank-evidence"},
            {"CP_APEX_EVIDENCE_HTTPS_TOKEN":"short"},
            {"CP_MEMBERSHIP_HTTPS_TOKEN":"ab"*32},
            {"CP_DROP_PILOT_WIKI_USER_AGENT":"header\r\nbad"},
            {"CP_DROP_PILOT_PROOF_THREAD_ID":str(DROPS_CHANNEL_ID)},
        ):
            with self.subTest(change=change),self.assertRaises(ValueError):
                configured_drop_pilot(dict(CONFIG,**change))


class DropPilotIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.archive=EvidenceArchive(root/"proof.sqlite3")
        self.ledger=ReviewLedger(root/"review.sqlite3")
        self.tree=FakeTree()
        self.bot=Obj(tree=self.tree,user=Obj(id=777),is_ready=Mock(return_value=True),
                     fetch_channel=AsyncMock(),add_view=Mock())
        self.membership=AsyncMock(return_value=snapshot())
        self.runtime=ReviewRuntime(self.bot,self.ledger,self.archive,load_membership=self.membership)
        self.runtime.lease=VolumeLease(root/"review-runtime.lock")
        self.runtime.dink_importer=DinkImportArchive(self.archive,scope_wom_id=1)
        self.addAsyncCleanup(self.runtime.close)

    async def test_disabled_and_missing_runtime_do_not_open_session(self):
        from contributions_drop_pilot import install_configured_drop_pilot
        with patch("contributions_drop_pilot.aiohttp.ClientSession") as session:
            self.assertIsNone(await self.runtime.install_drop_pilot(self.tree,{}))
            with self.assertRaises(ValueError):
                await install_configured_drop_pilot(None,self.tree,CONFIG)
            session.assert_not_called()
        self.assertFalse(self.tree.commands)

    async def test_enabled_pilot_shares_actual_runtime_and_never_publishes_draft(self):
        pilot=await self.runtime.install_drop_pilot(self.tree,CONFIG)
        self.assertIs(await self.runtime.install_drop_pilot(self.tree,CONFIG),pilot)
        self.assertEqual(set(self.tree.commands),{(GUILD_ID,"drop"),(GUILD_ID,"dropreview")})
        self.tree.sync.assert_not_awaited()
        self.membership.assert_not_awaited()
        verifier=pilot.verification.verification
        self.assertIs(verifier.archive,self.archive)
        self.assertIs(verifier.ledger,self.ledger)
        self.assertIs(verifier.dink,self.runtime.dink_importer)
        self.assertIs(verifier.manual,pilot.manual.archive)
        self.assertIs(pilot.verification.publisher.controller,self.runtime.controller)
        self.assertFalse(self.runtime.controller.approved)

        # A real receipt and canonical attestation using isolated fixture data.
        claim=manual_claim(snapshot(),authenticated_discord_id=11,item_id=ITEM,quantity=1,
            source="Chambers of Xeric",party=["Vecs","Trial","Guest"],now=NOW)
        receipt=pilot.manual.archive.retain(100,claim,[screenshot()],received_at=NOW)
        result=verifier.attest(receipt.receipt_key,ITEM,canonical_event=EVENT,
                occurred_at=WHEN,party="Vecs, Trial, guest: Guest",source_reference="Independent fixture record #123",
                confirmed=True,attestor_id=99,staff_ids={99},snapshot=snapshot(),
                latest_prices=PRICES,now=NOW,launch_at=LAUNCH)
        self.assertEqual(result["status"],"pending")
        self.assertEqual(self.ledger.totals(11)["points"],0)
        staff=Obj(id=99,bot=False,roles=[Obj(id=next(iter(STAFF_IDS)))])
        interaction=Obj(guild_id=GUILD_ID,guild=Obj(id=GUILD_ID,fetch_member=AsyncMock(return_value=staff)),
            user=staff,response=Obj(defer=AsyncMock()),followup=Obj(send=AsyncMock()))
        await pilot.verification.preview_card(interaction,99,result["event_key"])
        sent=interaction.followup.send.await_args.kwargs
        self.assertTrue(sent["ephemeral"])
        self.assertIn("Draft preview",sent["embed"].footer.text)
        self.assertNotIn("view",sent)
        self.bot.fetch_channel.assert_not_awaited()
        self.assertEqual(self.ledger.totals(11)["points"],0)

    async def test_conflicting_command_and_partial_install_are_safe(self):
        from contributions_drop_pilot import install_configured_drop_pilot
        existing=Obj(name="drop")
        self.tree.commands[GUILD_ID,"drop"]=existing
        with patch("contributions_drop_pilot.aiohttp.ClientSession") as session:
            with self.assertRaises(ValueError):
                await install_configured_drop_pilot(self.runtime,self.tree,CONFIG)
            session.assert_not_called()
        self.assertIs(self.tree.commands[GUILD_ID,"drop"],existing)
        self.tree.commands.clear()
        with patch("contributions_drop_pilot.install_drop_verification",side_effect=RuntimeError("fixture failure")):
            with self.assertRaises(RuntimeError):
                await install_configured_drop_pilot(self.runtime,self.tree,CONFIG)
        self.assertFalse(self.tree.commands)
        self.tree.sync.assert_not_awaited()

    async def test_shutdown_drains_active_callback_before_releasing_volume(self):
        pilot=await self.runtime.install_drop_pilot(self.tree,CONFIG)
        lease=self.runtime.lease
        entered,release=asyncio.Event(),asyncio.Event()
        interaction=Obj(response=Obj(send_message=AsyncMock()))
        async def operation(self,interaction):
            entered.set()
            await release.wait()
            self.assertion()
        service=Obj(activity=pilot.activity,assertion=lambda:self.assertIsNotNone(lease.fd))
        callback=asyncio.create_task(managed(operation)(service,interaction))
        await entered.wait()
        shutdown=asyncio.create_task(self.runtime.close())
        await asyncio.sleep(0)
        self.assertFalse(pilot.activity.accepting)
        self.assertIsNotNone(lease.fd)
        self.assertFalse(pilot.session.closed)
        await managed(operation)(service,interaction)
        interaction.response.send_message.assert_awaited_once()
        release.set()
        await callback
        await shutdown
        self.assertIsNone(lease.fd)
        self.assertTrue(pilot.session.closed)
        self.assertFalse(self.tree.commands)
        self.tree.sync.assert_not_awaited()
