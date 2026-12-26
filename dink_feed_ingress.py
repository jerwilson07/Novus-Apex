"""Staged, observation-only Dink ingress. No Discord sends or points."""
import asyncio
import hashlib
import io
import json
import logging
import re
import sqlite3
import time
import uuid
from contextlib import closing
from collections import deque
from email import policy
from email.parser import BytesParser
from pathlib import Path

from aiohttp import web
from PIL import Image
from dink_feed_gate import admit, decode_notification

log = logging.getLogger("novus.dink.pilot")

MAX_IMAGE = 8 * 1024 * 1024
MAX_BODY = 9 * 1024 * 1024
MAX_QUEUE_BYTES = 128 * 1024 * 1024
MAX_QUEUE_ROWS = 2000
REPLAY_WINDOW = 600
RETENTION = 7 * 86400
MAX_IN_FLIGHT = 8
ACCOUNT_REQUESTS_PER_MINUTE = 30
MAX_LIMITER_ACCOUNTS = 500


class AccountRateLimit:
    """Bounded, process-local sliding window keyed by authenticated stable account."""
    def __init__(self, *, limit=ACCOUNT_REQUESTS_PER_MINUTE, max_accounts=MAX_LIMITER_ACCOUNTS):
        self.limit = limit
        self.max_accounts = max_accounts
        self.requests = {}

    def allow(self, account, *, now=None):
        now = time.monotonic() if now is None else now
        for key, stamps in list(self.requests.items()):
            while stamps and stamps[0] <= now - 60:
                stamps.popleft()
            if not stamps:
                del self.requests[key]
        if account not in self.requests:
            if len(self.requests) >= self.max_accounts:
                return False
            self.requests[account] = deque()
        stamps = self.requests[account]
        if len(stamps) >= self.limit:
            return False
        stamps.append(now)
        return True

def checked_image(raw):
    if not 0 < len(raw) <= MAX_IMAGE:
        raise ValueError("Invalid screenshot size")
    try:
        with Image.open(io.BytesIO(raw)) as image:
            fmt = image.format
            if fmt not in ("PNG", "JPEG") or image.width * image.height > 16_000_000:
                raise ValueError("Unsupported screenshot")
            image.verify()
        with Image.open(io.BytesIO(raw)) as image:
            image.load()
            # Re-encode to strip metadata and never retain arbitrary attachment data.
            out = io.BytesIO()
            image.convert("RGB").save(out, "PNG")
            result = out.getvalue()
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("Invalid screenshot") from exc
    if len(result) > MAX_IMAGE:
        raise ValueError("Normalized screenshot too large")
    return result

def unpack(content_type, body):
    if not isinstance(body, bytes) or not 0 < len(body) <= MAX_BODY:
        raise ValueError("Invalid request length")
    media = content_type.split(";", 1)[0].strip().lower()
    if media == "application/json":
        return decode_notification(body), None
    if media != "multipart/form-data" or "\r" in content_type or "\n" in content_type:
        raise ValueError("Unsupported media")
    message = BytesParser(policy=policy.default).parsebytes(
        ("Content-Type: " + content_type + "\r\nMIME-Version: 1.0\r\n\r\n").encode("ascii") + body)
    if not message.is_multipart() or message.defects:
        raise ValueError("Invalid multipart")
    parts = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if name not in ("payload_json", "file", "files[0]") or name in parts or part.is_multipart() or part.defects:
            raise ValueError("Unexpected multipart field")
        raw = part.get_payload(decode=True)
        if not isinstance(raw, bytes):
            raise ValueError("Invalid part")
        parts[name] = raw
    if "payload_json" not in parts or ("file" in parts and "files[0]" in parts):
        raise ValueError("Ambiguous notification")
    screenshot = parts.get("file", parts.get("files[0]"))
    return decode_notification(parts["payload_json"]), screenshot

def clean_text(value, limit=120):
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())
    # Never forward client-supplied mentions, arbitrary URLs, or markdown.
    value = re.sub(r"https?://\S+", "[link removed]", value, flags=re.I)
    return re.sub(r"[@<>\x00-\x1f]", "", value)[:limit]

