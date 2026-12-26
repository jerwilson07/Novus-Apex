import tempfile
import unittest
from pathlib import Path
import sqlite3
from cp_ledger_bootstrap import initialize_schema
from contributions_review_ledger import ReviewLedger,LEGACY_POINTS_VIEW_SQL
from cp_ledger_preflight import inspect_ledger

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

    def test_exact_old_view_requires_explicit_schema_upgrade(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            enabled={"CP_LEDGER_INITIALIZE_ENABLED":"true"}
            initialize_schema(enabled,root=root,require_mount=False)
            path=root/"clan_points"/"review.sqlite3"
            with sqlite3.connect(path) as db:
                db.execute("DROP VIEW reviewed_current_points")
                db.execute("DROP TABLE reviewed_departure_resets")
                db.execute(LEGACY_POINTS_VIEW_SQL)
                db.execute("INSERT INTO reviewed_submissions VALUES ('preserve',1,'drops','2026-12-15','pending',1)")
            before=path.read_bytes()
            self.assertEqual(inspect_ledger(root,require_mount=False),{"status":"departure_schema_upgrade_required"})
            with self.assertRaises(ValueError):
                initialize_schema(enabled,root=root,require_mount=False)
            self.assertEqual(path.read_bytes(),before)
            with self.assertRaises(ValueError):
                ReviewLedger(path)
            self.assertEqual(path.read_bytes(),before)
            approved=dict(enabled,CP_DEPARTURE_SCHEMA_UPGRADE_ENABLED="true")
            self.assertEqual(initialize_schema(approved,root=root,require_mount=False),{"status":"departure_schema_upgraded"})
            self.assertEqual(inspect_ledger(root,require_mount=False),{"status":"readable_schema","reviewed_point_rows":0})
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone(),(1,))
                self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_departure_resets").fetchone(),(0,))
            self.assertEqual(initialize_schema(approved,root=root,require_mount=False),{"status":"existing_preserved"})

    def test_schema_initialization_cannot_overlap_recovery_or_migration(self):
        from contributions_volume_lease import ledger_lease
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            directory=root/"clan_points"
            directory.mkdir()
            env={"CP_LEDGER_INITIALIZE_ENABLED":"true"}
            for flag in ("CP_MIGRATION_MAINTENANCE","CP_MIGRATION_EXECUTION_ENABLED"):
                with self.assertRaises(ValueError):
                    initialize_schema({**env,flag:"true"},root=root,require_mount=False)
            with ledger_lease(directory):
                with self.assertRaises(BlockingIOError):
                    initialize_schema(env,root=root,require_mount=False)
                self.assertFalse((directory/"review.sqlite3").exists())
            self.assertEqual(initialize_schema(env,root=root,require_mount=False),{"status":"initialized_empty_schema"})
