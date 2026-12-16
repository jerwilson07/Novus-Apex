import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock,Mock
from contributions_runtime import ContributionRuntime
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID
from contributions_drop_catalogue import ItemCatalogue

class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_explicit_runtime_and_draft_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            bot=NS(user=NS(id=55),add_view=Mock(),fetch_user=AsyncMock())
            channel=NS(id=DROPS_CHANNEL_ID,guild=NS(id=GUILD_ID),send=AsyncMock(),fetch_message=AsyncMock())
            runtime=ContributionRuntime(bot,Path(tmp),NS(),snapshot_provider=AsyncMock(),
                                       user_agent="Novus test fixture")
            runtime.catalogue.current=ItemCatalogue([{"id":20997,"name":"Twisted bow"}])
            runtime.catalogue.refresh=AsyncMock(return_value=True)
            self.assertEqual(runtime.command().name,"drop")
            self.assertEqual(await runtime.policies(),())
            first=await runtime.tick(channel)
            self.assertTrue(first["valuation_ready"])
            self.assertEqual(first["manual"],[])
            self.assertEqual(first["dink"],[])
            self.assertEqual(first["final_restored"],{"restored":[],"unresolved":[]})
            self.assertTrue(runtime.restored)
            second=await runtime.tick(channel)
            self.assertNotIn("final_restored",second)
            channel.send.assert_not_awaited()
            bot.fetch_user.assert_not_awaited()
            with runtime.ledger.transaction() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)
            channel.id=123
            with self.assertRaises(ValueError):
                await runtime.tick(channel)
