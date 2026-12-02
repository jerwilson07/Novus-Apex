"""Opt-in private GitHub issue command queue. No HTTP listener or shell access."""
import asyncio
import json
import logging
import os
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import aiohttp
import discord

from bingo_registration import get_rows, read_credentials
from novus_config import GUILD_ID, STAFF_IDS

log = logging.getLogger(__name__)
API = "https://api.github.com"
ACTIONS = {
    "novus-admin: apex.health": "health",
    "novus-admin: bingo.snapshot.preview": "preview",
    "novus-admin: bingo.snapshot.publish": "publish",
}
FILENAME = "novus_bingo_planning_snapshot.png"


def utcnow():
    return datetime.now(timezone.utc)


def parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def authorized(issue, owner_id, activated):
    """Accept only new, open, empty-body issues from the configured GitHub user."""
    try:
        return (
            issue.get("state") == "open"
            and "pull_request" not in issue
            and issue.get("user", {}).get("id") == owner_id
            and issue.get("title") in ACTIONS
            and not (issue.get("body") or "").strip()
            and parse_time(issue["created_at"]) > activated
            and isinstance(issue.get("id"), int)
            and isinstance(issue.get("number"), int)
            and issue["number"] > 0
        )
    except (TypeError, ValueError, KeyError, AttributeError):
        return False


def latest_entries(records):
    latest = {}
    for key, rsn, submitted, payload in records:
        order = (datetime.strptime(submitted, "%m/%d/%Y %H:%M:%S"), key)
        if rsn not in latest or order > latest[rsn][0]:
            latest[rsn] = (order, json.loads(payload))
    return [item[1] for item in latest.values()]


async def request(session, method, path, **kwargs):
    async with session.request(method, API + path, allow_redirects=False, **kwargs) as r:
        if r.status not in (200, 201):
            raise RuntimeError("GitHub HTTP " + str(r.status))
        return await r.json()


async def private_repo(session, base, expected_id=None):
    data = await request(session, "GET", base)
    if data.get("private") is not True or data.get("visibility") != "private":
        raise RuntimeError("Command repository must be private")
    if data.get("has_issues") is not True:
        raise RuntimeError("Issues must be enabled")
    if not isinstance(data.get("id"), int):
        raise RuntimeError("Missing repository identity")
    if expected_id is not None and data["id"] != expected_id:
        raise RuntimeError("Repository identity changed")
    return data["id"]


async def planning_channel(bot, channel_id):
    channel = await bot.fetch_channel(channel_id)
    guild = getattr(channel, "guild", None)
    if not isinstance(channel, discord.TextChannel) or not guild or guild.id != GUILD_ID:
        raise RuntimeError("Invalid planning channel")
    if channel.permissions_for(guild.default_role).view_channel:
        raise RuntimeError("Planning channel is public")
    if any(r.id not in STAFF_IDS and not r.is_bot_managed()
           and channel.permissions_for(r).view_channel for r in guild.roles):
        raise RuntimeError("Nonstaff role can view planning channel")
    for target, overwrite in channel.overwrites.items():
        if overwrite.view_channel is True and not isinstance(target, discord.Role):
            if not isinstance(target, discord.Member) or (
                not target.bot and target.id != guild.owner_id
                and not any(r.id in STAFF_IDS for r in target.roles)
            ):
                raise RuntimeError("Unexpected member access")
    if not guild.me:
        raise RuntimeError("Bot membership unavailable")
    p = channel.permissions_for(guild.me)
    if not (p.view_channel and p.send_messages and p.attach_files and p.read_message_history):
        raise RuntimeError("Missing planning channel permissions")
    return channel


