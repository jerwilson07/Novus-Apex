import unittest
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock, patch
from contributions_review_runtime import configured_runtime, ReviewRuntime

class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    def test_disabled_default_does_not_open_storage(self):
        with patch("contributions_review_runtime.ReviewLedger") as ledger:
            self.assertIsNone(configured_runtime(Obj(),{}))
            ledger.assert_not_called()

    def test_recovery_only_requires_persistent_volume(self):
        with patch("contributions_review_runtime.os.path.ismount",return_value=False):
            with self.assertRaises(ValueError):
                configured_runtime(Obj(),{"CP_REVIEW_RUNTIME_ENABLED":"true",
                                          "CP_REVIEW_RUNTIME_MODE":"recovery_only"})
        with self.assertRaises(ValueError):
            configured_runtime(Obj(),{"CP_REVIEW_RUNTIME_ENABLED":"true",
                                      "CP_REVIEW_RUNTIME_MODE":"live"})

    async def test_tick_paginates_and_waits_for_ready(self):
        runtime=ReviewRuntime.__new__(ReviewRuntime)
        runtime.bot=Obj(is_ready=Mock(return_value=False))
        runtime.controller=Obj(register_page=AsyncMock(side_effect=[123,None]))
        runtime.worker=Obj(recover_page=AsyncMock(side_effect=[
            {"next_after":"action:1","results":[("action:1","done")]},
            {"next_after":None,"results":[]}]))
        runtime.register_after=0
        runtime.delivery_after=None
        await runtime.tick()
        runtime.controller.register_page.assert_not_awaited()
        runtime.bot.is_ready.return_value=True
        await runtime.tick()
        self.assertEqual(runtime.register_after,123)
        self.assertEqual(runtime.delivery_after,"action:1")
        await runtime.tick()
        runtime.controller.register_page.assert_awaited_with(after=123,limit=100)
        runtime.worker.recover_page.assert_awaited_with(after="action:1",limit=100)
        self.assertEqual(runtime.register_after,0)
        self.assertIsNone(runtime.delivery_after)

    async def test_start_is_idempotent_and_close_stops_views(self):
        import asyncio
        runtime=ReviewRuntime.__new__(ReviewRuntime)
        runtime.task=None
        runtime.run=AsyncMock(side_effect=lambda: None)
        view=Obj(stop=Mock())
        runtime.controller=Obj(views={123:view})
        runtime.start()
        task=runtime.task
        runtime.start()
        self.assertIs(runtime.task,task)
        await runtime.close()
        self.assertIsNone(runtime.task)
        view.stop.assert_called_once()
        self.assertEqual(runtime.controller.views,{})


    def test_volume_lease_rejects_second_worker_and_releases(self):
        import tempfile
        from pathlib import Path
        from contributions_review_runtime import VolumeLease
        with tempfile.TemporaryDirectory() as tmp:
            lock=Path(tmp)/"review-runtime.lock"
            first=VolumeLease(lock)
            try:
                with self.assertRaises(BlockingIOError):
                    VolumeLease(lock)
            finally:
                first.close()
            second=VolumeLease(lock)
            second.close()
            second.close()

    async def test_close_stops_worker_before_releasing_lease(self):
        import asyncio
        runtime=ReviewRuntime.__new__(ReviewRuntime)
        runtime.task=None
        runtime.controller=Obj(views={})
        runtime.worker=Obj(lock=asyncio.Lock(),stopped=False)
        runtime.lease=Obj(close=Mock(side_effect=lambda:self.assertTrue(runtime.worker.stopped)))
        lease=runtime.lease
        await runtime.close()
        lease.close.assert_called_once()
        self.assertIsNone(runtime.lease)


    async def test_notification_recovery_optional_and_bounded(self):
        runtime=ReviewRuntime.__new__(ReviewRuntime)
        runtime.bot=Obj(is_ready=Mock(return_value=True))
        runtime.controller=Obj(register_page=AsyncMock(return_value=None))
        runtime.worker=Obj(recover_page=AsyncMock(return_value={"results":[],"next_after":None}))
        runtime.register_after=0
        runtime.delivery_after=None
        runtime.notification_after=""
        runtime.event_notifications=Obj(recover_page=AsyncMock(side_effect=[
            {"results":[("review:1","unknown")],"next_after":"review:1"},
            {"results":[],"next_after":""}]))
        await runtime.tick()
        runtime.event_notifications.recover_page.assert_awaited_with(after="",limit=25)
        await runtime.tick()
        runtime.event_notifications.recover_page.assert_awaited_with(after="review:1",limit=25)
        self.assertEqual(runtime.notification_after,"")


    async def test_weekly_capture_runs_without_commands_and_is_throttled(self):
        runtime=ReviewRuntime.__new__(ReviewRuntime)
        runtime.bot=Obj(is_ready=Mock(return_value=True))
        runtime.controller=Obj(register_page=AsyncMock(return_value=None))
        runtime.worker=Obj(recover_page=AsyncMock(return_value={"results":[],"next_after":None}))
        runtime.register_after=0
        runtime.delivery_after=None
        runtime.event_notifications=None
        runtime.weekly_next=0
        runtime.weekly_observation=AsyncMock(return_value={"observed":1,"conflicts":0})
        await runtime.tick()
        await runtime.tick()
        runtime.weekly_observation.assert_awaited_once()


    async def test_ca_capture_runs_automatically_and_is_throttled(self):
        runtime=ReviewRuntime.__new__(ReviewRuntime)
        runtime.bot=Obj(is_ready=Mock(return_value=True))
        runtime.controller=Obj(register_page=AsyncMock(return_value=None))
        runtime.worker=Obj(recover_page=AsyncMock(return_value={"results":[],"next_after":None}))
        runtime.register_after=0
        runtime.delivery_after=None
        runtime.event_notifications=None
        runtime.weekly_observation=None
        runtime.ca_next=0
        runtime.ca_observation=AsyncMock(return_value={"queued":2,"unchanged":0,"held":0})
        await runtime.tick()
        await runtime.tick()
        runtime.ca_observation.assert_awaited_once()

    def test_dink_import_requires_explicit_independent_scope(self):
        from contributions_review_runtime import configured_dink_loader
        self.assertIsNone(configured_dink_loader({}))
        config={"CP_DINK_OBSERVATION_IMPORT_ENABLED":"true",
                "CP_DINK_OBSERVATION_WOM_ID":"12345",
                "CP_DINK_OBSERVATION_HTTPS_ORIGIN":"https://dink-pilot.up.railway.app",
                "CP_DINK_OBSERVATION_HTTPS_HOST":"dink-pilot.up.railway.app",
                "DINK_OBSERVATION_EXPORT_KEY":"ab"*32}
        loader,scope,cursor=configured_dink_loader(config)
        self.assertTrue(callable(loader))
        self.assertEqual((scope,cursor),(12345,0))
        for change in ({"DINK_REGISTRY_KEY":"ab"*32},{"CP_DINK_OBSERVATION_WOM_ID":""},
                       {"CP_DINK_OBSERVATION_INITIAL_CURSOR":"-1"},
                       {"CP_DINK_OBSERVATION_HTTPS_ORIGIN":"https://wrong.up.railway.app"}):
            with self.assertRaises(ValueError):
                configured_dink_loader(dict(config,**change))

    async def test_dink_capture_runs_only_when_configured_and_is_throttled(self):
        runtime=ReviewRuntime.__new__(ReviewRuntime)
        runtime.bot=Obj(is_ready=Mock(return_value=True))
        runtime.controller=Obj(register_page=AsyncMock(return_value=None))
        runtime.worker=Obj(recover_page=AsyncMock(return_value={"results":[],"next_after":None}))
        runtime.register_after=0
        runtime.delivery_after=None
        runtime.dink_observation=None
        await runtime.tick()
        runtime.dink_observation=AsyncMock(return_value={"status":"retained"})
        runtime.dink_next=0
        runtime.dink_last_block=None
        await runtime.tick()
        await runtime.tick()
        runtime.dink_observation.assert_awaited_once()

    def test_review_runtime_cannot_start_in_migration_maintenance(self):
        for flag in ("CP_MIGRATION_MAINTENANCE","CP_MIGRATION_EXECUTION_ENABLED"):
            with patch("contributions_review_runtime.ReviewLedger") as ledger:
                with self.assertRaisesRegex(ValueError,"migration maintenance"):
                    configured_runtime(Obj(),{"CP_REVIEW_RUNTIME_ENABLED":"true","CP_REVIEW_RUNTIME_MODE":"recovery_only",flag:"true"})
                ledger.assert_not_called()
