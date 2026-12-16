import tempfile
import unittest
from pathlib import Path
import sqlite3
from cp_ledger_bootstrap import initialize_schema

class BootstrapTests(unittest.TestCase):
    def test_disabled_and_empty_then_existing_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            self.assertEqual(initialize_schema({},root=root,require_mount=False),{"status":"disabled"})
            self.assertFalse((root/"clan_points").exists())
            enabled={"CP_LEDGER_INITIALIZE_ENABLED":"true"}
            self.assertEqual(initialize_schema(enabled,root=root,require_mount=False),{"status":"initialized_empty_schema"})
            path=root/"clan_points"/"review.sqlite3"
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone(),(0,))
                self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone(),(0,))
                db.execute("INSERT INTO reviewed_submissions VALUES ('preserve',1,'drops','2026-12-15','pending',1)")
            before=path.read_bytes()
            self.assertEqual(initialize_schema(enabled,root=root,require_mount=False),{"status":"existing_preserved"})
            self.assertEqual(path.read_bytes(),before)

    def test_reject_runtime_and_invalid_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            enabled={"CP_LEDGER_INITIALIZE_ENABLED":"true"}
            with self.assertRaises(ValueError):
                initialize_schema(dict(enabled,CP_REVIEW_RUNTIME_ENABLED="true"),root=root,require_mount=False)
            self.assertFalse((root/"clan_points").exists())
            with self.assertRaises(ValueError):
                initialize_schema(enabled,root=root,require_mount=True)
            directory=root/"clan_points"
            directory.mkdir()
            target=directory/"review.sqlite3"
            target.write_bytes(b"not a database")
            with self.assertRaises(ValueError):
                initialize_schema(enabled,root=root,require_mount=False)
            self.assertEqual(target.read_bytes(),b"not a database")
