import asyncio
import unittest
from unittest.mock import MagicMock
from novus_task_health import task_state, loop_state

class HealthTests(unittest.IsolatedAsyncioTestCase):
    async def test_task_state_distinguishes_failure_and_cancellation(self):
        async def fail():
            raise RuntimeError("synthetic")
        pending=asyncio.create_task(asyncio.sleep(60))
        failed=asyncio.create_task(fail())
        finished=asyncio.create_task(asyncio.sleep(0))
        self.assertEqual(task_state(pending),"running")
        pending.cancel()
        await asyncio.gather(pending,failed,finished,return_exceptions=True)
        self.assertEqual(task_state(pending),"cancelled")
        self.assertEqual(task_state(failed),"failed")
        self.assertEqual(task_state(finished),"finished")
        self.assertEqual(task_state(None),"not_started")

    async def test_discord_loop_state(self):
        loop=MagicMock()
        loop.is_running.return_value=True
        self.assertEqual(loop_state(loop),"running")
        loop.is_running.return_value=False
        loop.failed.return_value=True
        self.assertEqual(loop_state(loop),"failed")
        loop.failed.return_value=False
        self.assertEqual(loop_state(loop),"stopped")
        self.assertEqual(loop_state(None),"not_started")
