"""Pure Novus Dink notification preview. No Discord sends or award side effects."""
import re
from dink_feed_gate import ALLOWED_TYPES, membership_index
from discord import AllowedMentions, Embed
from discord.utils import escape_markdown, escape_mentions

CYAN = 0x00A8E1
LABELS = {
    "LOOT": "Loot",
    "PET": "Pet",
    "COLLECTION": "Collection Log",
    "COMBAT_ACHIEVEMENT": "Combat Achievement",
    "CLUE": "Clue Scroll",
    "PLAYER_KILL": "Player Kill",
    "CHAT": "Radiant Oathplate",
}

def safe(value, limit=120):
    if not isinstance(value, str):
        return ""
    value = " ".join(value.split())
    value = re.sub(r"https?://\S+|discord\.gg/\S+", "[link removed]", value, flags=re.I)
    value = re.sub(r"[@<>]", "", value)
    return escape_mentions(escape_markdown(value[:limit]))

def quantity(value):
    return f"{value:,}" if type(value) is int and 0 < value <= 2**31-1 else ""

def preview(observation, snapshot, *, now=None):
    """Render privately, after rechecking stable identity. Treat game claims as unverified."""
    if not isinstance(observation, dict) or observation.get("status") != "membership_matched_unverified_origin":
        raise ValueError("Observation required")
    kind = observation.get("type")
    if kind not in ALLOWED_TYPES:
        raise ValueError("Unsupported notification")
    accounts = membership_index(snapshot, now=now)
    name = observation.get("rsn")
    wid = observation.get("wom_id")
    if type(wid) is not int or not isinstance(name, str) or accounts.get(name) != wid:
        return None
    extra = observation.get("extra")
    if not isinstance(extra, dict):
        raise ValueError("Invalid observation metadata")
    lines = [f"**{safe(name)}**"]
    if kind == "LOOT":
        source = safe(extra.get("source"))
        if source:
            lines.append(source)
        items = extra.get("items", [])
        if not isinstance(items, list):
            raise ValueError("Invalid loot metadata")
        for item in items[:8]:
            if not isinstance(item, dict):
                continue
            item_name, amount = safe(item.get("name")), quantity(item.get("quantity"))
            if item_name and amount:
                lines.append(f"• {item_name} × {amount}")
        if len(items) > 8:
            lines.append(f"*+ {len(items)-8} additional reported items*")
    elif kind == "CHAT":
        lines.append("Radiant Oathplate creation evidence (review required).")
    else:
        keys = {
            "PET": ("petName", "source"),
            "COLLECTION": ("itemName", "source"),
            "COMBAT_ACHIEVEMENT": ("task", "tier"),
            "CLUE": ("clueType", "source"),
            "PLAYER_KILL": ("victimName",),
        }[kind]
        lines.extend(value for key in keys if (value := safe(extra.get(key))))
    kc = quantity(extra.get("killCount"))
    if kc:
        lines.append(f"**KC:** {kc}")
    embed = Embed(title=f"NOVUS | {LABELS[kind]}", description="\n".join(lines), color=CYAN)
    embed.set_footer(text="Private pilot • Client-reported, not independently verified")
    return {"embed": embed, "allowed_mentions": AllowedMentions.none()}