async def initialize(store, repo_id):
    async with store.lock:
        await store.conn.execute("""CREATE TABLE IF NOT EXISTS novus_admin_activation (
            repo_id INTEGER PRIMARY KEY, activated TEXT NOT NULL)""")
        await store.conn.execute("""CREATE TABLE IF NOT EXISTS novus_admin_requests (
            issue_id INTEGER PRIMARY KEY, state TEXT NOT NULL, result TEXT,
            notified INTEGER NOT NULL DEFAULT 0)""")
        await store.conn.execute("""CREATE TABLE IF NOT EXISTS novus_admin_reports (
            channel_id INTEGER PRIMARY KEY, message_id INTEGER NOT NULL)""")
        await store.conn.execute("INSERT OR IGNORE INTO novus_admin_activation VALUES (?,?)",
                                 (repo_id, utcnow().isoformat()))
        # A previous process may have sent a message before it stopped.
        # Never repeat an interrupted operation automatically.
        await store.conn.execute("""UPDATE novus_admin_requests
            SET state='uncertain', result='Interrupted. Check Discord before issuing a new request.'
            WHERE state='running'""")
        await store.conn.commit()
        row = await store.one("SELECT activated FROM novus_admin_activation WHERE repo_id=?", (repo_id,))
        return parse_time(row["activated"])


async def perform(bot, store, render, action, channel_id):
    if not bot.is_ready():
        raise RuntimeError("Bot is not ready")
    if action == "health":
        async with store.lock:
            meta = await store.one("SELECT name FROM sqlite_master WHERE type='table' AND name='bingo_registration_sync'")
            sync = await store.one("SELECT last_success,response_count,unique_count FROM bingo_registration_sync WHERE id=1") if meta else None
        if not sync:
            return "Apex online. No completed registration sync yet."
        return ("Apex online. Registration sync: " + str(sync["last_success"])
                + "; responses: " + str(sync["response_count"])
                + "; unique: " + str(sync["unique_count"]) + ".")
    if action not in ("preview", "publish"):
        raise RuntimeError("Unknown action")
    if action == "publish":
        await planning_channel(bot, channel_id)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as sheets:
        records = await get_rows(read_credentials(), sheets)
    if not records:
        raise RuntimeError("Registration sheet is empty")
    entries = latest_entries(records)
    summary = f"{len(records)} responses; {len(entries)} unique; {len(records)-len(entries)} duplicates."
    if action == "preview":
        return "Fresh sheet verified. " + summary + " No Discord post made."
    stamp = utcnow().astimezone(ZoneInfo("America/New_York")).strftime("%b %d • %I:%M %p ET")
    image = await asyncio.to_thread(render, entries, len(records), stamp)
    channel = await planning_channel(bot, channel_id)
    async with store.lock:
        saved = await store.one("SELECT message_id FROM novus_admin_reports WHERE channel_id=?", (channel_id,))
    message = None
    if saved:
        try:
            message = await channel.fetch_message(saved["message_id"])
        except discord.NotFound:
            pass
        if message is not None and (
            message.author.id != bot.user.id or not any(a.filename == FILENAME for a in message.attachments)
        ):
            raise RuntimeError("Stored report identity mismatch")
    if message is None:
        async for old in channel.history(limit=100):
            if old.author.id == bot.user.id and any(a.filename == FILENAME for a in old.attachments):
                message = old
                break
    file = discord.File(image, filename=FILENAME)
    try:
        if message is None:
            message = await channel.send(file=file, allowed_mentions=discord.AllowedMentions.none())
        else:
            message = await message.edit(content=None, embeds=[], attachments=[file],
                                         allowed_mentions=discord.AllowedMentions.none())
    finally:
        file.close()
    async with store.lock:
        await store.conn.execute("""INSERT INTO novus_admin_reports VALUES (?,?)
            ON CONFLICT(channel_id) DO UPDATE SET message_id=excluded.message_id""",
            (channel_id, message.id))
        await store.conn.commit()
    confirmed = await channel.fetch_message(message.id)
    if confirmed.author.id != bot.user.id or not any(a.filename == FILENAME for a in confirmed.attachments):
        raise RuntimeError("Report readback failed; check Discord before retrying")
    return "Verified Discord report: " + confirmed.jump_url + "\n" + summary


