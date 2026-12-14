import asyncio
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID
from contributions_evidence_archive import EvidenceArchive,Screenshot
from contributions_membership import MembershipSnapshot
from contributions_review_ledger import ReviewLedger
from contributions_review_delivery import ReviewDeliveryWorker
from contributions_review_controller import ReviewController
from novus_roles import STAFF_IDS

class ControllerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger=ReviewLedger(Path(tmp.name)/"review.sqlite3")
        self.archive=EvidenceArchive(Path(tmp.name)/"proof.sqlite3")
        self.approve=AsyncMock(return_value=True)
        self.dm=AsyncMock(return_value="dm_sent")
        self.remove=AsyncMock(return_value=True)
        self.worker=ReviewDeliveryWorker(self.ledger,archive=self.archive,approve_card=self.approve,
                                         deny_dm=self.dm,remove_denied_card=self.remove)
        self.bot=Obj(user=Obj(id=456),is_ready=Mock(return_value=True),add_view=Mock())
        self.actor=Obj(id=99,bot=False,display_name="Reviewer",roles=[Obj(id=next(iter(STAFF_IDS)))])
        self.guild=Obj(id=GUILD_ID,fetch_member=AsyncMock(return_value=self.actor))
        self.interaction=Obj(id=789,guild=self.guild,channel_id=DROPS_CHANNEL_ID,user=self.actor,
                             message=Obj(id=123,author=Obj(id=456),webhook_id=None),
                             followup=Obj(send=AsyncMock()))
        self.loader=AsyncMock(side_effect=self.snapshot)
        self.controller=ReviewController(self.bot,self.ledger,self.worker,load_membership=self.loader,
                                         approved_policy_versions={"test-policy"})
        self.ledger.submit("drop:1",10,"drops",datetime.now(timezone.utc),{10:50,20:50},"test-policy","fixture")
        ref=self.archive.retain("drop:1",1,[Screenshot("image/png",b"\x89PNG\r\n\x1a\nproof")])
        self.ledger.bind_message("drop:1",1,channel_id=DROPS_CHANNEL_ID,message_id=123,bot_id=456,
                                 original_embed={"title":"Drop"},archive_ref=ref,drop_value_gp=100_000_000)

    def snapshot(self):
        now=int(time.time())
        return MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":now,"complete":True,"roster":[{"wom_id":1,"rsn":"Main"},{"wom_id":2,"rsn":"Trial"}],
            "links":[{"wom_id":1,"discord_id":10,"primary":True},{"wom_id":2,"discord_id":20,"primary":True}],
            "active_discord_ids":[10],"trial_discord_ids":[20],"ineligible_wom_ids":[]},now=now)

    async def test_register_pending_once_then_commit_and_deliver(self):
        self.assertEqual(await self.controller.register_page(limit=1),123)
        await self.controller.register_page()
        self.bot.add_view.assert_called_once()
        view=self.bot.add_view.call_args.args[0]
        self.assertTrue(view.is_persistent())
        await self.controller.handle(self.interaction,"approve")
        self.assertEqual(self.ledger.totals(10)["points"],50)
        self.assertEqual(self.ledger.totals(20)["points"],50)
        self.approve.assert_awaited_once()
        self.assertIsNone(self.ledger.pending_card(123))
        self.assertEqual(self.ledger.pending_cards(),[])
        self.assertNotIn(123,self.controller.views)
        await self.controller.handle(self.interaction,"approve")
        self.approve.assert_awaited_once()
        self.assertTrue(self.interaction.followup.send.call_args.kwargs["ephemeral"])

    async def test_revoked_staff_and_unapproved_policy_fail_closed(self):
        self.guild.fetch_member.return_value=Obj(id=99,bot=False,roles=[],display_name="Reviewer")
        await self.controller.handle(self.interaction,"approve")
        self.assertEqual(self.ledger.totals(10)["points"],0)
        self.guild.fetch_member.return_value=self.actor
        self.controller.approved=frozenset()
        await self.controller.handle(self.interaction,"approve")
        self.assertEqual(self.ledger.totals(10)["points"],0)
        self.approve.assert_not_awaited()

    async def test_denial_does_not_need_membership_service(self):
        self.loader.side_effect=RuntimeError("unavailable")
        await self.controller.handle(self.interaction,"deny","Missing proof")
        self.loader.assert_not_awaited()
        self.dm.assert_awaited_once()
        self.remove.assert_awaited_once()
        self.assertEqual(self.ledger.totals(10)["points"],0)

    async def test_self_review_and_wrong_message_are_held(self):
        self.actor.id=10
        await self.controller.handle(self.interaction,"approve")
        self.assertEqual(self.ledger.totals(10)["points"],0)
        self.actor.id=99
        self.interaction.message.id=124
        await self.controller.handle(self.interaction,"deny","Missing proof")
        self.dm.assert_not_awaited()
        self.approve.assert_not_awaited()

    async def test_concurrent_approval_commits_once(self):
        await asyncio.gather(self.controller.handle(self.interaction,"approve"),
                             self.controller.handle(self.interaction,"approve"))
        self.assertEqual(self.ledger.totals(10)["points"],50)
        self.approve.assert_awaited_once()
