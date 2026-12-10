"""Conservative parser for the single-item Dink Loot Drop preview.

Derived from a visible Discord screenshot, not a captured webhook payload.
No identity lookup, scoring, network requests or Discord actions here.
"""
from dataclasses import dataclass
from decimal import Decimal
import re

from contributions_policy import normalize_rsn

LINK = re.compile(r"\[([^\[\]\n]+)\]\(https?://[^)\s]+\)")
PRICE = re.compile(r"([0-9]+(?:\.[0-9]{1,3})?)([KMB]?)", re.I)
ITEM = re.compile(r"([1-9][0-9]{0,8})\s*[x×]\s+(.{1,150})\s+\(([^()]+)\)", re.I)
SCALES = {"":1,"K":1000,"M":1000000,"B":1000000000}

@dataclass(frozen=True)
class LootPreview:
    rsn: str
    item_name: str
    quantity: int
    source: str
    kill_count: int
    displayed_item_value_gp: int
    displayed_total_value_gp: int
    rarity_text: str | None

def visible_text(value):
    if not isinstance(value,str) or len(value)>4000:
        raise ValueError("Invalid embed text")
    return LINK.sub(lambda m:m.group(1),value).strip()

def field_text(value):
    return visible_text(value).strip("\x60").strip()

def reported_gp(value):
    clean=field_text(value).replace(",","")
    clean=re.sub(r"\s+gp$","",clean,flags=re.I)
    match=PRICE.fullmatch(clean)
    if not match:
        raise ValueError("Invalid displayed price")
    price=Decimal(match[1])*SCALES[match[2].upper()]
    if price<0 or price>2**63-1 or price!=price.to_integral_value():
        raise ValueError("Invalid GP value")
    return int(price)

def parse_loot_embed(embed):
    """Return a display-only preview or None for unfamiliar/ambiguous shapes.

    An embed's visual branding is not authentication. A future adapter must
    independently validate channel/webhook, resolve item ID and membership,
    and establish a stable event identity before inserting ledger evidence.
    """
    try:
        if not isinstance(embed,dict) or embed.get("title")!="Loot Drop":
            return None
        author=normalize_rsn(visible_text(embed["author"]["name"]))
        lines=[line.strip() for line in visible_text(embed["description"]).splitlines() if line.strip()]
        if len(lines)!=3:
            return None
        recipient=re.fullmatch(r"(.+?) has looted:",lines[0],re.I)
        item=ITEM.fullmatch(lines[1])
        source=re.fullmatch(r"From:\s+(.{1,150})",lines[2],re.I)
        if not recipient or normalize_rsn(recipient[1])!=author or not item or not source:
            return None
        fields={}
        for field in embed["fields"]:
            key=field_text(field["name"]).casefold()
            if key in fields:
                return None
            fields[key]=field_text(field["value"])
        kc=fields["kill count"].replace(",","")
        if not re.fullmatch(r"[1-9][0-9]{0,9}",kc):
            return None
        return LootPreview(author,item[2].strip(),int(item[1]),source[1].strip(),
            int(kc),reported_gp(item[3]),reported_gp(fields["total value"]),
            fields.get("item rarity"))
    except (KeyError,TypeError,ValueError,AttributeError,ArithmeticError):
        return None