async def handle_issue(bot, store, render, session, base, repo_id, issue, channel_id):
    issue_id, number = issue["id"], issue["number"]
    # Read the current issue and reject renamed requests. The issue author alone
    # is insufficient if another repository collaborator can edit the title.
    current = await request(session, "GET", f"{base}/issues/{number}")
    if (current.get("id") != issue_id or current.get("title") != issue["title"]
            or current.get("state") != "open" or (current.get("body") or "").strip()
            or current.get("user", {}).get("id") != issue["user"]["id"]):
        return
    async with store.lock:
        row = await store.one("SELECT state,result,notified FROM novus_admin_requests WHERE issue_id=?", (issue_id,))
    if not row:
        if current.get("created_at") != current.get("updated_at"):
            log.warning("Admin queue ignored modified request issue=%d", number)
            return
        events = await request(session, "GET", f"{base}/issues/{number}/events",
                               params={"per_page": 100})
        if not isinstance(events, list) or events:
            log.warning("Admin queue ignored request with prior issue events issue=%d", number)
            return
    async with store.lock:
        if not row:
            await store.conn.execute("INSERT INTO novus_admin_requests(issue_id,state) VALUES (?,'running')", (issue_id,))
            await store.conn.commit()
    if row and row["notified"]:
        return
    if not row:
        action = ACTIONS[issue["title"]]
        try:
            result = await perform(bot, store, render, action, channel_id)
            state = "success"
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Errors can contain URLs/credentials; only log the exception type.
            log.warning("Admin action %s failed (%s)", action, type(exc).__name__)
            state = "failed"
            result = "Action failed or could not be verified. Check Railway logs and Discord before retrying."
        async with store.lock:
            await store.conn.execute("UPDATE novus_admin_requests SET state=?,result=? WHERE issue_id=?",
                                     (state, result, issue_id))
            await store.conn.commit()
    else:
        state, result = row["state"], row["result"]
        if state == "running":
            return
    await private_repo(session, base, repo_id)
    await request(session, "POST", f"{base}/issues/{number}/comments",
                  json={"body": f"Novus Apex | {state}\n\n{result}"})
    async with store.lock:
        await store.conn.execute("UPDATE novus_admin_requests SET notified=1 WHERE issue_id=?", (issue_id,))
        await store.conn.commit()
    log.info("Admin queue action complete issue=%d state=%s", number, state)


async def run(bot, store, render):
    token = os.environ.get("NOVUS_ADMIN_GITHUB_TOKEN", "")
    repo = os.environ.get("NOVUS_ADMIN_REPO", "")
    owner = os.environ.get("NOVUS_ADMIN_GITHUB_USER_ID", "")
    channel = os.environ.get("NOVUS_ADMIN_BINGO_CHANNEL_ID", "")
    if not (token and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo)
            and owner.isdigit() and channel.isdigit() and int(owner) > 0 and int(channel) > 0):
        log.info("Novus admin queue disabled: complete opt-in configuration required")
        return
    base = "/repos/" + repo
    headers = {"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "Novus-Apex-Admin"}
    repo_id = None
    activated = None
    async with aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=20)) as session:
        while not bot.is_closed():
            try:
                verified_id = await private_repo(session, base, repo_id)
                if repo_id is None:
                    repo_id = verified_id
                    activated = await initialize(store, repo_id)
                    log.info("Novus admin queue ready; actions=%d", len(ACTIONS))
                if activated is None:
                    activated = await initialize(store, repo_id)
                pending = []
                for page in range(1, 11):
                    issues = await request(session, "GET", base + "/issues",
                        params={"state": "open", "sort": "created", "direction": "desc",
                                "per_page": 100, "page": page})
                    if not isinstance(issues, list):
                        raise RuntimeError("Unexpected issue response")
                    pending.extend(i for i in issues if authorized(i, int(owner), activated))
                    if len(issues) < 100 or any(parse_time(i["created_at"]) <= activated for i in issues):
                        break
                for issue in reversed(pending):
                    # Verify the repository still is private before any side effect.
                    await private_repo(session, base, repo_id)
                    await handle_issue(bot, store, render, session, base, repo_id, issue, int(channel))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("Novus admin queue poll failed (%s)", type(exc).__name__)
            await asyncio.sleep(60)
