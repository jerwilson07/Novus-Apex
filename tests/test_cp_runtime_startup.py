import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock,patch
from contributions_runtime_startup import config,install,close,RuntimeLease
from cp_ledger_bootstrap import initialize_schema

class StartupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.env={"CP_REVIEW_RUNTIME_ENABLED":"true",
            "CP_MEMBERSHIP_HOST":"novus-sync-production.up.railway.app",
            "CP_MEMBERSHIP_TOKEN":"a"*64,
            "CP_PROGRAM_STARTED_AT":"2026-12-16T15:00:00Z",
            "CP_WIKI_USER_AGENT":"Novus test fixture",
            "CP_PROOF_ARCHIVE_THREAD_ID":"1532827868155871343"}
    async def test_disabled_is_inert(self):
        self.assertIsNone(await install(NS(),{},root=self.root,require_mount=False))
        self.assertEqual(list(self.root.iterdir()),[])
        await close(None)
    async def test_verified_storage_and_config(self):
        with self.assertRaises(ValueError):
            config(self.env,root=self.root,require_mount=False)
        initialize_schema({"CP_LEDGER_INITIALIZE_ENABLED":"true"},root=self.root,require_mount=False)
        settings=config(self.env,root=self.root,require_mount=False)
        self.assertEqual(settings["root"],self.root/"clan_points")
        self.assertIsNone(settings["exchange"])
        for changes in ({"CP_LEDGER_INITIALIZE_ENABLED":"true"},{"CP_PROOF_ARCHIVE_THREAD_ID":""},
                        {"CP_MEMBERSHIP_HOST":"other.example.com"},{"CP_PROGRAM_STARTED_AT":"2026-12-16"},
                        {"CP_DINK_IMPORT_ENABLED":"true","CP_DINK_RECEIVER_ORIGIN":"https://novus-dink.up.railway.app","DINK_OBSERVATION_EXCHANGE_KEY":"a"*64}):
            with self.assertRaises(ValueError):
                config(self.env|changes,root=self.root,require_mount=False)
        settings=config(self.env|{"CP_DINK_IMPORT_ENABLED":"true",
            "CP_DINK_RECEIVER_ORIGIN":"https://novus-dink.up.railway.app",
            "DINK_OBSERVATION_EXCHANGE_KEY":"b"*64},root=self.root,require_mount=False)
        self.assertEqual(settings["exchange"][1],bytes.fromhex("b"*64))

    async def test_exclusive_lease_and_shutdown_release(self):
        path=self.root/"review-runtime.lock"
        lease=RuntimeLease(path)
        try:
            with self.assertRaises(BlockingIOError):
                RuntimeLease(path)
            task=asyncio.create_task(asyncio.sleep(3600))
            session=NS(close=AsyncMock(side_effect=RuntimeError("shutdown error")))
            with self.assertRaises(RuntimeError):
                await close((session,task,lease))
            self.assertTrue(task.cancelled())
            session.close.assert_awaited_once()
            replacement=RuntimeLease(path)
            replacement.close()
        finally:
            lease.close()

    async def test_install_conflicting_lease_is_inert(self):
        initialize_schema({"CP_LEDGER_INITIALIZE_ENABLED":"true"},root=self.root,require_mount=False)
        path=self.root/"clan_points"/"review-runtime.lock"
        lease=RuntimeLease(path)
        bot=NS(tree=NS(get_command=lambda *args,**kwargs:None))
        try:
            with patch("contributions_runtime_startup.aiohttp.ClientSession") as session:
                with self.assertRaises(BlockingIOError):
                    await install(bot,self.env,root=self.root,require_mount=False)
                session.assert_not_called()
            self.assertFalse((path.parent/"manual_intake.sqlite3").exists())
        finally:
            lease.close()

    async def test_install_failure_releases_lease(self):
        initialize_schema({"CP_LEDGER_INITIALIZE_ENABLED":"true"},root=self.root,require_mount=False)
        path=self.root/"clan_points"/"review-runtime.lock"
        bot=NS(tree=NS(get_command=lambda *args,**kwargs:None))
        with patch("contributions_runtime_startup.aiohttp.ClientSession",side_effect=RuntimeError("fixture failure")):
            with self.assertRaises(RuntimeError):
                await install(bot,self.env,root=self.root,require_mount=False)
        lease=RuntimeLease(path)
        lease.close()

    async def test_lease_refuses_symlink(self):
        target=self.root/"target"
        target.write_text("untouched")
        path=self.root/"review-runtime.lock"
        path.symlink_to(target)
        with self.assertRaises(OSError):
            RuntimeLease(path)
        self.assertEqual(target.read_text(),"untouched")
