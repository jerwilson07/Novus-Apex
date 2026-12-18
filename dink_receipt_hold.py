"""Explicit, private preservation of one authorized pilot loot receipt.

This is a transport receipt, not a verified game acquisition or CP award.
No raw metadata, tokens, fingerprints, arbitrary text or Discord submissions
are copied. The original queue and its retention policy stay unchanged.
"""
import asyncio
import hashlib
import json
import logging
import os
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from dink_feed_gate import decode_notification, membership_index
from dink_feed_ingress import MAX_IMAGE
from dink_receipt_readback import loot_detail, read_only, valid_positive, validate_image
from novus_db_backup import snapshot as backup_snapshot

log = logging.getLogger("novus.dink.pilot")
MAX_MATCH_SCAN = 50
MAX_ARCHIVES = 10


def hold_config(env):
    if env.get("DINK_PILOT_RECEIPT_HOLD_ENABLED") != "true":
        return None
    received = env.get("DINK_PILOT_RECEIPT_HOLD_AT", "")
    item = env.get("DINK_PILOT_RECEIPT_HOLD_ITEM_ID", "")
    if not re.fullmatch(r"[1-9][0-9]{0,10}", received) or not re.fullmatch(r"[1-9][0-9]{0,9}", item):
        raise ValueError("Explicit receipt timestamp and item ID required")
    received, item = int(received), int(item)
    if not valid_positive(item):
        raise ValueError("Invalid receipt item ID")
    return received, item


def authorized_scope(root, registry, now):
    wid = membership_index(registry, now=now).get("vecs")
    if wid is None:
        raise ValueError("Authorized pilot scope unavailable")
    with closing(read_only(root, "dink_feed_tokens.sqlite3")) as db:
        if db.execute("SELECT wom_id FROM tokens WHERE wom_id=?", (wid,)).fetchone() != (wid,):
            raise ValueError("Pilot enrollment unavailable")
    return wid


def find_receipt(root, wid, received, item):
    """Read the exact pilot receipt in one query-only transaction."""
    with closing(read_only(root, "dink_feed_observations.sqlite3")) as db:
        rows = db.execute("""SELECT id,metadata,status,LENGTH(screenshot)
            FROM observations WHERE received=? ORDER BY id LIMIT ?""",
            (received, MAX_MATCH_SCAN + 1)).fetchall()
        if len(rows) > MAX_MATCH_SCAN:
            raise ValueError("Ambiguous receipt window")
        matches = []
        for ident, raw, status, size in rows:
            if not isinstance(raw, str) or len(raw) > 256 * 1024:
                raise ValueError("Invalid receipt metadata")
            data = decode_notification(raw.encode("utf-8"))
            if type(data.get("wom_id")) is not int:
                raise ValueError("Invalid receipt owner")
            if data["wom_id"] != wid or data.get("type") != "LOOT":
                continue
            if status != "observation_only" or data.get("status") != "membership_matched_unverified_origin":
                raise ValueError("Unrecognized receipt state")
            extra = data.get("extra")
            if loot_detail(extra) is None:
                raise ValueError("Malformed recorded loot")
            picked = [row for row in extra["items"] if row["id"] == item]
            if picked:
                if type(size) is not int or not 0 < size <= MAX_IMAGE:
                    raise ValueError("Receipt has no bounded screenshot")
                row = picked[0]
                price = row.get("reported_price")
                price = price if type(price) is int and 0 <= price <= 2**31-1 else None
                matches.append((ident, row["quantity"], price))
        if len(matches) != 1:
            raise ValueError("Exact receipt missing or ambiguous")
        ident, quantity, price = matches[0]
        source = db.execute("SELECT screenshot FROM observations WHERE id=?", (ident,)).fetchone()
        if not source or not validate_image(source[0]):
            raise ValueError("Receipt screenshot invalid")
        image = source[0]
    return (wid, received, item, quantity, price,
            hashlib.sha256(image).hexdigest(), image)


def archive_path(root, received, item, *, create=False):
    root = Path(root)
    if not root.is_absolute() or not root.is_dir() or root.is_symlink():
        raise ValueError("Existing persistent pilot volume required")
    folder = root / "dink-retained-proof"
    if create:
        folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        raise ValueError("Unsafe archive directory")
    return folder / f"receipt-{received}-{item}.sqlite3"


