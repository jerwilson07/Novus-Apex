"""Private staged screenshot archive for CP reviews.

Use a dedicated database on a persistent volume. No URLs, network downloads,
Discord posting, automatic purging, or scoring. A retained image is evidence
for staff review, not proof that the claimed game event is genuine.
"""
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from contributions_review_ledger import identifier
from contributions_policy import positive_int

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGES = 4
DEFAULT_CAPACITY = 512 * 1024 * 1024

@dataclass(frozen=True)
class Screenshot:
    media_type: str
    data: bytes

def image_digest(image):
    if not isinstance(image, Screenshot) or type(image.data) is not bytes:
        raise ValueError("Screenshot bytes required")
    data = image.data
    if not 1 <= len(data) <= MAX_IMAGE_BYTES:
        raise ValueError("Screenshot exceeds size limit")
    signatures = {
        "image/png": data.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/jpeg": data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"),
        "image/webp": len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP",
    }
    if image.media_type not in signatures or not signatures[image.media_type]:
        raise ValueError("Unsupported screenshot or signature mismatch")
    return hashlib.sha256(data).hexdigest()

class EvidenceArchive:
    def __init__(self, path, *, capacity_bytes=DEFAULT_CAPACITY):
        if not positive_int(capacity_bytes):
            raise ValueError("Positive archive capacity required")
        self.path = str(Path(path).resolve())
        self.capacity_bytes = capacity_bytes
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS evidence_blobs (
                digest TEXT PRIMARY KEY, media_type TEXT NOT NULL,
                data BLOB NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS evidence_manifests (
                event_key TEXT NOT NULL, revision INTEGER NOT NULL,
                archive_ref TEXT NOT NULL UNIQUE, digests TEXT NOT NULL,
                PRIMARY KEY(event_key,revision))""")

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.path, timeout=15)
        try:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _identity(event_key, revision):
        event_key = identifier(event_key,160,"event key")
        if not positive_int(revision):
            raise ValueError("Invalid evidence revision")
        return event_key, revision

    @staticmethod
    def _manifest(event_key, revision, digests):
        raw = json.dumps([event_key,revision,digests],separators=(",",":"))
        return "archive:" + hashlib.sha256(raw.encode()).hexdigest()

    def retain(self, event_key, revision, screenshots):
        """Atomically retain immutable proof before publishing a review card."""
        with self.transaction() as db:
            return self._retain_in_transaction(db,event_key,revision,screenshots)

    def _retain_in_transaction(self, db, event_key, revision, screenshots):
        """Internal primitive for a receipt and its proof in one archive transaction."""
        event_key, revision = self._identity(event_key, revision)
        if not isinstance(screenshots, (list,tuple)) or not 1 <= len(screenshots) <= MAX_IMAGES:
            raise ValueError("One to four screenshots required")
        images = [(image_digest(image),image) for image in screenshots]
        digests = [digest for digest,_ in images]
        if len(set(digests)) != len(digests):
            raise ValueError("Repeated screenshot in manifest")
        ref = self._manifest(event_key,revision,digests)
        encoded = json.dumps(digests,separators=(",",":"))
        existing = db.execute("SELECT archive_ref,digests FROM evidence_manifests WHERE event_key=? AND revision=?",
                              (event_key,revision)).fetchone()
        if existing is not None and existing != (ref,encoded):
            raise ValueError("Conflicting immutable evidence")
        new = []
        for digest,image in images:
            old = db.execute("SELECT media_type,data FROM evidence_blobs WHERE digest=?",(digest,)).fetchone()
            if old is None:
                if existing is not None:
                    raise ValueError("Stored evidence missing; reconcile privately")
                new.append((digest,image.media_type,image.data))
            elif old != (image.media_type,image.data):
                raise ValueError("Stored evidence integrity mismatch")
        if new:
            used = db.execute("SELECT COALESCE(SUM(length(data)),0) FROM evidence_blobs").fetchone()[0]
            if used + sum(len(row[2]) for row in new) > self.capacity_bytes:
                raise OverflowError("Evidence capacity reached; retain original submission")
            db.executemany("INSERT INTO evidence_blobs VALUES (?,?,?)",new)
        if existing is None:
            db.execute("INSERT INTO evidence_manifests VALUES (?,?,?,?)",(event_key,revision,ref,encoded))
        return ref

    def read(self, event_key, revision, archive_ref):
        """Return verified bytes to an authorized caller; authorization is external."""
        event_key, revision = self._identity(event_key, revision)
        with self.transaction() as db:
            row = db.execute("SELECT archive_ref,digests FROM evidence_manifests WHERE event_key=? AND revision=?",
                             (event_key,revision)).fetchone()
            if row is None or row[0] != archive_ref:
                raise ValueError("Evidence reference does not match submission")
            digests = json.loads(row[1])
            if (not isinstance(digests,list) or not 1 <= len(digests) <= MAX_IMAGES
                    or self._manifest(event_key,revision,digests) != archive_ref):
                raise ValueError("Evidence manifest integrity mismatch")
            result = []
            for digest in digests:
                blob = db.execute("SELECT media_type,data FROM evidence_blobs WHERE digest=?",(digest,)).fetchone()
                if blob is None:
                    raise ValueError("Archived screenshot missing")
                screenshot = Screenshot(*blob)
                if image_digest(screenshot) != digest:
                    raise ValueError("Archived screenshot integrity mismatch")
                result.append(screenshot)
            return tuple(result)

    def verify(self, event_key, revision, archive_ref):
        try:
            self.read(event_key,revision,archive_ref)
        except (ValueError,TypeError,sqlite3.Error):
            return False
        return True



