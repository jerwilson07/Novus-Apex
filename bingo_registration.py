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
WOM_GROUP_ID = 25802
WOM_GROUP_URL = f"https://api.wiseoldman.net/v2/groups/{WOM_GROUP_ID}"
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


async def get_membership_roster(session):
    headers = {"User-Agent": "NovusApex/1.0 (Bingo membership verification)"}
    if os.environ.get("WOM_API_KEY"):
        headers["x-api-key"] = os.environ["WOM_API_KEY"]
    async with session.get(WOM_GROUP_URL, headers=headers, allow_redirects=False) as response:
        if response.status != 200:
            raise RuntimeError("WOM group roster HTTP " + str(response.status))
        group = await response.json()
    return parse_membership_roster(group)


def parse_membership_roster(group):
    if not isinstance(group, dict) or group.get("id") != WOM_GROUP_ID:
        raise ValueError("wrong WOM group")
    members = group.get("memberships")
    count = group.get("memberCount")
    if not isinstance(members, list) or not members or type(count) is not int or len(members) != count:
        raise ValueError("incomplete WOM membership roster")
    roster = {}
    for membership in members:
        player = membership.get("player") or {}
        player_id = player.get("id")
        rsn = normalize_rsn(player.get("username") or "")
        if type(player_id) is not int or player_id <= 0 or not rsn or membership.get("playerId") != player_id:
            raise ValueError("invalid WOM membership identity")
        if player_id in roster or rsn in roster.values():
            raise ValueError("duplicate WOM membership identity")
        roster[player_id] = rsn
    return roster


def classify_records(records, roster, known):
    """Only current clan members count. Preserve stable IDs across RSN changes."""
    by_name = {rsn: player_id for player_id, rsn in roster.items()}
    result = []
    for key, rsn, ts, payload in records:
        player_id = known.get(key)
        if player_id is None:
            player_id = by_name.get(rsn)
        current = roster.get(player_id)
        status = "eligible" if current is not None else ("not_current_member" if player_id is not None else "unverified_rsn")
        result.append((key, current or rsn, ts, payload, player_id, status))
    return result


def self_test():
    roster = parse_membership_roster({"id": WOM_GROUP_ID, "memberCount": 2, "memberships": [
        {"playerId": 1, "player": {"id": 1, "username": "Current"}},
        {"playerId": 2, "player": {"id": 2, "username": "Renamed"}}]})
    rows = [("a", "current", "t", "{}"), ("b", "old name", "t", "{}"),
            ("c", "departed", "t", "{}"), ("d", "unknown", "t", "{}"),
            ("e", "current", "t", "{}")]
    result = classify_records(rows, roster, {"b": 2, "c": 3})
    assert [r[-1] for r in result] == ["eligible", "eligible", "not_current_member", "unverified_rsn", "eligible"]
    assert result[1][1] == "renamed"
    assert len({r[1] for r in result if r[-1] == "eligible"}) == 2
    assert classify_records([rows[2]], {3: "returned"}, {"c": 3})[0][-1] == "eligible"
    try:
        parse_membership_roster({"id": WOM_GROUP_ID, "memberCount": 3, "memberships": []})
    except ValueError:
        pass
    else:
        raise AssertionError("incomplete roster accepted")


async def store_snapshot(store, records, roster):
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
            await store.conn.execute("""CREATE TABLE IF NOT EXISTS bingo_registration_membership (
                response_key TEXT PRIMARY KEY, wom_player_id INTEGER,
                status TEXT NOT NULL, checked_at TEXT NOT NULL)""")
            known = {r["response_key"]: r["wom_player_id"] for r in await store.all(
                "SELECT response_key,wom_player_id FROM bingo_registration_membership WHERE wom_player_id IS NOT NULL")}
            classified = classify_records(records, roster, known)
            eligible = [r for r in classified if r[-1] == "eligible"]
            unique = len({r[1] for r in eligible})
            previous = await store.one("SELECT response_count FROM bingo_registration_sync WHERE id=1")
            old_keys = {row["response_key"] for row in await store.all(
                "SELECT response_key FROM bingo_registrations WHERE active=1")}
            new_keys = {r[0] for r in eligible}
            # A suddenly empty sheet is suspicious; preserve the last good snapshot.
            if not records and (previous and previous["response_count"] or await store.one("SELECT response_key FROM bingo_registrations LIMIT 1")):
                raise ValueError("unexpected empty response sheet")
            await store.conn.execute("UPDATE bingo_registrations SET active=0 WHERE active=1")
            await store.conn.executemany("""INSERT INTO bingo_registrations
                (response_key,normalized_rsn,submitted_at,response_json,first_seen,last_seen,active)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(response_key) DO UPDATE SET
                normalized_rsn=excluded.normalized_rsn,last_seen=excluded.last_seen,active=excluded.active""",
                [(key, rsn, ts, payload, now, now, int(status == "eligible"))
                 for key, rsn, ts, payload, player_id, status in classified])
            await store.conn.executemany("""INSERT INTO bingo_registration_membership VALUES(?,?,?,?)
                ON CONFLICT(response_key) DO UPDATE SET wom_player_id=excluded.wom_player_id,
                status=excluded.status,checked_at=excluded.checked_at""",
                [(key, player_id, status, now) for key, rsn, ts, payload, player_id, status in classified])
            await store.conn.execute("""INSERT INTO bingo_registration_sync VALUES(1,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET last_success=excluded.last_success,
                response_count=excluded.response_count,unique_count=excluded.unique_count,
                duplicate_count=excluded.duplicate_count""",
                (now,len(eligible),unique,len(eligible)-unique))
            await store.conn.commit()
        except BaseException:
            await store.conn.rollback()
            raise
    log.info("Bingo membership-filtered registration sync verified raw=%d eligible_responses=%d unique=%d duplicates=%d excluded_former=%d unverified=%d added=%d removed=%d",
             len(records), len(eligible), unique, len(eligible)-unique,
             sum(r[-1] == "not_current_member" for r in classified),
             sum(r[-1] == "unverified_rsn" for r in classified),
             len(new_keys-old_keys), len(old_keys-new_keys))


async def run(bot, store):
    if not os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON"):
        log.info("Bingo private registration sync disabled: credential variable absent")
        return
    self_test()
    log.info("Bingo membership eligibility self-tests passed")
    credentials = None
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
        while not bot.is_closed():
            try:
                if credentials is None:
                    credentials = read_credentials()
                records = await get_rows(credentials, session)
                roster = await get_membership_roster(session)
                await store_snapshot(store, records, roster)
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
