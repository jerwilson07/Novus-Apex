"""Private pre-migration checkpoint. Never restores over a live database."""
from contextlib import closing
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import time
import uuid
from contributions_review_ledger import current_points_view_matches

FILES=("review.sqlite3","manual_achievements.sqlite3")
MAX_CHECKPOINTS=8

def sha256(path):
    result=hashlib.sha256()
    with path.open("rb") as src:
        for block in iter(lambda:src.read(1024*1024),b""):
            result.update(block)
    return result.hexdigest()

def verify_copy(path,name):
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True,timeout=5)) as db:
        if db.execute("PRAGMA quick_check").fetchall()!=[("ok",)]:
            raise ValueError("Checkpoint SQLite integrity verification failed")
        if name=="review.sqlite3":
            if not current_points_view_matches(db):
                raise ValueError("Checkpoint ledger schema incompatible")
        elif not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='manual_achievement_claims'").fetchone():
            raise ValueError("Checkpoint manual achievement archive incompatible")

def copy_sqlite(source,target):
    deadline=time.monotonic()+60
    def progress(status,remaining,total):
        if time.monotonic()>deadline:
            raise TimeoutError("Migration checkpoint backup timed out")
    with closing(sqlite3.connect(source.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)) as src:
        with closing(sqlite3.connect(target,timeout=5)) as dst:
            src.backup(dst,pages=128,sleep=.05,progress=progress)
            dst.execute("PRAGMA journal_mode=DELETE")
    os.chmod(target,0o600)

def capture_checkpoint(root,fingerprint):
    """Call under the migration maintenance lock, before opening a writer.

    Each invocation captures fresh coherent SQLite copies (including WAL
    commits), verifies a separate restored scratch copy, then publishes a
    private receipt. It is a same-volume recovery checkpoint, not a substitute
    for an independently retained off-volume backup or a role rollback plan.
    """
    root=Path(root)
    data=root/"clan_points"
    if (not root.is_absolute() or root.is_symlink() or data.is_symlink()
            or not data.is_dir() or not isinstance(fingerprint,str)
            or not re.fullmatch(r"[0-9a-f]{64}",fingerprint)):
        raise ValueError("Persistent checkpoint scope required")
    sources=[data/name for name in FILES]
    if any(p.is_symlink() or not p.is_file() for p in sources):
        raise ValueError("Existing migration databases required")
    backups=data/"migration-checkpoints"
    backups.mkdir(mode=0o700,exist_ok=True)
    if backups.is_symlink() or not backups.is_dir():
        raise ValueError("Unsafe checkpoint directory")
    if len(list(backups.iterdir()))>=MAX_CHECKPOINTS:
        raise ValueError("Checkpoint capacity reached; reconcile retained backups")
    estimate=0
    for src in sources:
        wal=src.with_name(src.name+"-wal")
        if wal.is_symlink():
            raise ValueError("Unsafe SQLite WAL path")
        estimate+=src.stat().st_size+(wal.stat().st_size if wal.is_file() else 0)
    if shutil.disk_usage(backups).free<3*estimate+10*1024*1024:
        raise OSError("Insufficient checkpoint storage headroom")
    ident=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix=".partial-",dir=backups) as temp:
        staging=Path(temp)/"checkpoint"
        staging.mkdir(mode=0o700)
        files={}
        for src in sources:
            saved=staging/src.name
            copy_sqlite(src,saved)
            verify_copy(saved,src.name)
            digest=sha256(saved)
            # Rehearse restoration only into an isolated scratch filename.
            restored=Path(temp)/("restored-"+src.name)
            shutil.copyfile(saved,restored)
            if sha256(restored)!=digest:
                raise ValueError("Checkpoint copy hash mismatch")
            verify_copy(restored,src.name)
            restored.unlink()
            with saved.open("rb") as handle:
                os.fsync(handle.fileno())
            files[src.name]={"sha256":digest,"bytes":saved.stat().st_size}
        receipt={"checkpoint_id":ident,"manifest_fingerprint":fingerprint,
                 "created_at":datetime.now(timezone.utc).isoformat(),
                 "restoration_rehearsed":True,"files":files}
        meta=staging/"receipt.json"
        with meta.open("x",encoding="utf-8") as output:
            os.fchmod(output.fileno(),0o600)
            json.dump(receipt,output,sort_keys=True,separators=(",",":"))
            output.flush()
            os.fsync(output.fileno())
        # Same-filesystem atomic publication; never replace an earlier backup.
        target=backups/ident
        os.rename(staging,target)
        fd=os.open(backups,os.O_RDONLY|os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    return receipt
