"""Canonical custom Discord emoji IDs for Novus Apex (mirrored shared IDs). Keep names and snowflakes together."""

EMOJI_DATA = {
    "challenger": ("challenger", 1537948227007946913, False),
    "corp": ("Corp", 1533162972250247188, False),
    "cox": ("cox", 1581514640800620696, False),
    "cox_cm": ("COX_CM", 1533158243449438359, False),
    "duellist": ("Duellist", 1533593935136686100, False),
    "expert": ("Expert", 1533593962344874124, False),
    "grandmaster": ("grandmaster", 1537938093041131631, False),
    "gwd": ("GWD", 1533164221661974710, False),
    "huey": ("Huey", 1533163524858183860, False),
    "infernal": ("infernal", 1578239952813293618, False),
    "inquisitor": ("Inquisitor", 1533593992724353144, False),
    "knight": ("Knight", 1533594022554374205, False),
    "master": ("master", 1537938151161471006, False),
    "neoncheck": ("neoncheck", 1575270636455076010, True),
    "nex": ("Nex", 1533163395136884848, False),
    "nightmare": ("Nightmare", 1533162891799433326, False),
    "paladin": ("Paladin", 1533594118838681600, False),
    "paragon": ("paragon", 1537938580008206357, False),
    "pb1": ("pb1", 1572259759548272752, False),
    "quiver": ("quiver", 1578239642048798720, False),
    "raid_elder": ("Raid_Elder", 1558658764205326376, False),
    "royal_titans": ("royal_titans", 1534739178158555176, False),
    "squire": ("Squire", 1533593757369237686, False),
    "tfa": ("tfa", 1577916989454811240, False),
    "toa": ("toa", 1571026885293383803, False),
    "toa_em": ("toa_em", 1571026849654382682, False),
    "tob": ("tob", 1571026918277652510, False),
    "tob_hm": ("TOB_HM", 1533159141701451886, False),
    "trialmember": ("trialmember", 1533946766242742473, False),
    "vanguard": ("vanguard", 1537938630977261638, False),
    "wildy_content": ("Wildy_content", 1533163308218318918, False),
    "yama": ("Yama", 1533163601710546964, False),
    "zukhelm": ("zukhelm", 1533235097514414171, False),
}

# Apex-specific icons and podium trophies.
EMOJI_DATA.update({
    "amoxliatl": ("amoxliatl", 1572891310992527431, False),
    "hespori": ("hespori", 1572891309214142504, False),
    "pb2": ("pb2", 1572259827885940928, False),
    "pb3": ("pb3", 1572260053191491634, False),
})

EMOJIS = {
    key: f"<{'a' if animated else ''}:{name}:{emoji_id}>"
    for key, (name, emoji_id, animated) in EMOJI_DATA.items()
}


PRESTIGE_RANKS = ("templar", "sovereign", "ascendant")

def refresh_prestige_rank_icons(guild_emojis):
    """Bind existing available Novus guild emojis by exact rank name.
    Never create emojis, confuse role IDs with emoji IDs or guess aliases.
    """
    missing=[]
    for key in PRESTIGE_RANKS:
        matches=[e for e in guild_emojis if e.name.casefold()==key and e.available]
        if len(matches)!=1:
            EMOJIS.pop(key,None)
            EMOJI_DATA.pop(key,None)
            missing.append(key)
            continue
        e=matches[0]
        EMOJI_DATA[key]=(e.name,e.id,e.animated)
        EMOJIS[key]=f"<{'a' if e.animated else ''}:{e.name}:{e.id}>"
    return tuple(missing)

PRESTIGE_ROLE_IDS = {
    "templar": 1581963954723356773,
    "sovereign": 1581964662847836160,
    "ascendant": 1581964748151324762,
}

async def provision_prestige_rank_icons(guild):
    """Copy only the three approved role assets into missing custom emojis.

    Existing names are never overwritten or duplicated. Read the actual role
    assets from Discord rather than downloading guessed sprite artwork.
    """
    if guild.id != 1532817291048124466:
        raise ValueError("Novus guild required")
    emojis=list(await guild.fetch_emojis())
    roles={role.id:role for role in await guild.fetch_roles()}
    results={}
    for key,role_id in PRESTIGE_ROLE_IDS.items():
        matches=[e for e in emojis if e.name.casefold()==key]
        if matches:
            results[key]="existing" if len(matches)==1 and matches[0].available else "name conflict or unavailable"
            continue
        role=roles.get(role_id)
        icon=getattr(role,"icon",None)
        if role is None or role.name.casefold()!=key or not callable(getattr(icon,"read",None)):
            results[key]="role image unavailable"
            continue
        try:
            data=await icon.read()
            if not data or len(data)>256*1024:
                results[key]="unsupported role image size"
                continue
            emoji=await guild.create_custom_emoji(name=key,image=data,reason="Reuse approved Novus prestige role artwork in rank embeds")
            emojis.append(emoji)
            results[key]="created"
        except Exception as exc:
            results[key]=type(exc).__name__
    # Verify against Discord, not simply the response to the create request.
    live=await guild.fetch_emojis()
    missing=refresh_prestige_rank_icons(live)
    return results,missing

def rank_label(rank, *, fallback="Unverified", ca=False):
    """Use the canonical Novus in-game rank sprite wherever available.
    Do not substitute an unrelated icon for an unregistered prestige rank.
    """
    if not rank:
        return fallback
    key=rank.casefold().strip()
    name=key.title()
    icon=EMOJIS.get("squire" if key=="trial member" else key)
    if ca and key in ("master","grandmaster"):
        name+=" CA"
    return f"{icon} {name}" if icon else name


def emoji_parts(key):
    """Name and exact integer ID for Discord component options."""
    name, emoji_id, _ = EMOJI_DATA[key]
    return name, emoji_id

# Shared status marks and legacy input normalization.
NOVUS_CHECK = EMOJIS["neoncheck"]
STATUS_X = "❌"
STATUS_INCOMPLETE = "✖️"
STATUS_ATTENTION = "🟡"
STATUS_PENDING = "⏳"
STATUS_WARNING = STATUS_ATTENTION  # compatibility for existing attention callers

_LEGACY_CHECKS = ("✅", "✔️", "✔", "✓", ":white_check_mark:", ":heavy_check_mark:", "<:Check:1154902522008445078>", ":Check:")

def replace_status_marks(value):
    for mark in _LEGACY_CHECKS:
        value = value.replace(mark, NOVUS_CHECK)
    # Keep neutral and rejection symbols distinct; never infer a red X\'s meaning.
    value = value.replace(":heavy_multiplication_x:", STATUS_INCOMPLETE)
    value = value.replace(":x:", STATUS_X)
    return value.replace("⚠️", STATUS_ATTENTION).replace("⚠", STATUS_ATTENTION).replace(":warning:", STATUS_ATTENTION).replace(":yellow_circle:", STATUS_ATTENTION).replace(":hourglass_flowing_sand:", STATUS_PENDING)

def check():
    return NOVUS_CHECK

