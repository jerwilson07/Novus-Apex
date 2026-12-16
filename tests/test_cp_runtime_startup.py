import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from contributions_runtime_startup import config,install,close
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
