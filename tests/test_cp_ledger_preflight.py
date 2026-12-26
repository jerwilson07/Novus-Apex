import sqlite3
import tempfile
import unittest
from pathlib import Path
from cp_ledger_preflight import inspect_ledger,REQUIRED
from contributions_review_ledger import ReviewLedger,CURRENT_POINTS_VIEW_SQL

class LedgerPreflightTests(unittest.TestCase):
    def test_absent_schema_and_readable_without_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            self.assertEqual(inspect_ledger(root,require_mount=False),{"status":"ledger_absent"})
            self.assertFalse((root/"clan_points").exists())
            path=root/"clan_points"/"review.sqlite3"
            path.parent.mkdir()
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE unrelated (x)")
            before=path.read_bytes()
            self.assertEqual(inspect_ledger(root,require_mount=False),{"status":"schema_incomplete"})
            self.assertEqual(path.read_bytes(),before)
            with sqlite3.connect(path) as db:
                for table,columns in REQUIRED.items():
                    db.execute("CREATE TABLE "+table+" ("+",".join(sorted(columns))+")")
            before=path.read_bytes()
            self.assertEqual(inspect_ledger(root,require_mount=False),{"status":"reset_view_incompatible"})
            self.assertEqual(path.read_bytes(),before)
            with sqlite3.connect(path) as db:
                db.execute(CURRENT_POINTS_VIEW_SQL)
            before=path.read_bytes()
            self.assertEqual(inspect_ledger(root,require_mount=False),{"status":"readable_schema","reviewed_point_rows":0})
            self.assertEqual(path.read_bytes(),before)

    def test_legacy_reset_view_is_held_without_rewriting_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            path=root/"clan_points"/"review.sqlite3"
            path.parent.mkdir()
            ledger=ReviewLedger(path)
            with ledger.transaction() as db:
                db.execute("DROP VIEW reviewed_current_points")
                db.execute("CREATE VIEW reviewed_current_points AS SELECT *,0 AS retained_pre_reset FROM reviewed_points")
            before=path.read_bytes()
            self.assertEqual(inspect_ledger(root,require_mount=False),{"status":"reset_view_incompatible"})
            self.assertEqual(path.read_bytes(),before)
            with self.assertRaisesRegex(ValueError,"migration reconciliation"):
                ReviewLedger(path)
            self.assertEqual(path.read_bytes(),before)


            from contributions_trial_projection import ReadOnlyLedger
            with self.assertRaisesRegex(ValueError,"migration reconciliation"):
                ReadOnlyLedger(path)
            self.assertEqual(path.read_bytes(),before)
