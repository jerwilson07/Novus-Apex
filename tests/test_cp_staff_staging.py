import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from test_cp_final_handoff import HandoffTests
from contributions_staff_staging import StaffStaging
from novus_roles import STAFF_IDS
from contributions_drop_catalogue import ItemCatalogue
from contributions_valuation import CatalogueEntry,Quote

class StaffStagingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fixture=HandoffTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f=self.fixture
        self.channel=f.channel
        self.channel.guild.fetch_member=AsyncMock(return_value=NS(id=3,roles=[NS(id=next(iter(STAFF_IDS)))]))
        self.runtime=NS(ledger=f.ledger,review=f.review,queue=f.queue,bot=f.bot,
            catalogue=NS(current=ItemCatalogue([{"id":20997,"name":"Twisted bow"}])),
            registry=NS(resolve=lambda i:f.stage_args["entry"]),
            prices=NS(quote=AsyncMock(return_value=f.stage_args["quote"])),
            snapshot_provider=AsyncMock(return_value=f.snapshot),policies=AsyncMock(return_value=()))
        self.service=StaffStaging(self.runtime,f.stage_args["program_started_at"])
    async def test_resume_original_proposal(self):
        f=self.fixture
        result=await self.service.stage(self.channel,f.id,1,3,recipient="alice",guests=("guest",),
            acquired_at=f.stage_args["occurred_at"],distinct_reviewed=True)
        self.assertEqual(result["event_key"],f.key)
        self.assertEqual(result["handoff"],"ready_for_final_review")
        self.assertEqual(f.ledger.pending_card(44)["allocation"],{1:100,2:100})
        self.channel.send.assert_not_awaited()
    async def test_reject_bad_staff_and_guest_count(self):
        f=self.fixture
        with self.assertRaises(ValueError):
            await self.service.stage(self.channel,f.id,1,3,recipient="alice",guests=(),
                acquired_at=f.stage_args["occurred_at"],distinct_reviewed=True)
        self.channel.guild.fetch_member.return_value=NS(id=3,roles=[])
        with self.assertRaises(PermissionError):
            await self.service.stage(self.channel,f.id,1,3,recipient="alice",guests=("guest",),
                acquired_at=f.stage_args["occurred_at"],distinct_reviewed=True)
        f.message.edit.assert_not_awaited()
