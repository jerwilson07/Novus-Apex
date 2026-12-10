"""Wiki price valuation primitives. No production scoring or network calls on import."""
from dataclasses import dataclass
from fractions import Fraction
from contributions_policy import positive_int

WIKI_BASE="https://prices.runescape.wiki/api/v2/osrs"

@dataclass(frozen=True)
class Quote:
    item_id: int
    gp: int
    high_time: int
    low_time: int

def quote_from_latest(payload,item_id,now_epoch,*,max_age_seconds=86400):
    """Conservative midpoint of two recent observations; no invented or stale price.
    Freshness and midpoint are proposed defaults, not approved scoring policy.
    """
    if not all(positive_int(x) for x in (item_id,now_epoch,max_age_seconds)):
        return None
    try:
        row=payload["data"][str(item_id)]
        high,low,ht,lt=(row[k] for k in ("high","low","highTime","lowTime"))
        if not all(positive_int(x) for x in (high,low,ht,lt)):
            return None
        if not all(0<=now_epoch-t<=max_age_seconds for t in (ht,lt)):
            return None
        return Quote(item_id,(high+low+1)//2,ht,lt)
    except (KeyError,TypeError):
        return None

@dataclass(frozen=True)
class CatalogueEntry:
    item_id: int
    source: str
    minimum_gp: int=0
    fixed_points: int | None=None
    completed_item_id: int | None=None
    component_share: Fraction=Fraction(1)
    def __post_init__(self):
        if not positive_int(self.item_id) or not isinstance(self.source,str) or not self.source.strip():
            raise ValueError("Invalid item/source")
        if type(self.minimum_gp) is not int or self.minimum_gp<0:
            raise ValueError("Invalid minimum")
        if self.fixed_points is not None and (not positive_int(self.fixed_points) or self.minimum_gp or self.completed_item_id is not None):
            raise ValueError("Fixed reward cannot also use GP valuation")
        if not isinstance(self.component_share,Fraction) or not 0<self.component_share<=1:
            raise ValueError("Invalid component share")
        if self.completed_item_id is not None and not positive_int(self.completed_item_id):
            raise ValueError("Invalid completed item")
        if self.completed_item_id is None and self.component_share!=1:
            raise ValueError("Component must have completed item")

def value_entry(entry,quote):
    """Return one unit's proposed effective GP value or None; fixed points separate.
    Missing quote stays unresolved even when a floor exists; no silent underaward.
    """
    if entry.fixed_points is not None:
        return None
    expected=entry.completed_item_id or entry.item_id
    if not isinstance(quote,Quote) or quote.item_id!=expected or not positive_int(quote.gp):
        return None
    share=quote.gp*entry.component_share
    return max(entry.minimum_gp,(share.numerator*2+share.denominator)//(2*share.denominator))

async def fetch_latest(session,user_agent,*,base=WIKI_BASE):
    """Fetch a bulk quote snapshot using an existing aiohttp session.
    Runtime must cache snapshots, throttle refreshes, and handle network failures.
    """
    if not isinstance(user_agent,str) or not user_agent.strip():
        raise ValueError("Descriptive Wiki User-Agent required")
    if base not in ("https://prices.runescape.wiki/api/v2/osrs","https://prices.runescape.wiki/api/v1/osrs"):
        raise ValueError("Unexpected API base")
    async with session.get(base+"/latest",headers={"User-Agent":user_agent},timeout=15,allow_redirects=False) as response:
        response.raise_for_status()
        payload=await response.json()
    if not isinstance(payload,dict) or not isinstance(payload.get("data"),dict):
        raise ValueError("Unexpected Wiki payload")
    return payload
