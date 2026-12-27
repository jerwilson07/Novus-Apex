"""Wiki price valuation primitives. No production scoring or network calls on import."""
import asyncio
import json
import time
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
    component_deduction_gp: int=0
    component_deduction_item_id: int | None=None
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
        if type(self.component_deduction_gp) is not int or self.component_deduction_gp<0:
            raise ValueError("Invalid component deduction")
        if self.component_deduction_item_id is not None and (not positive_int(self.component_deduction_item_id)
                or self.completed_item_id is None or self.component_deduction_item_id in (self.item_id,self.completed_item_id)
                or self.component_deduction_gp or self.component_share!=1):
            raise ValueError("Invalid independently quoted component deduction")
        if self.completed_item_id is None and (self.component_share!=1 or self.component_deduction_gp):
            raise ValueError("Component must have completed item")

def value_entry(entry,quote,*,deduction_quote=None):
    """Return one unit's proposed effective GP value or None; fixed points separate.
    Missing quote stays unresolved even when a floor exists; no silent underaward.
    """
    if entry.fixed_points is not None:
        return None
    expected=entry.completed_item_id or entry.item_id
    if not isinstance(quote,Quote) or quote.item_id!=expected or not positive_int(quote.gp):
        return None
    deduction=entry.component_deduction_gp
    if entry.component_deduction_item_id is not None:
        if (not isinstance(deduction_quote,Quote) or deduction_quote.item_id!=entry.component_deduction_item_id
                or not positive_int(deduction_quote.gp)):
            return None
        deduction=deduction_quote.gp
    elif deduction_quote is not None:
        return None
    share=quote.gp*entry.component_share
    return max(entry.minimum_gp,(share.numerator*2+share.denominator)//(2*share.denominator)-deduction)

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
        if response.status!=200 or response.content_type!="application/json":
            raise ValueError("Unexpected Wiki response")
        chunks=[]
        size=0
        async for chunk in response.content.iter_chunked(65536):
            size+=len(chunk)
            if size>8*1024*1024:
                raise ValueError("Wiki response too large")
            chunks.append(chunk)
        def unique(pairs):
            result={}
            for key,value in pairs:
                if key in result:
                    raise ValueError("Duplicate Wiki response key")
                result[key]=value
            return result
        def invalid_constant(value):
            raise ValueError("Invalid Wiki numeric constant")
        payload=json.loads(b"".join(chunks),object_pairs_hook=unique,parse_constant=invalid_constant)
    if not isinstance(payload,dict) or not isinstance(payload.get("data"),dict):
        raise ValueError("Unexpected Wiki payload")
    return payload


class WikiPriceCache:
    """Shared, bounded bulk-price cache; failures hold rather than use stale data.

    Uses a monotonic fetch schedule and UTC quote timestamps. No API calls at
    import time. A caller owns the aiohttp session and lifecycle.
    """
    def __init__(self,session,user_agent,*,refresh_seconds=300,retry_seconds=60,
                 clock=time.monotonic,epoch=time.time):
        if (not isinstance(user_agent,str) or not user_agent.strip()
                or not 60<=refresh_seconds<=900 or not 30<=retry_seconds<=refresh_seconds):
            raise ValueError("Invalid Wiki cache settings")
        self.session=session
        self.user_agent=user_agent
        self.refresh_seconds=refresh_seconds
        self.retry_seconds=retry_seconds
        self.clock=clock
        self.epoch=epoch
        self.lock=asyncio.Lock()
        self.payload=None
        self.fetched_at=None
        self.next_attempt=0

    async def latest(self):
        async with self.lock:
            now=self.clock()
            if self.payload is not None and 0<=now-self.fetched_at<self.refresh_seconds:
                return self._copy()
            if now<self.next_attempt:
                return None
            # Clear expired data before I/O; an outage cannot revive it.
            self.payload=None
            self.next_attempt=now+self.retry_seconds
            try:
                payload=await fetch_latest(self.session,self.user_agent)
            except Exception:
                return None
            # Retain only the fields used for independent valuation.
            self.payload={"data":{key:{k:row.get(k) for k in ("high","low","highTime","lowTime")}
                                   for key,row in payload["data"].items()
                                   if isinstance(key,str) and key.isascii() and key.isdigit()
                                   and isinstance(row,dict)}}
            self.fetched_at=self.clock()
            self.next_attempt=self.fetched_at+self.refresh_seconds
            return self._copy()

    def _copy(self):
        return {"data":{key:dict(row) for key,row in self.payload["data"].items()}}

    async def quote(self,item_id):
        payload=await self.latest()
        return quote_from_latest(payload,item_id,int(self.epoch())) if payload is not None else None
