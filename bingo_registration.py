"""Private, read-only Bingo sign-up ingestion. No Discord messages or role changes."""
import asyncio
import hashlib
import json
import logging
import os
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import quote

import aiohttp

log = logging.getLogger(__name__)
SHEET_ID = "153W7GpPL2LHjFRtgNqrmSgK61ojbAug5kT3FVMYyqoU"
SHEET_RANGE = "'Form Responses 1'!A:I"
SCOPES = ["https://www.googleapis.com/auth/spreadsheets.readonly"]
FIELDS = ("timestamp", "rsn", "account_type", "weekly_hours", "timezone",
          "pvm_rating", "gear", "preferred_content", "avoided_content")
HEADER_PREFIXES = ("timestamp", "what's your rsn", "what is your account type",
                   "how many hours a week", "what time zone", "rank yourself",
                   "what does your gear", "what content would you like",
                   "what content would you not like")


def normalize_rsn(value):
    return " ".join(str(value).replace("_", " ").replace("\u00a0", " ").split()).casefold()


def parse_rows(values):
    if not values or len(values[0]) != len(FIELDS):
        raise ValueError("unexpected sheet width")
    if not all(str(v).strip().casefold().startswith(p) for v, p in zip(values[0], HEADER_PREFIXES)):
        raise ValueError("unexpected sheet headers")
    occurrences = Counter()
    records = []
    for row in values[1:]:
        if not any(str(v).strip() for v in row):
            continue
        if len(row) > len(FIELDS):
            raise ValueError("unexpected response width")
        padded = [str(v) for v in row] + [""] * (len(FIELDS) - len(row))
        entry = dict(zip(FIELDS, padded))
        rsn = normalize_rsn(entry["rsn"])
        if not entry["timestamp"].strip() or not rsn:
            raise ValueError("incomplete registration")
        payload = json.dumps(entry, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        fingerprint = hashlib.sha256(payload.encode()).hexdigest()
        occurrences[fingerprint] += 1
        key = f"{fingerprint}:{occurrences[fingerprint]}"
        records.append((key, rsn, entry["timestamp"], payload))
    return records


def read_credentials():
    from google.oauth2 import service_account
    raw = os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"]
    info = json.loads(raw)
    if info.get("type") != "service_account":
        raise ValueError("unexpected credential type")
    if info.get("token_uri") != "https://oauth2.googleapis.com/token":
        raise ValueError("unexpected token endpoint")
    return service_account.Credentials.from_service_account_info(info, scopes=SCOPES)


async def get_rows(credentials, session):
    if not credentials.valid:
        from google.auth.transport.requests import Request
        await asyncio.to_thread(credentials.refresh, Request())
    url = "https://sheets.googleapis.com/v4/spreadsheets/" + SHEET_ID + "/values/" + quote(SHEET_RANGE, safe="")
    async with session.get(url, headers={"Authorization": "Bearer " + credentials.token},
                           params={"majorDimension": "ROWS", "valueRenderOption": "FORMATTED_VALUE"},
                           allow_redirects=False) as response:
        if response.status != 200:
            raise RuntimeError("Sheets API HTTP " + str(response.status))
        payload = await response.json()
    return parse_rows(payload.get("values", []))


async def store_snapshot(store, records):
    """Count every current sheet response; deduplicate by normalized submitted RSN."""
    now = datetime.now(timezone.utc).isoformat()
    async with store.lock:
        try:
            await store.conn.execute("""CREATE TABLE IF NOT EXISTS bingo_registrations (
                response_key TEXT PRIMARY KEY, normalized_rsn TEXT NOT NULL,
                submitted_at TEXT NOT NULL, response_json TEXT NOT NULL,
                first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, active INTEGER NOT NULL)""")
            await store.conn.execute("""CREATE TABLE IF NOT EXISTS bingo_registration_sync (
                id INTEGER PRIMARY KEY CHECK(id=1), last_success TEXT NOT NULL,
                response_count INTEGER NOT NULL, unique_count INTEGER NOT NULL,
                duplicate_count INTEGER NOT NULL)""")
            # Historical membership classifications are retained but no longer consulted.
            unique = len({r[1] for r in records})
            previous = await store.one("SELECT response_count FROM bingo_registration_sync WHERE id=1")
            old_keys = {row["response_key"] for row in await store.all(
                "SELECT response_key FROM bingo_registrations WHERE active=1")}
            new_keys = {r[0] for r in records}
            # A suddenly empty sheet is suspicious; preserve the last good snapshot.
            if not records and (previous and previous["response_count"] or await store.one("SELECT response_key FROM bingo_registrations LIMIT 1")):
                raise ValueError("unexpected empty response sheet")
            await store.conn.execute("UPDATE bingo_registrations SET active=0 WHERE active=1")
            await store.conn.executemany("""INSERT INTO bingo_registrations
                (response_key,normalized_rsn,submitted_at,response_json,first_seen,last_seen,active)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(response_key) DO UPDATE SET
                normalized_rsn=excluded.normalized_rsn,last_seen=excluded.last_seen,active=excluded.active""",
                [(key, rsn, ts, payload, now, now, 1)
                 for key, rsn, ts, payload in records])
            await store.conn.execute("""INSERT INTO bingo_registration_sync VALUES(1,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET last_success=excluded.last_success,
                response_count=excluded.response_count,unique_count=excluded.unique_count,
                duplicate_count=excluded.duplicate_count""",
                (now,len(records),unique,len(records)-unique))
            await store.conn.commit()
        except BaseException:
            await store.conn.rollback()
            raise
    log.info("Bingo sheet-only registration sync verified raw=%d unique=%d duplicates=%d added=%d removed=%d",
             len(records), unique, len(records)-unique,
             len(new_keys-old_keys), len(old_keys-new_keys))


async def run(bot, store):
    if not os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON"):
        log.info("Bingo private registration sync disabled: credential variable absent")
        return
    log.info("Bingo registration counting: sheet only; no WOM membership exclusions")
    credentials = None
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
        while not bot.is_closed():
            try:
                if credentials is None:
                    credentials = read_credentials()
                records = await get_rows(credentials, session)
                await store_snapshot(store, records)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # Never log credentials, response bodies, registration details or raw exceptions.
                log.warning("Bingo private registration sync failed (%s)", type(exc).__name__)
                credentials = None
            await asyncio.sleep(900)


async def planning_destination(bot):
    import discord
    from novus_config import GUILD_ID, STAFF_IDS
    guild=bot.get_guild(GUILD_ID)
    if not guild:raise RuntimeError("Guild unavailable")
    ch=await bot.fetch_channel(1567971718260326621)
    if not isinstance(ch,discord.TextChannel) or ch.guild.id!=GUILD_ID or ch.id!=1567971718260326621:raise RuntimeError("Planning channel identity changed")
    if ch.permissions_for(guild.default_role).view_channel:raise RuntimeError("Public channel")
    # Event Coordinator is explicitly authorized for this private planning channel only.
    planning_staff_ids = STAFF_IDS | {1555579727031435436}
    if any(ch.permissions_for(r).view_channel for r in guild.roles if r.id not in planning_staff_ids and not r.is_bot_managed() and not r.permissions.administrator):raise RuntimeError("Nonstaff role access")
    for target,ow in ch.overwrites.items():
        if ow.view_channel is True and not isinstance(target,discord.Role):
            if not isinstance(target,discord.Member) or (not target.bot and target.id!=guild.owner_id and not any(r.id in planning_staff_ids for r in target.roles)):
                raise RuntimeError("Nonstaff member access")
    if not guild.me or not all(getattr(ch.permissions_for(guild.me),p) for p in ("view_channel","send_messages","attach_files","read_message_history")):raise RuntimeError("Missing channel permissions")
    return ch
