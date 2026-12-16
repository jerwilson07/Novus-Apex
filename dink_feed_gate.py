"""Staged Novus feed admission. No Discord sends, points, or runtime startup."""
import hashlib
import hmac
import json
import re
import time
from novus_config import GUILD_ID

GROUP_ID = 25802
DROPS_CHANNEL_ID = 1532827868155871342
ALLOWED_TYPES = frozenset(("LOOT", "PET", "COLLECTION", "COMBAT_ACHIEVEMENT", "CLUE", "PLAYER_KILL", "CHAT"))
MAX_JSON = 256 * 1024
RADIANT_MESSAGE = "The sigil violently draws power from the runes, sending a burst of blue flame out and peeling back the old darkened metal."

def radiant_chat(extra):
    return (isinstance(extra,dict) and extra.get("type") in ("GAMEMESSAGE","ENGINE","SPAM")
            and extra.get("message")==RADIANT_MESSAGE)


def rsn(value):
    if not isinstance(value, str):
        raise ValueError("Invalid RSN")
    value = " ".join(value.replace("-", " ").replace("_", " ").split()).casefold()
    if not re.fullmatch(r"[a-z0-9 ]{1,12}", value):
        raise ValueError("Invalid RSN")
    return value

def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result

def reject_constant(_):
    raise ValueError("Invalid JSON constant")

def decode_notification(raw):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_JSON:
        raise ValueError("Invalid payload length")
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                       parse_constant=reject_constant)
    if not isinstance(value, dict):
        raise ValueError("Expected object")
    return value

def membership_index(snapshot, *, now=None):
    now = int(time.time()) if now is None else now
    if (not isinstance(snapshot, dict) or snapshot.get("schema_version") != 1
            or snapshot.get("guild_id") != GUILD_ID or snapshot.get("group_id") != GROUP_ID
            or snapshot.get("complete") is not True):
        raise ValueError("Incomplete membership snapshot")
    stamp = snapshot.get("generated_at")
    if type(stamp) is not int or not 0 <= now - stamp <= 60:
        raise ValueError("Stale membership snapshot")
    rows = snapshot.get("accounts")
    if not isinstance(rows, list) or len(rows) > 500:
        raise ValueError("Invalid accounts")
    result, ids = {}, set()
    for row in rows:
        name, wid = rsn(row["rsn"]), row["wom_id"]
        if type(wid) is not int or wid <= 0 or wid in ids or name in result:
            raise ValueError("Ambiguous account")
        result[name] = wid
        ids.add(wid)
    return result

def admit(payload, snapshot, *, hash_key, now=None):
    """Return an observation, ignore an unsupported/ineligible notification,
    or raise when verification is unavailable. Client claims are not authentication.
    """
    if not isinstance(payload, dict):
        raise ValueError("Invalid notification")
    kind = payload.get("type")
    if kind not in ALLOWED_TYPES or payload.get("seasonalWorld") is not False:
        return None
    if kind=="CHAT" and not radiant_chat(payload.get("extra")):
        return None
    name = rsn(payload.get("playerName"))
    index = membership_index(snapshot, now=now)
    if name not in index:
        return None
    account = payload.get("dinkAccountHash")
    if not isinstance(account, str) or not re.fullmatch(r"[A-Za-z0-9_+/=-]{16,256}", account):
        raise ValueError("Invalid account correlation")
    if not isinstance(hash_key, bytes) or len(hash_key) < 32:
        raise ValueError("Private correlation key required")
    extra = payload.get("extra")
    if not isinstance(extra, dict):
        raise ValueError("Invalid notification metadata")
    return {"type": kind, "rsn": name, "wom_id": index[name],
            "account_fingerprint": hmac.new(hash_key, account.encode(), hashlib.sha256).hexdigest(),
            "status": "membership_matched_unverified_origin",
            "destination_id": DROPS_CHANNEL_ID}
