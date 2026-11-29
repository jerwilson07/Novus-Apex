import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock
from types import SimpleNamespace
import bot

class ReliabilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_duplicate_is_atomic_and_rejected_can_resubmit(self):
        with tempfile.TemporaryDirectory() as d, patch.object(bot,"DBPATH",str(Path(d)/"pb.db")):
            store=bot.Store()
            await store.open()
            try:
                args=("key",1,2,"Bosses","Hespori","Standard","Player","2",46800,None,"proof")
                first,created=await store.add_once(*args)
                self.assertTrue(created)
                again,created=await store.add_once(*args)
                self.assertEqual(again,first)
                self.assertFalse(created)
                await store.conn.execute("UPDATE submissions SET status='rejected' WHERE id=?",(first,))
                await store.conn.commit()
                replacement,created=await store.add_once(*args)
                self.assertTrue(created)
                self.assertNotEqual(replacement,first)
            finally:
                await store.conn.close()

    async def test_unchanged_content_skips_patch(self):
        message=SimpleNamespace(content="same",attachments=[],components=[],edit=AsyncMock())
        self.assertIs(await bot.edit_if_changed(message,content="same"),message)
        message.edit.assert_not_awaited()
        await bot.edit_if_changed(message,content="new")
        message.edit.assert_awaited_once_with(content="new")