def clean_extra(extra):
    result = {}
    for key in ("source", "category", "petName", "task", "tier", "justCompletedTier",
                "clueType", "itemName", "victimName", "milestone"):
        text = clean_text(extra.get(key))
        if text:
            result[key] = text
    for key in ("killCount", "totalPoints", "taskPoints", "numberCompleted", "completed", "total"):
        value = extra.get(key)
        if type(value) is int and 0 <= value <= 2**31-1:
            result[key] = value
    if type(extra.get("duplicate")) is bool:
        result["duplicate"] = extra["duplicate"]
    if isinstance(extra.get("items"), list):
        if not 1 <= len(extra["items"]) <= 100:
            result["loot_evidence_invalid"] = True
        items = []
        seen_ids = set()
        for item in extra["items"][:100]:
            if not isinstance(item, dict):
                result["loot_evidence_invalid"] = True
                continue
            ident, quantity = item.get("id"), item.get("quantity")
            if type(ident) is not int or type(quantity) is not int or not (0 < ident <= 2**31-1 and 0 < quantity <= 2**31-1):
                result["loot_evidence_invalid"] = True
                continue
            if ident in seen_ids:
                result["loot_evidence_invalid"] = True
            seen_ids.add(ident)
            row = {"id": ident, "quantity": quantity}
            name = clean_text(item.get("name"))
            if name:
                row["name"] = name
            price = item.get("priceEach")
            if type(price) is int and 0 <= price <= 2**31-1:
                row["reported_price"] = price
            items.append(row)
        result["items"] = sorted(items, key=lambda row: (row["id"], row["quantity"]))
    elif "items" in extra:
        result["loot_evidence_invalid"] = True
    # Preserve the client-reported raid roster only as unverified evidence.
    if isinstance(extra.get("party"), list) and 1 <= len(extra["party"]) <= 100:
        from dink_feed_gate import rsn
        try:
            names = sorted(rsn(name) for name in extra["party"])
            if len(names) == len(set(names)):
                result["reported_party"] = names
            else:
                result["loot_evidence_invalid"] = True
        except ValueError:
            result["loot_evidence_invalid"] = True
    elif extra.get("party") is not None:
        result["loot_evidence_invalid"] = True
    raid = extra.get("amascutMetadata")
    if raid is not None:
        if not isinstance(raid, dict):
            result["loot_evidence_invalid"] = True
        elif raid.get("teamSize") is not None:
            size = raid["teamSize"]
            if type(size) is int and 1 <= size <= 100:
                result["reported_team_size"] = size
                if "reported_party" in result and len(result["reported_party"]) != size:
                    result["loot_evidence_invalid"] = True
            else:
                result["loot_evidence_invalid"] = True
    return result

def log_loot_diagnostics(event, extra, result, *, private_values=()):
    """Bounded, allowlisted diagnostic fields for the private loot pilot.

    Prices and threshold flags are client-reported, not Wiki valuations or
    CP eligibility decisions. Never log credentials, account hashes, raw
    content, URLs, Discord user metadata, or screenshot bytes.
    """
    if event.get("type") != "LOOT":
        return
    items = clean_extra(extra).get("items", [])
    secrets = [value for value in private_values if isinstance(value, str) and value]
    for row in items:
        name = row.get("name") or ""
        if (not re.fullmatch(r"[A-Za-z0-9 .()'’+&/-]{1,80}", name)
                or any(value.casefold() in name.casefold() for value in secrets)):
            name = None
        price = row.get("reported_price")
        diagnostic = {"rsn": event["rsn"], "item_id": row["id"], "item": name,
                      "quantity": row["quantity"], "reported_unit_gp": price,
                      "reported_1m_threshold": None if price is None else price >= 1_000_000,
                      "outcome": result, "cp_status": "observation_only"}
        log.info("Dink loot diagnostic %s", json.dumps(diagnostic, ensure_ascii=True, separators=(",", ":")))


