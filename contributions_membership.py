"""Read-only private Sync membership adapter, staged only.

No public endpoints, role mutations, persistent membership copies or token logs.
The caller must configure the Railway private origin and bearer secret.
"""
from datetime import datetime, timezone
from urllib.parse import urlsplit
import json
import re

from contributions_party import MembershipSnapshot, RosterAccount, AccountLink
from contributions_policy import GUILD_ID, positive_int, normalize_rsn, utc

GROUP_ID = 25802
MAX_BYTES = 512 * 1024
MAX_ACCOUNTS = 1000


def decode_snapshot(doc, now, *, max_age_seconds=900):
    if (not isinstance(doc, dict) or type(doc.get("schema_version")) is not int
            or doc["schema_version"] != 1 or doc.get("guild_id") != GUILD_ID
            or doc.get("group_id") != GROUP_ID or doc.get("complete") is not True):
        raise ValueError("Invalid membership snapshot scope")
    if not positive_int(max_age_seconds) or not positive_int(doc.get("generated_at")):
        raise ValueError("Invalid snapshot timestamp")
    try:
        captured = datetime.fromtimestamp(doc["generated_at"], timezone.utc)
    except (ValueError, OverflowError, OSError):
        raise ValueError("Invalid snapshot timestamp") from None
    if not 0 <= (utc(now) - captured).total_seconds() <= max_age_seconds:
        raise ValueError("Stale membership snapshot")
    for key in ("roster", "links", "active_discord_ids", "ineligible_wom_ids"):
        if not isinstance(doc.get(key), list) or len(doc[key]) > MAX_ACCOUNTS:
            raise ValueError("Invalid snapshot collection")
    roster = {}
    names = set()
    for row in doc["roster"]:
        if not isinstance(row, dict) or not positive_int(row.get("wom_id")):
            raise ValueError("Invalid roster")
        wid = row["wom_id"]
        name = normalize_rsn(row.get("rsn"))
        if wid in roster or name in names:
            raise ValueError("Duplicate roster identity")
        roster[wid] = name
        names.add(name)
    if not roster:
        raise ValueError("Empty roster")
    def ids(values):
        if any(not positive_int(value) for value in values) or len(set(values)) != len(values):
            raise ValueError("Invalid identity collection")
        return frozenset(values)
    active = ids(doc["active_discord_ids"])
    ineligible = ids(doc["ineligible_wom_ids"])
    if not ineligible <= roster.keys():
        raise ValueError("Unknown ineligible account")
    links = {}
    primaries = set()
    for row in doc["links"]:
        if not isinstance(row, dict):
            raise ValueError("Invalid link")
        wid, did, primary = row.get("wom_id"), row.get("discord_id"), row.get("primary")
        if (not positive_int(wid) or not positive_int(did) or type(primary) is not bool
                or wid not in roster or wid in links or wid in ineligible or did not in active):
            raise ValueError("Invalid linked identity")
        if primary:
            if did in primaries:
                raise ValueError("Duplicate primary")
            primaries.add(did)
        links[wid] = AccountLink(wid, did, primary)
    if primaries != active:
        raise ValueError("Missing verified primary")
    return MembershipSnapshot(captured, True, tuple(RosterAccount(wid, name) for wid, name in roster.items()),
                              tuple(links.values()), active, ineligible)


def membership_url(origin):
    if not isinstance(origin, str) or not origin.isascii():
        raise ValueError("Private Sync origin required")
    parsed = urlsplit(origin)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or not re.fullmatch(r"[a-z0-9-]+\.railway\.internal", parsed.hostname)
            or parsed.username is not None or parsed.password is not None
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment
            or parsed.port is None or not 1 <= parsed.port <= 65535):
        raise ValueError("Private Railway origin with explicit port required")
    return origin.rstrip("/") + "/contributions/membership"


async def fetch_snapshot(session, origin, token, now):
    url = membership_url(origin)
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43,256}", token):
        raise ValueError("Private bearer required")
    async with session.get(url, headers={"Authorization": "Bearer " + token},
                           timeout=10, allow_redirects=False) as response:
        if response.status != 200:
            raise ValueError("Membership unavailable")
        if response.content_type != "application/json":
            raise ValueError("Invalid membership response")
        body = bytearray()
        async for chunk in response.content.iter_chunked(16384):
            body.extend(chunk)
            if len(body) > MAX_BYTES:
                raise ValueError("Membership response too large")
    return decode_snapshot(json.loads(body), now)
