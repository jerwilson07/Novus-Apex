"""Explicit, schema-only CP ledger initialization; never start any award worker."""
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from contributions_review_ledger import ReviewLedger
from cp_ledger_preflight import inspect_ledger
from contributions_volume_lease import ledger_lease

BLOCKED_FLAGS=("CP_REVIEW_RUNTIME_ENABLED","CP_TRIAL_PROJECTION_ENABLED",
               "CP_RANK_REPORTS_ENABLED","CP_WEEKLY_OBSERVATION_ENABLED",
               "CP_CA_OBSERVATION_ENABLED","CP_PB_OBSERVATION_ENABLED",
               "CP_EVENT_NOTIFICATION_RECOVERY_ENABLED","CP_REJOIN_IMPORT_ENABLED",
               "CP_MIGRATION_MAINTENANCE","CP_MIGRATION_EXECUTION_ENABLED")

def initialize_schema(environ=None,*,root=Path("/data"),require_mount=True):
    env=os.environ if environ is None else environ
    if env.get("CP_LEDGER_INITIALIZE_ENABLED")!="true":
        return {"status":"disabled"}
    if any(env.get(key)=="true" for key in BLOCKED_FLAGS):
        raise ValueError("Schema initialization requires all CP runtime flags disabled")
    root=Path(root)
    if not root.is_absolute() or root.is_symlink() or not root.is_dir() or (require_mount and not os.path.ismount(root)):
        raise ValueError("Persistent CP volume required")
    directory=root/"clan_points"
    directory.mkdir(mode=0o700,exist_ok=True)
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Unsafe CP directory")
    with ledger_lease(directory):
        return _initialize_locked(env,root,require_mount=require_mount)

def _initialize_locked(env,root,*,require_mount):
    existing=inspect_ledger(root,require_mount=require_mount)
    if existing["status"]=="readable_schema":
        # Never alter a previously initialized database, even if it has rows.
        return {"status":"existing_preserved"}
    if existing["status"]=="departure_schema_upgrade_required":
        if env.get("CP_DEPARTURE_SCHEMA_UPGRADE_ENABLED")!="true":
            raise ValueError("Explicit departure schema upgrade approval required")
        ReviewLedger(root/"clan_points"/"review.sqlite3",allow_departure_schema_upgrade=True)
        result=inspect_ledger(root,require_mount=require_mount)
        if result["status"]!="readable_schema":
            raise ValueError("Departure schema upgrade readback failed")
        return {"status":"departure_schema_upgraded"}
    if existing["status"]!="ledger_absent":
        raise ValueError("Existing CP storage requires reconciliation")
    directory=root/"clan_points"
    directory.mkdir(mode=0o700,exist_ok=True)
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Unsafe CP directory")
    target=directory/"review.sqlite3"
    # Exclusive temporary file on the same volume. Publish only a verified,
    # fully initialized schema, with no rows or overwrite of an existing DB.
    fd,name=tempfile.mkstemp(prefix=".schema-",suffix=".sqlite3",dir=directory)
    os.close(fd)
    temp=Path(name)
    try:
        ReviewLedger(temp)
        with closing(sqlite3.connect(temp.as_uri()+"?mode=ro",uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            if db.execute("PRAGMA integrity_check").fetchall()!=[("ok",)]:
                raise ValueError("CP schema integrity check failed")
            tables=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            if not tables or any(not name.startswith("reviewed_") for name in tables):
                raise ValueError("Unexpected CP schema")
            for name in tables:
                if db.execute('SELECT EXISTS(SELECT 1 FROM "'+name+'" LIMIT 1)').fetchone()!=(0,):
                    raise ValueError("Schema initialization must not create records")
        with temp.open("rb") as handle:
            os.fsync(handle.fileno())
        try:
            os.link(temp,target,follow_symlinks=False)
        except FileExistsError:
            raise ValueError("CP ledger appeared during initialization; existing file preserved") from None
        dir_fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        temp.unlink(missing_ok=True)
    verified=inspect_ledger(root,require_mount=require_mount)
    if verified!={"status":"readable_schema","reviewed_point_rows":0}:
        raise ValueError("CP schema readback failed")
    return {"status":"initialized_empty_schema"}
