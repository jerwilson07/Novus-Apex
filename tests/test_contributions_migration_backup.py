import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
from contributions_migration_backup import capture_checkpoint,sha256,FILES,verify_retrieved_checkpoint
from contributions_review_ledger import ReviewLedger
from contributions_manual_achievement import AchievementClaims

class MigrationCheckpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.data=self.root/"clan_points"
        self.data.mkdir()
        self.ledger=ReviewLedger(self.data/FILES[0])
        AchievementClaims(self.data/FILES[1])
        self.when=datetime(2026,12,21,tzinfo=timezone.utc)

    def add_credit(self,key,points):
        self.ledger.submit(key,10,"drops",self.when,{10:points},"fixture-only","fixture")
        self.ledger.decide(key,"approve:"+key,99,"approve",1,staff_ids={99},
            active_recipient_ids={10},approved_policy_versions={"fixture-only"})

    def test_restore_checkpoint_recovers_prebatch_state_and_preserves_wal(self):
        self.add_credit("fixture:before",30)
        with closing(sqlite3.connect(self.data/FILES[0])) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
            writer.execute("CREATE TABLE fixture_wal(value INTEGER)")
            writer.execute("INSERT INTO fixture_wal VALUES (42)")
            writer.commit()
            receipt=capture_checkpoint(self.root,"a"*64)
            self.assertTrue(receipt["restoration_rehearsed"])
            saved=self.data/"migration-checkpoints"/receipt["checkpoint_id"]
            self.assertEqual(json.loads((saved/"receipt.json").read_text()),receipt)
            for name,meta in receipt["files"].items():
                self.assertEqual(sha256(saved/name),meta["sha256"])
            self.add_credit("fixture:after",100)
            self.assertEqual(self.ledger.totals(10)["points"],130)
            import shutil
            restored=self.root/"scratch-restoration.sqlite3"
            shutil.copyfile(saved/FILES[0],restored)
            self.assertEqual(ReviewLedger(restored).totals(10)["points"],30)
            with closing(sqlite3.connect(restored)) as db:
                self.assertEqual(db.execute("SELECT value FROM fixture_wal").fetchone(),(42,))
            self.assertEqual(sha256(saved/FILES[0]),receipt["files"][FILES[0]]["sha256"])
        self.assertEqual(self.ledger.totals(10)["points"],130)
        second=capture_checkpoint(self.root,"a"*64)
        self.assertNotEqual(second["checkpoint_id"],receipt["checkpoint_id"])
        self.assertTrue(saved.exists())

    def test_missing_or_corrupt_sources_never_publish_checkpoint(self):
        archive=self.data/FILES[1]
        archive.unlink()
        with self.assertRaises(ValueError):
            capture_checkpoint(self.root,"a"*64)
        self.assertFalse(archive.exists())
        archive.write_bytes(b"not a database")
        with self.assertRaises((sqlite3.DatabaseError,ValueError)):
            capture_checkpoint(self.root,"a"*64)
        self.assertEqual(list((self.data/"migration-checkpoints").iterdir()),[])

    def test_insufficient_space_does_not_remove_existing_checkpoint(self):
        existing=capture_checkpoint(self.root,"a"*64)
        saved=self.data/"migration-checkpoints"/existing["checkpoint_id"]
        with patch("contributions_migration_backup.shutil.disk_usage") as usage:
            usage.return_value.free=0
            with self.assertRaises(OSError):
                capture_checkpoint(self.root,"a"*64)
        self.assertEqual(sha256(saved/FILES[0]),existing["files"][FILES[0]]["sha256"])

    def test_retrieved_copy_verification_isolated_and_not_an_attestation(self):
        import shutil
        self.add_credit("fixture:before",30)
        receipt=capture_checkpoint(self.root,"a"*64)
        source=self.data/"migration-checkpoints"/receipt["checkpoint_id"]
        downloaded=self.root/"retrieved"
        shutil.copytree(source,downloaded)
        self.add_credit("fixture:after",100)
        result=verify_retrieved_checkpoint(downloaded,"a"*64)
        self.assertTrue(result["isolated_restore_verified"])
        self.assertFalse(result["storage_provenance_verified"])
        self.assertFalse(result["role_snapshot_verified"])
        self.assertEqual(result["files_verified"],2)
        self.assertEqual(self.ledger.totals(10)["points"],130)
        self.assertEqual(sha256(downloaded/FILES[0]),receipt["files"][FILES[0]]["sha256"])
        with self.assertRaises(ValueError):
            verify_retrieved_checkpoint(downloaded,"b"*64)
        path=downloaded/FILES[0]
        raw=path.read_bytes()
        path.write_bytes(raw[:-1]+bytes([raw[-1]^1]))
        with self.assertRaisesRegex(ValueError,"hash mismatch"):
            verify_retrieved_checkpoint(downloaded,"a"*64)
        path.write_bytes(raw)
        (downloaded/"unexpected").write_text("fixture")
        with self.assertRaisesRegex(ValueError,"inventory"):
            verify_retrieved_checkpoint(downloaded,"a"*64)
        (downloaded/"unexpected").unlink()
        path.unlink()
        path.symlink_to(source/FILES[0])
        with self.assertRaises(ValueError):
            verify_retrieved_checkpoint(downloaded,"a"*64)
