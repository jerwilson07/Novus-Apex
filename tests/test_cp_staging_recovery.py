import unittest
from unittest.mock import Mock,AsyncMock
from types import SimpleNamespace as NS
from test_cp_final_handoff import HandoffTests
from contributions_staff_controls import parse_details,restore_staging_views
from contributions_final_handoff import handoff

class StagingRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fixture=HandoffTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f=self.fixture
        self.service=NS(runtime=NS(ledger=f.ledger,review=f.review))
        f.bot.add_view=Mock()
    async def test_recover_without_replacing_final_card(self):
        f=self.fixture
        result=await restore_staging_views(self.service,f.channel,f.bot,limit=1)
        self.assertEqual(result,{"restored":[44],"unresolved":[]})
        self.assertEqual(f.message.edit.await_args.kwargs["view"].children[0].label,"Prepare CP Review")
        await handoff(f.queue,f.ledger,f.channel,f.bot,f.id,1,f.key,snapshot_provider=None,policy_provider=None)
        f.message.edit.reset_mock()
        result=await restore_staging_views(self.service,f.channel,f.bot)
        self.assertEqual(result,{"restored":[],"unresolved":[]})
        f.message.edit.assert_not_awaited()
    async def test_parse(self):
        detail=parse_details("drop","2026-12-16T15:00:00Z","alice","guest, other","distinct")
        self.assertEqual(detail["guests"],("guest","other"))
        self.assertTrue(detail["distinct_reviewed"])
        self.assertTrue(parse_details("achievement","historical")["historical"])
        with self.assertRaises(ValueError):
            parse_details("pet","historical")
        with self.assertRaises(ValueError):
            parse_details("drop","2026-12-16T15:00:00Z","alice","","")
