"""One-shot, private diagnostic for the authorized Vecs pilot.

Only the existing, signed membership registry and enrolled account establish
scope. No network endpoint, proof export, database mutation or CP integration.
Persisted client-reported values are diagnostic, never independent valuation.
"""
import asyncio
import io
import json
import logging
import sqlite3
import time
from collections import Counter, deque
from contextlib import closing
from pathlib import Path

from PIL import Image
from dink_feed_gate import ALLOWED_TYPES, decode_notification, membership_index, rsn
from dink_feed_ingress import MAX_IMAGE, MAX_QUEUE_ROWS

log = logging.getLogger("novus.dink.pilot")
MAX_DETAIL = 10
MAX_ITEMS = 20


def read_only(root, name):
    path = Path(root) / name
    if not path.is_file() or path.is_symlink():
        raise ValueError("Existing persistent pilot database required")
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
    except BaseException:
        db.close()
        raise
    return db


def valid_positive(value):
    return type(value) is int and 0 < value <= 2**31 - 1


def validate_image(data):
    if type(data) is not bytes or not 0 < len(data) <= MAX_IMAGE:
        return False
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format != "PNG" or image.width * image.height > 16_000_000:
                return False
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            image.load()
        return True
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        return False


def loot_detail(extra):
    if not isinstance(extra, dict):
        return None
    items = extra.get("items")
    if (extra.get("loot_evidence_invalid") is True or not isinstance(items, list)
            or not 1 <= len(items) <= 100):
        return None
    clean, ids = [], set()
    for row in items:
        if not isinstance(row, dict):
            return None
        ident, quantity = row.get("id"), row.get("quantity")
        if not valid_positive(ident) or not valid_positive(quantity) or ident in ids:
            return None
        ids.add(ident)
        price = row.get("reported_price")
        price = price if type(price) is int and 0 <= price <= 2**31 - 1 else None
        clean.append({"item_id": ident, "quantity": quantity, "reported_unit_gp": price})
    # Keep diagnostic output bounded; an individual reported value is not a
    # trusted Wiki quote, an eligible acquisition, or a verified party.
    candidates = [r for r in clean if r["reported_unit_gp"] is not None
                  and r["reported_unit_gp"] * r["quantity"] >= 1_000_000]
    return {"item_count": len(clean), "reported_ge_1m_count": len(candidates),
            "items": (candidates + [r for r in clean if r not in candidates])[:MAX_ITEMS],
            "items_truncated": len(clean) > MAX_ITEMS}


def party_diagnostic(extra):
    # No names, raw source text, account IDs or proof bytes leave this audit.
    if not isinstance(extra,dict):
        return "invalid"
    if extra.get("loot_evidence_invalid") is True:
        return "invalid"
    rows=extra.get("reported_party")
    size=extra.get("reported_team_size")
    if rows is None:
        return "missing"
    try:
        if (not isinstance(rows,list) or not 1<=len(rows)<=100
                or len({rsn(v) for v in rows})!=len(rows) or "vecs" not in {rsn(v) for v in rows}
                or (size is not None and (type(size) is not int or size!=len(rows)))):
            return "conflicting"
    except (TypeError,ValueError):
        return "conflicting"
    return "reported_unverified"

def inspect_receipts(root, snapshot, *, now=None):
    now = int(time.time()) if now is None else now
    scope = membership_index(snapshot, now=now).get("vecs")
    if scope is None:
        raise ValueError("Authorized pilot account unavailable")
    # The enrollment endpoint is restricted to the configured pilot user.
    # Query only the stable WOM identity, never fetch a token/digest.
    with closing(read_only(root, "dink_feed_tokens.sqlite3")) as db:
        if db.execute("SELECT wom_id FROM tokens WHERE wom_id=?", (scope,)).fetchone() != (scope,):
            raise ValueError("Authorized pilot enrollment unavailable")
    counts, screenshots = Counter(), Counter()
    parties, capture_versions=Counter(),Counter()
    total = foreign = held = 0
    recent = deque(maxlen=MAX_DETAIL)
    with closing(read_only(root, "dink_feed_observations.sqlite3")) as db:
        rows = db.execute("""SELECT id,received,metadata,status,LENGTH(screenshot)
            FROM observations ORDER BY id LIMIT ?""", (MAX_QUEUE_ROWS + 1,))
        for row_id, received, raw, status, size in rows:
            total += 1
            if total > MAX_QUEUE_ROWS:
                raise ValueError("Observation queue exceeds diagnostic bound")
            try:
                if not isinstance(raw, str) or len(raw) > 256 * 1024:
                    raise ValueError("Invalid metadata")
                data = decode_notification(raw.encode("utf-8"))
                if type(data.get("wom_id")) is not int:
                    raise ValueError("Invalid observation identity")
                if data["wom_id"] != scope:
                    foreign += 1
                    continue
                kind = data.get("type")
                if (status != "observation_only" or kind not in ALLOWED_TYPES
                        or data.get("status") != "membership_matched_unverified_origin"
                        or type(received) is not int or not 0 < received <= now + 30):
                    raise ValueError("Invalid scoped observation")
            except (ValueError, TypeError, UnicodeError, RecursionError):
                held += 1
                continue
            counts[kind] += 1
            if type(size) is int and 0 < size <= MAX_IMAGE:
                screenshots[kind] += 1
            if kind != "LOOT":
                continue
            extra=data.get("extra")
            detail = loot_detail(extra)
            party=party_diagnostic(extra)
            provenance="strict_v2" if isinstance(extra,dict) and type(extra.get("loot_capture_version")) is int and extra["loot_capture_version"]==2 else "legacy_unverified"
            parties[party]+=1
            capture_versions[provenance]+=1
            recent.append((row_id, received, size, detail,party,provenance))
        output = []
        for row_id, received, size, detail,party,provenance in recent:
            image_ok = False
            if type(size) is int and 0 < size <= MAX_IMAGE:
                row = db.execute("SELECT screenshot FROM observations WHERE id=?", (row_id,)).fetchone()
                image_ok = bool(row and validate_image(row[0]))
            output.append({"received_at": received, "screenshot_verified": image_ok,
                           "loot_fields_valid": detail is not None, "reported": detail,
                           "party_metadata":party,"capture_provenance":provenance,
                           "independent_party_verified":False,"game_event_verified":False})
    return {"scoped_observations": sum(counts.values()), "type_counts": dict(sorted(counts.items())),
            "foreign_observations_omitted": foreign, "unclassified_records": held,
            "screenshots_present_by_type": dict(sorted(screenshots.items())),
            "loot_receipts": counts["LOOT"], "recent_loot": output,
            "party_metadata_counts":dict(sorted(parties.items())),
            "capture_provenance_counts":dict(sorted(capture_versions.items())),
            "details_truncated": counts["LOOT"] > len(output),
            "scope": "authorized_vecs_pilot", "diagnostic_only": True,
            "cp_writes": 0, "proof_exported": False}


async def run_readback(root, loader):
    # Isolate connectivity failures from the healthy ingress and back up tasks.
    for attempt in range(3):
        try:
            snapshot = await asyncio.to_thread(loader)
            result = await asyncio.to_thread(inspect_receipts, root, snapshot)
            log.info("Dink Vecs read-only receipt audit summary=%s",
                     json.dumps(result, sort_keys=True, separators=(",", ":")))
            return
        except Exception as exc:
            log.warning("Dink Vecs read-only receipt audit withheld attempt=%d reason=%s",
                        attempt + 1, type(exc).__name__)
            if attempt < 2:
                await asyncio.sleep(15)
