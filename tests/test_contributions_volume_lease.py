import asyncio
import threading
import tempfile
import unittest
from pathlib import Path
from contributions_volume_lease import ledger_lease,finish_thread,VolumeLease

class FenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancellation_retains_lease_until_thread_finishes(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory=Path(tmp)
            started=threading.Event()
            release=threading.Event()
            done=threading.Event()
            def write():
                started.set()
                if not release.wait(5):
                    raise TimeoutError("test thread not released")
                done.set()
            async def maintenance():
                with ledger_lease(directory):
                    await finish_thread(write)
            task=asyncio.create_task(maintenance())
            try:
                self.assertTrue(await asyncio.to_thread(started.wait,2))
                task.cancel()
                await asyncio.sleep(0)
                task.cancel()
                await asyncio.sleep(0)
                self.assertFalse(task.done())
                with self.assertRaises(BlockingIOError):
                    VolumeLease(directory/"review-runtime.lock")
            finally:
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            self.assertTrue(done.is_set())
            with ledger_lease(directory):
                pass

    async def test_thread_normal_result_and_error(self):
        self.assertEqual(await finish_thread(lambda: 42),42)
        def fail():
            raise ValueError("fixture")
        with self.assertRaisesRegex(ValueError,"fixture"):
            await finish_thread(fail)
