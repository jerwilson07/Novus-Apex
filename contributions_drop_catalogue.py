"""Manual drop item discovery, not eligibility or proof verification."""
from dataclasses import dataclass
import asyncio
import json
import time
from discord import app_commands
from contributions_policy import positive_int
from contributions_ranking_preview import load_draft
from contributions_achievement_review import ALIASES
from contributions_drop_valuation_registry import COMPONENT_NAMES
from contributions_pet_registry import PETS

MAPPING_URL="https://prices.runescape.wiki/api/v2/osrs/mapping"
MAX_BYTES=8*1024*1024

def norm(value):
    return " ".join(value.casefold().replace("’","'").replace("-"," ").split())

@dataclass(frozen=True)
class SearchItem:
    key: str
    name: str
    item_id: int | None=None
    reward: str | None=None
    icon: str | None=None

class ItemCatalogue:
    def __init__(self,mapping):
        if not isinstance(mapping,list) or len(mapping)>30000:
            raise ValueError("Invalid Wiki mapping")
        self.items={}
        for row in mapping:
            if not isinstance(row,dict):
                raise ValueError("Invalid Wiki item")
            item_id,name=row.get("id"),row.get("name")
            if not positive_int(item_id) or not isinstance(name,str) or not 1<=len(name)<=100:
                raise ValueError("Invalid Wiki item identity")
            key=f"item:{item_id}"
            if key in self.items:
                raise ValueError("Duplicate item ID")
            icon=row.get("icon")
            self.items[key]=SearchItem(key,name,item_id,icon=icon if isinstance(icon,str) else None)
        for item_id,name in COMPONENT_NAMES.items():
            key=f"item:{item_id}"
            if key in self.items and norm(self.items[key].name)!=norm(name):
                raise ValueError("Conflicting component identity")
            self.items.setdefault(key,SearchItem(key,name,item_id))
        for key,(name,reward) in PETS.items():
            self.items[key]=SearchItem(key,name,reward=reward)
        # Explicitly supported policy rewards, not arbitrary free-text entries.
        # Pets require a named, source-verified species registry before scoring.
        for reward in load_draft()["fixed_points"]:
            if reward in ("pvm pet","skilling pet"):
                continue
            key="reward:"+reward
            display={"blorva":"Blorva","radiant oathplate":"Radiant Oathplate",
                     "master ca":"Master Combat Achievements","grandmaster ca":"Grandmaster Combat Achievements"}.get(reward,reward.capitalize())
            self.items[key]=SearchItem(key,display,reward=reward)
    def resolve(self,key):
        return self.items.get(key) if isinstance(key,str) else None
    def search(self,query,limit=25):
        if not isinstance(query,str) or type(limit) is not int or not 1<=limit<=25:
            raise ValueError("Invalid item search")
        q=norm(query)
        if not q:
            return []
        matches=[]
        for item in self.items.values():
            names=[norm(item.name)]
            if item.reward:
                names.extend(norm(a) for a,v in ALIASES.items() if v==item.reward)
            if item.item_id:
                names.append(str(item.item_id))
            rank=min((0 if n==q else 1 if n.startswith(q) else 2 if q in n else 3
                      for n in names),default=3)
            if rank<3:
                matches.append((rank,item.reward is None,item.name.casefold(),item.key,item))
        return [x[-1] for x in sorted(matches)[:limit]]
    def choices(self,query):
        return [app_commands.Choice(name=item.name,value=item.key) for item in self.search(query)]

class CatalogueCache:
    """Refresh independently of autocomplete; stale names never imply valid pricing."""
    def __init__(self,session,user_agent,*,clock=time.monotonic,refresh_seconds=86400):
        if not isinstance(user_agent,str) or not user_agent.strip() or refresh_seconds<3600:
            raise ValueError("Descriptive Wiki user agent and bounded refresh required")
        self.session=session
        self.user_agent=user_agent
        self.clock=clock
        self.refresh_seconds=refresh_seconds
        self.current=ItemCatalogue([])
        self.next_attempt=0
        self.lock=asyncio.Lock()
    async def refresh(self):
        async with self.lock:
            if self.clock()<self.next_attempt:
                return False
            self.next_attempt=self.clock()+300
            try:
                async with self.session.get(MAPPING_URL,headers={"User-Agent":self.user_agent},
                                            timeout=15,allow_redirects=False) as response:
                    response.raise_for_status()
                    if response.status!=200 or response.content_type!="application/json":
                        raise ValueError("Unexpected Wiki response")
                    body=bytearray()
                    async for chunk in response.content.iter_chunked(65536):
                        body.extend(chunk)
                        if len(body)>MAX_BYTES:
                            raise ValueError("Mapping too large")
                mapping=json.loads(body)
                if not isinstance(mapping,list) or not mapping:
                    raise ValueError("Empty mapping")
                catalogue=ItemCatalogue(mapping)
            except Exception:
                return False
            self.current=catalogue
            self.next_attempt=self.clock()+self.refresh_seconds
            return True
