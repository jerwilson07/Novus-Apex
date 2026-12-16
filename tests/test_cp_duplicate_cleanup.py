import unittest
from unittest.mock import AsyncMock,Mock
from types import SimpleNamespace as NS
from test_cp_final_handoff import HandoffTests
from test_cp_drop_intake import screenshot
from contributions_drop_ledger_bridge import stage_verified_drop
from contributions_duplicate_cleanup import DuplicateCleanup
from contributions_staff_controls import restore_staging_views

class DuplicateCleanupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fixture=HandoffTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f=self.fixture
        self.cleanup=DuplicateCleanup(f.review,f.ledger)
    async def test_verified_duplicate_is_closed_and_original_preserved(self):
        f=self.fixture
        duplicate=f.make_intake(101,screenshot("green"),45,901)
        args=f.stage_args|{"distinct_reviewed":False,"same_event_key":f.key}
        linked=stage_verified_drop(f.review,f.ledger,f.registry,duplicate,**args)
        self.assertEqual(linked["event_key"],f.key)
        self.assertTrue(self.cleanup.record(duplicate,1,f.key,3))
        self.assertFalse(self.cleanup.record(duplicate,1,f.key,3))
        f.message.id=45
        f.message.delete=AsyncMock()
        self.assertEqual(await self.cleanup.recover(f.channel,f.bot),{"removed":[45],"unresolved":[]})
        self.assertEqual(await self.cleanup.recover(f.channel,f.bot),{"removed":[],"unresolved":[]})
        f.message.delete.assert_awaited_once()
        self.assertEqual(f.review.evidence_revision(duplicate)["screenshot"],screenshot("green"))
        f.message.id=44
        f.bot.add_view=Mock()
        f.message.edit.reset_mock()
        service=NS(runtime=NS(ledger=f.ledger,review=f.review))
        result=await restore_staging_views(service,f.channel,f.bot)
        self.assertEqual(result,{"restored":[44],"unresolved":[]})
        self.assertEqual(f.message.edit.await_count,1)
    async def test_original_and_unlinked_proof_cannot_close(self):
        f=self.fixture
        with self.assertRaises(ValueError):
            self.cleanup.record(f.id,1,f.key,3)
        duplicate=f.make_intake(102,screenshot("blue"),46,902)
        with self.assertRaises(ValueError):
            self.cleanup.record(duplicate,1,f.key,3)
        self.assertEqual(self.cleanup.pending(),[])