def read_archive(path):
    if not path.is_file() or path.is_symlink():
        raise ValueError("Retained receipt missing")
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=3)) as db:
        db.execute("PRAGMA query_only=ON")
        rows = db.execute("""SELECT wom_id,received,item_id,quantity,reported_unit_gp,sha256,screenshot
            FROM retained_receipt""").fetchall()
    if len(rows) != 1:
        raise ValueError("Invalid retained receipt cardinality")
    row = rows[0]
    if (type(row[0]) is not int or row[0] <= 0 or type(row[1]) is not int or row[1] <= 0
            or not valid_positive(row[2]) or not valid_positive(row[3])
            or (row[4] is not None and (type(row[4]) is not int or not 0 <= row[4] <= 2**31-1))
            or not validate_image(row[6]) or hashlib.sha256(row[6]).hexdigest() != row[5]):
        raise ValueError("Retained receipt integrity failure")
    return row


def store_archive(path, receipt):
    """Commit immutable proof and metadata, compare exact bytes after readback."""
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Unsafe retained receipt destination")
    # A restart after a successful commit cannot overwrite its contents.
    created = False
    if not path.exists():
        if sum(1 for p in path.parent.glob("receipt-*.sqlite3") if p.is_file()) >= MAX_ARCHIVES:
            raise ValueError("Proof archive cap reached")
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        created = True
    with closing(sqlite3.connect(path, timeout=3)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS retained_receipt (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), wom_id INTEGER NOT NULL,
            received INTEGER NOT NULL, item_id INTEGER NOT NULL, quantity INTEGER NOT NULL,
            reported_unit_gp INTEGER, sha256 TEXT NOT NULL, screenshot BLOB NOT NULL)""")
        current = db.execute("""SELECT wom_id,received,item_id,quantity,reported_unit_gp,sha256,screenshot
            FROM retained_receipt""").fetchall()
        if not current:
            db.execute("INSERT INTO retained_receipt VALUES(1,?,?,?,?,?,?,?)",receipt)
            created = True
        elif current != [receipt]:
            raise ValueError("Conflicting retained receipt; no overwrite")
    if read_archive(path) != receipt:
        raise ValueError("Retained receipt readback mismatch")
    return created


def preserve_receipt(root, registry, received, item, *, now=None):
    now = int(time.time()) if now is None else now
    if (type(received) is not int or not 0 < received <= now+30 or not valid_positive(item)):
        raise ValueError("Invalid receipt hold scope")
    wid = authorized_scope(root, registry, now)
    path = archive_path(root, received, item)
    # Once retained, proof survives deletion of the original seven-day queue
    # receipt. If still available, compare the live source before accepting.
    if path.is_file() and not path.is_symlink() and path.stat().st_size:
        retained = read_archive(path)
        if retained[:3] != (wid, received, item):
            raise ValueError("Retained receipt scope mismatch")
        with closing(read_only(root, "dink_feed_observations.sqlite3")) as db:
            source_present = db.execute("SELECT 1 FROM observations WHERE received=? LIMIT 1",(received,)).fetchone() is not None
        if source_present and retained != find_receipt(root, wid, received, item):
            raise ValueError("Retained receipt conflicts with original")
        created = False
    else:
        receipt = find_receipt(root, wid, received, item)
        path = archive_path(root, received, item, create=True)
        created = store_archive(path, receipt)
        retained = read_archive(path)
    # Local backup is verified independently, not an off-volume or Discord backup.
    # Use a fresh date only once per UTC day; a receipt has its own file.
    day = time.strftime("%Y-%m-%d",time.gmtime())
    backup_snapshot(path,day=day)
    copy = path.parent / "novus-db-backups" / (path.name+"."+day+".snapshot")
    if read_archive(copy) != retained:
        raise ValueError("Retained receipt backup mismatch")
    return {"receipt_at":received, "item_id":item, "quantity":retained[3],
            "screenshot_bytes":len(retained[6]), "sha256":retained[5],
            "archive_verified":True, "local_backup_verified":True, "created":created,
            "cp_writes":0, "public_posts":0}


async def run_receipt_hold(root, loader, env):
    try:
        config = hold_config(env)
    except ValueError:
        log.warning("Dink private receipt hold withheld invalid configuration")
        return
    if config is None:
        return
    for attempt in range(3):
        try:
            registry = await asyncio.to_thread(loader)
            result = await asyncio.to_thread(preserve_receipt, root, registry, *config)
            log.info("Dink private receipt hold verified summary=%s",json.dumps(result,sort_keys=True,separators=(",",":")))
            return
        except Exception as exc:
            log.warning("Dink private receipt hold withheld attempt=%d reason=%s",attempt+1,type(exc).__name__)
            if attempt<2:
                await asyncio.sleep(15)
