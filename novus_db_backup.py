"""Private local SQLite snapshots. No network, restore, or live database writes."""
import asyncio
from contextlib import closing
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import time

log = logging.getLogger("novus.backup")

def verified(path):
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1", uri=True, timeout=10)) as db:
        return db.execute("PRAGMA quick_check").fetchall() == [("ok",)]

def snapshot(source, *, day=None, retention=3):
    source = Path(source)
    if not source.is_absolute() or not source.is_file() or source.is_symlink():
        raise ValueError("Persistent SQLite source unavailable")
    if not 1 <= retention <= 7:
        raise ValueError("Invalid backup retention")
    source = source.resolve()
    day = day or datetime.now(timezone.utc).date().isoformat()
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day):
        raise ValueError("Invalid backup date")
    root = source.parent / "novus-db-backups"
    root.mkdir(mode=0o700, exist_ok=True)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Invalid backup directory")
    target = root / (source.name + "." + day + ".snapshot")
    if target.is_symlink():
        raise ValueError("Invalid backup target")
    if target.is_file():
        try:
            if verified(target):
                return False
        except sqlite3.DatabaseError:
            # Replace a damaged same-day copy only after validating its replacement.
            log.warning("Existing daily snapshot failed integrity validation")
    # Keep headroom for the new snapshot and normal database writes.
    wal = source.with_name(source.name+"-wal")
    estimate = source.stat().st_size + (wal.stat().st_size if wal.is_file() else 0)
    if shutil.disk_usage(root).free < 2*estimate + 10*1024*1024:
        raise OSError("Insufficient storage headroom for snapshot")
    fd, name = tempfile.mkstemp(prefix=".snapshot-", dir=root)
    os.close(fd)
    tmp = Path(name)
    try:
        deadline = time.monotonic() + 60
        def progress(status, remaining, total):
            if time.monotonic() > deadline:
                raise TimeoutError("SQLite backup deadline exceeded")
        with closing(sqlite3.connect(source.as_uri()+"?mode=ro", uri=True, timeout=10)) as src:
            with closing(sqlite3.connect(tmp, timeout=10)) as dst:
                src.backup(dst, pages=128, sleep=0.1, progress=progress)
        if not verified(tmp):
            raise sqlite3.DatabaseError("Snapshot integrity check failed")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    # Prune only exact files created by this routine, after successful verification.
    pattern = re.compile(re.escape(source.name)+r"\.[0-9]{4}-[0-9]{2}-[0-9]{2}\.snapshot\Z")
    copies = sorted((p for p in root.iterdir() if pattern.fullmatch(p.name)
                     and p.is_file() and not p.is_symlink()), reverse=True)
    for old in copies[retention:]:
        old.unlink()
    return True

async def run_backups(paths, *, retention=3):
    """Attempt on startup and hourly; one verified copy per UTC calendar day."""
    while True:
        for source in paths:
            try:
                created = await asyncio.to_thread(snapshot, source, retention=retention)
                if created:
                    log.info("Verified local SQLite snapshot database=%s", Path(source).name)
            except (OSError, ValueError, sqlite3.Error):
                log.exception("SQLite snapshot deferred database=%s; retry scheduled", Path(source).name)
        await asyncio.sleep(3600)