class ObservationQueue:
    def __init__(self, path):
        self.path = Path(path)
        if self.path.name != "dink_feed_observations.sqlite3":
            raise ValueError("Dedicated observation database required")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS observations (
                id INTEGER PRIMARY KEY, fingerprint TEXT NOT NULL, received INTEGER NOT NULL,
                metadata TEXT NOT NULL, screenshot BLOB, status TEXT NOT NULL
                CHECK(status='observation_only'))""")
            db.execute("CREATE INDEX IF NOT EXISTS observations_replay ON observations(fingerprint,received)")
            # SQLite INTEGER PRIMARY KEY may reuse a deleted highest value.
            # Persist a stream identity and monotonic high-water mark before
            # enabling any cross-volume cursor. Existing observations remain.
            db.execute("""CREATE TABLE IF NOT EXISTS observation_stream (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), stream_id TEXT NOT NULL,
                last_id INTEGER NOT NULL CHECK(last_id>=0))""")
            db.execute("""INSERT OR IGNORE INTO observation_stream(singleton,stream_id,last_id)
                SELECT 1,?,COALESCE(MAX(id),0) FROM observations""",(uuid.uuid4().hex,))
            db.execute("""UPDATE observation_stream SET last_id=MAX(last_id,
                (SELECT COALESCE(MAX(id),0) FROM observations)) WHERE singleton=1""")

    def record(self, event, extra, screenshot, *, now=None):
        now = int(time.time()) if now is None else now
        metadata = dict(event, extra=clean_extra(extra))
        if event.get("type")=="LOOT":
            metadata["extra"]["loot_capture_version"]=2
            if not metadata["extra"].get("items"):
                metadata["extra"]["loot_evidence_invalid"]=True
        if event.get("type")=="CHAT":
            from dink_feed_gate import radiant_chat
            if not radiant_chat(extra):
                raise ValueError("Unsupported chat evidence")
            # Never persist arbitrary chat text, sender names or clan chat.
            metadata["extra"]={"achievement":"radiant oathplate","evidence":"creation_game_message"}
        identity = json.dumps(metadata, sort_keys=True, separators=(",", ":"))
        # A bounded retry correlation, not a unique in-game event identifier.
        # Include screenshot digest so distinct same-item drops are less likely to collapse.
        fingerprint = hashlib.sha256(identity.encode() + b"\0" +
            (hashlib.sha256(screenshot).digest() if screenshot else b"")).hexdigest()
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM observations WHERE received < ?", (now-RETENTION,))
            if db.execute("SELECT 1 FROM observations WHERE fingerprint=? AND received>=? LIMIT 1",
                          (fingerprint, now-REPLAY_WINDOW)).fetchone():
                return "duplicate"
            count, size = db.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(metadata)+COALESCE(LENGTH(screenshot),0)),0) FROM observations").fetchone()
            if count >= MAX_QUEUE_ROWS or size+len(identity.encode())+len(screenshot or b"") > MAX_QUEUE_BYTES:
                raise OverflowError("Observation queue full")
            last_id=db.execute("SELECT last_id FROM observation_stream WHERE singleton=1").fetchone()[0]
            if type(last_id) is not int or not 0<=last_id<2**63-1:
                raise OverflowError("Observation sequence unavailable")
            next_id=last_id+1
            db.execute("INSERT INTO observations(id,fingerprint,received,metadata,screenshot,status) VALUES (?,?,?,?,?,'observation_only')",
                       (next_id,fingerprint, now, identity, screenshot))
            db.execute("UPDATE observation_stream SET last_id=? WHERE singleton=1",(next_id,))
            return "observed"

def make_app(*, token_resolver, hash_key, snapshot_loader, queue):
    if not callable(token_resolver):
        raise ValueError("Revocable account token resolver required")
    if not isinstance(hash_key, bytes) or len(hash_key)<32:
        raise ValueError("Private correlation key required")
    app = web.Application(client_max_size=MAX_BODY)
    account_limit = AccountRateLimit()
    slots = asyncio.Semaphore(MAX_IN_FLIGHT)

    async def receive(request):
        if slots.locked():
            return web.Response(status=503, headers={"Retry-After": "5"})
        async with slots:
            return await process(request)

    async def process(request):
        credentials = request.query.getall("token", [])
        if len(credentials) != 1:
            return web.Response(status=404)
        token = credentials[0]
        if not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", token):
            return web.Response(status=404)
        try:
            bound_wom_id = await asyncio.to_thread(token_resolver, token)
        except Exception:
            return web.Response(status=503)
        if type(bound_wom_id) is not int or bound_wom_id <= 0:
            return web.Response(status=404)
        if request.content_length is None or not 0 < request.content_length <= MAX_BODY:
            return web.Response(status=413)
        if not account_limit.allow(bound_wom_id):
            return web.Response(status=503, headers={"Retry-After": "60"})
        try:
            payload, screenshot = await asyncio.to_thread(unpack, request.headers.get("Content-Type",""), await request.read())
        except (ValueError, TypeError, UnicodeError, RecursionError):
            log.info("Dink pilot rejected reason=invalid_notification")
            return web.Response(status=400)
        try:
            snapshot = await asyncio.to_thread(snapshot_loader)
        except Exception:
            # Never admit on missing registry evidence. Dink can retry 503.
            log.info("Dink pilot deferred reason=membership_registry_unavailable")
            return web.Response(status=503)
        try:
            from dink_feed_gate import membership_index
            membership_index(snapshot)
        except (ValueError, TypeError, KeyError):
            return web.Response(status=503)
        try:
            event = admit(payload, snapshot, hash_key=hash_key)
            if event is None:
                log.info("Dink pilot ignored reason=unsupported_or_ineligible")
                return web.Response(status=204)
            if event["wom_id"] != bound_wom_id:
                log.info("Dink pilot ignored reason=account_mismatch")
                return web.Response(status=204)
            image = await asyncio.to_thread(checked_image, screenshot) if screenshot is not None else None
            result = await asyncio.to_thread(queue.record, event, payload["extra"], image)
            if result == "observed":
                log.info("Dink pilot observation stored screenshot=%s", image is not None)
                log_loot_diagnostics(event, payload["extra"], result,
                                     private_values=(token, payload.get("dinkAccountHash")))
            elif result == "duplicate":
                log.info("Dink pilot duplicate suppressed")
            return web.Response(status=204)
        except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
            log.info("Dink pilot rejected reason=invalid_evidence")
            return web.Response(status=400)
        except (sqlite3.Error, OverflowError):
            log.info("Dink pilot deferred reason=observation_storage_unavailable")
            return web.Response(status=503)

    app.router.add_post("/dink", receive)
    # No production startup, delivery, or external status endpoint.
    return app
