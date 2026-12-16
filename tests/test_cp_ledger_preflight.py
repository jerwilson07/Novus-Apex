import sqlite3
import tempfile
import unittest
from pathlib import Path
from cp_ledger_preflight import inspect_ledger,REQUIRED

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
            self.assertEqual(inspect_ledger(root,require_mount=False),{"status":"readable_schema","reviewed_point_rows":0})
            self.assertEqual(path.read_bytes(),before)
