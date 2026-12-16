"""Draft valuation registry. No arbitrary tradeables are eligible by discovery alone.

Tradeable names resolve only against exact Wiki mapping identities. Untradeable
component IDs are explicitly verified against their OSRS Wiki item pages.
"""
from fractions import Fraction
from contributions_valuation import CatalogueEntry
from contributions_ranking_preview import load_draft

# ID, display name, completed item ID; untradeable items absent from GE mapping.
VESTIGES=((28279,"Bellator vestige",28316),(28281,"Magus vestige",28313),
          (28283,"Venator vestige",28310),(28285,"Ultor vestige",28307))
AXE_COMPONENTS=((28319,"Executioner's axe head"),(28321,"Eye of the Duke"),
                (28323,"Siren's staff"),(28325,"Leviathan's lure"))
COMPONENT_NAMES={i:n for i,n,_ in VESTIGES}|dict(AXE_COMPONENTS)
# Expand each named floor group to exact base-item names. No substring matching.
GROUPS={
    "prayer scrolls":("dexterous prayer scroll","arcane prayer scroll"),
    "ancestral pieces":("ancestral hat","ancestral robe top","ancestral robe bottom"),
    "justiciar pieces":("justiciar faceguard","justiciar chestguard","justiciar legguards"),
    "masori pieces":("masori mask","masori body","masori chaps"),
    "orbs":("harmonised orb","volatile orb","eldritch orb"),
    "oathplate pieces":("oathplate helm","oathplate chest","oathplate legs"),
    "sunfire fanatic pieces":("sunfire fanatic helm","sunfire fanatic cuirass","sunfire fanatic chausses"),
    "torva pieces":("torva full helm (damaged)","torva platebody (damaged)","torva platelegs (damaged)"),
}
MEGARARE_SOURCES={"twisted bow":"cox","scythe of vitur":"tob","tumeken's shadow":"toa","obligator":"tfa"}

def exact_name(name):
    return " ".join(name.casefold().replace("’","'").split())

class ValuationRegistry:
    def __init__(self,mapping):
        config=load_draft()
        if not isinstance(mapping,list) or len(mapping)>30000:
            raise ValueError("Invalid Wiki mapping")
        by_name={}
        seen=set()
        for row in mapping:
            from contributions_policy import positive_int
            if not isinstance(row,dict) or not positive_int(row.get("id")) or not isinstance(row.get("name"),str):
                raise ValueError("Invalid Wiki item identity")
            i=row["id"]
            if i in seen:
                raise ValueError("Duplicate Wiki item ID")
            seen.add(i)
            by_name.setdefault(exact_name(row["name"]),[]).append(i)
        self.entries={}
        self.missing=[]
        def register(name,source,floor):
            matches=by_name.get(name,[])
            if len(matches)!=1:
                self.missing.append(name)
                return
            item_id=matches[0]
            if item_id in self.entries:
                raise ValueError("Conflicting item classification")
            self.entries[item_id]=CatalogueEntry(item_id,source,minimum_gp=floor)
        for source,rules in config["minimum_gp_millions"].items():
            for group,floor in rules.items():
                if group in ("vestiges","soulreaper axe components"):
                    continue
                for name in GROUPS.get(group,(group,)):
                    register(name,source,floor*1_000_000)
        for name in config["megarares"]:
            register(name,MEGARARE_SOURCES[name],0)
        dt2=config["minimum_gp_millions"]["dt2"]
        for i,n,ring in VESTIGES:
            self.entries[i]=CatalogueEntry(i,"dt2",minimum_gp=dt2["vestiges"]*1_000_000,
                completed_item_id=ring,component_deduction_gp=5_000_000)
        for i,n in AXE_COMPONENTS:
            self.entries[i]=CatalogueEntry(i,"dt2",minimum_gp=dt2["soulreaper axe components"]*1_000_000,
                completed_item_id=28338,component_share=Fraction(1,4))
    def resolve(self,item_id):
        return self.entries.get(item_id)
    async def estimate(self,item,cache):
        """Trusted catalogue valuation provider for private estimates."""
        from contributions_valuation import value_entry
        entry=self.resolve(item.item_id)
        if entry is None:
            return None
        quote=await cache.quote(entry.completed_item_id or entry.item_id)
        return value_entry(entry,quote)
