import sqlite3
import tempfile
import unittest
from pathlib import Path
from contributions_evidence_archive import EvidenceArchive, Screenshot, MAX_IMAGE_BYTES

def png(suffix=b"fixture"):
    # Minimal signature fixtures test archival, not image decoding.
    return Screenshot("image/png", b"\x89PNG\r\n\x1a\n"+suffix)

class EvidenceArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"proof.sqlite3"
        self.archive=EvidenceArchive(self.path)

    def test_retention_restart_and_exact_replay(self):
        images=(png(),png(b"second"))
        ref=self.archive.retain("drop:1",1,images)
        self.archive=EvidenceArchive(self.path)
        self.assertEqual(self.archive.read("drop:1",1,ref),images)
        self.assertEqual(self.archive.retain("drop:1",1,images),ref)
        self.assertTrue(self.archive.verify("drop:1",1,ref))
        self.assertFalse(self.archive.verify("drop:2",1,ref))
        self.assertFalse(self.archive.verify("drop:1",2,ref))

    def test_immutable_revision_and_distinct_event(self):
        ref=self.archive.retain("drop:1",1,[png()])
        with self.assertRaises(ValueError):
            self.archive.retain("drop:1",1,[png(b"changed")])
        self.assertNotEqual(self.archive.retain("drop:1",2,[png()]),ref)
        self.assertNotEqual(self.archive.retain("drop:2",1,[png()]),ref)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM evidence_blobs").fetchone()[0],1)

    def test_corruption_blocks_verification_and_replay(self):
        ref=self.archive.retain("drop:1",1,[png()])
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE evidence_blobs SET data=?",(png(b"altered").data,))
        self.assertFalse(self.archive.verify("drop:1",1,ref))
        with self.assertRaises(ValueError):
            self.archive.retain("drop:1",1,[png()])

    def test_capacity_failure_is_atomic(self):
        self.archive=EvidenceArchive(self.path,capacity_bytes=len(png().data))
        ref=self.archive.retain("drop:1",1,[png()])
        with self.assertRaises(OverflowError):
            self.archive.retain("drop:2",1,[png(b"new")])
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM evidence_manifests").fetchone()[0],1)
        self.assertTrue(self.archive.verify("drop:1",1,ref))
        self.archive.retain("drop:2",1,[png()]) # deduplicated content

    def test_invalid_inputs(self):
        for images in ([],[png()]*5,[png(),png()],
                       [Screenshot("image/png",b"not an image")],
                       [Screenshot("image/gif",b"GIF89a")],
                       [png(b"x"*MAX_IMAGE_BYTES)]):
            with self.subTest(count=len(images)),self.assertRaises(ValueError):
                self.archive.retain("drop:1",1,images)
        for revision in (0,-1,True):
            with self.assertRaises(ValueError):
                self.archive.retain("drop:1",revision,[png()])
