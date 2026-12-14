import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
from novus_db_backup import snapshot, verified

class SnapshotTests(unittest.TestCase):
    def test_wal_snapshot_and_bounded_retention(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/"test.sqlite3"
            with closing(sqlite3.connect(db)) as conn:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("CREATE TABLE entries (value INTEGER)")
                conn.execute("INSERT INTO entries VALUES (42)")
                conn.commit()
                for day in ("2026-12-11","2026-12-12","2026-12-13","2026-12-14"):
                    self.assertTrue(snapshot(db,day=day,retention=3))
                self.assertFalse(snapshot(db,day="2026-12-14",retention=3))
                root=db.parent/"novus-db-backups"
                self.assertEqual(len(list(root.glob("*.snapshot"))),3)
                target=root/"test.sqlite3.2026-12-14.snapshot"
                self.assertTrue(verified(target))
                with closing(sqlite3.connect(target)) as saved:
                    self.assertEqual(saved.execute("SELECT value FROM entries").fetchone(),(42,))
    def test_missing_source_never_creates_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/"missing.sqlite3"
            with self.assertRaises(ValueError):
                snapshot(db)
            self.assertFalse(db.exists())
    def test_low_space_preserves_previous_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/"test.sqlite3"
            with closing(sqlite3.connect(db)) as conn:
                conn.execute("CREATE TABLE entries (value INTEGER)")
            snapshot(db,day="2026-12-13")
            with patch("novus_db_backup.shutil.disk_usage",return_value=type("Disk",(),{"free":0})()):
                with self.assertRaises(OSError):
                    snapshot(db,day="2026-12-14")
            self.assertTrue(verified(db.parent/"novus-db-backups"/"test.sqlite3.2026-12-13.snapshot"))
    def test_corrupt_daily_copy_can_be_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/"test.sqlite3"
            with closing(sqlite3.connect(db)) as conn:
                conn.execute("CREATE TABLE entries (value INTEGER)")
            snapshot(db,day="2026-12-13")
            target=db.parent/"novus-db-backups"/"test.sqlite3.2026-12-13.snapshot"
            target.write_bytes(b"invalid SQLite data")
            self.assertTrue(snapshot(db,day="2026-12-13"))
            self.assertTrue(verified(target))
