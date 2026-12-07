"""Pure V4 scoring for approved evidence. No Discord or database side effects.

The workbook is the authority. Staff must verify provenance, event window,
membership, provisional raid/Colosseum eligibility, and evidence uniqueness.
The best single collection path counts; alternative paths never stack.
"""
from collections import Counter, defaultdict
from datetime import timedelta
from bingo_v4 import TILES, ELIGIBLE_PETS, BOUNTIES, BOUNTY_POINTS

def norm(value):
    return " ".join(str(value).casefold().replace("’", "'").split())

def group(names, points, limit=1, distinct=True, minimum=1):
    return (tuple(norm(n) for n in names.split(";")), points, limit, distinct, minimum)

def same(names, points, n, distinct=True):
    return [group(names, points, n, distinct)]

def sets(prefixes, pieces, points):
    return [same(";".join(f"{prefix} {piece}" for piece in pieces),points,len(pieces)) for prefix in prefixes]

# A path consists of independently capped groups. A path completes only
# when every group is satisfied. Each path gets its specified completion bonus.
PATHS = {}
def add(k, groups, bonus=None):
    PATHS.setdefault(k, []).append((groups, TILES[k-1][4] if bonus is None else bonus))

add(1,same("Crystal tool seed",40,1))
add(2,same("Echo crystal;Sunfire fanatic helm;Sunfire fanatic cuirass;Sunfire fanatic chausses;Tonalztics of ralos",15,2,False))
add(3,same("Voidwaker blade;Voidwaker hilt;Voidwaker gem",10,3))
add(4,same("Berserker ring;Warrior ring;Archers ring;Seers ring",6,4))
add(5,same("Elder venator fang;Crimson kisten",40,1))
for names in ("Bandos chestplate;Bandos tassets;Bandos boots","Armadyl helmet;Armadyl chestplate;Armadyl chainskirt"):
    add(6,same(names,10,3))
for names in ("Saradomin sword;Armadyl crossbow;Saradomin's light","Zamorakian spear;Steam battlestaff;Staff of the dead"):
    add(7,same(names,10,3))
add(8,same("Oathplate helm;Oathplate chest;Oathplate legs",20,2))
add(9,same("Broken dragon hook",20,1))
add(10,same("Awakener's orb | Vardorvis;Awakener's orb | Duke Sucellus;Awakener's orb | Leviathan;Awakener's orb | Whisperer",6,4))
add(11,same("Venator shard",10,3,False))
add(12,same("Tormented synapse;Burning claw",15,2))
add(13,same("Dexterous prayer scroll;Arcane prayer scroll;Twisted bow;Dragon hunter crossbow;Twisted buckler;Dinh's bulwark;Elder maul;Kodai insignia;Ancestral hat;Ancestral robe top;Ancestral robe bottom;Dragon claws",10,4))
for names in ("Blood moon helm;Blood moon chestplate;Blood moon tassets;Dual macuahuitl","Blue moon helm;Blue moon chestplate;Blue moon tassets;Blue moon spear","Eclipse moon helm;Eclipse moon chestplate;Eclipse moon tassets;Eclipse atlatl"):
    add(14,same(names,8,4))
# Raid source key must be accompanied by staff-verified purple evidence.
add(15,same("CoX purple;ToB purple;ToA purple;TFA purple",10,4))
add(16,same("Mokhaiotl cloth;Eye of Ayak;Avernic treads",20,2))
add(17,same("Torva full helm;Torva platebody;Torva platelegs;Zaryte vambraces;Nihil horn;Ancient hilt",20,2,False))
add(18,same("Fire element staff crown;Ice element staff crown",12,2))
add(19,same("Tanzanite fang;Magic fang;Serpentine visage",10,3))
add(20,same("Ultor vestige;Magus vestige;Venator vestige;Bellator vestige;Executioner's axe head;Eye of the Duke;Leviathan's lure;Siren's staff",20,2))
add(21,same("Inquisitor's great helm;Inquisitor's hauberk;Inquisitor's plateskirt;Inquisitor's mace;Nightmare staff",20,2,False),10)
add(21,same("Harmonised orb;Eldritch orb;Volatile orb",50,1),0)
add(22,[group("Godsword shard 1;Godsword shard 2;Godsword shard 3",5,3),group("Bandos hilt;Armadyl hilt;Saradomin hilt;Zamorak hilt;Ancient hilt",15)])
add(23,same("Justiciar faceguard;Justiciar chestguard;Justiciar legguards",13,3))
add(24,same("Rondache;Lightbearer;Avernic defender hilt",6,5,False))
add(25,same("Primordial crystal;Eternal crystal;Pegasian crystal",10,3))
add(26,same("Hydra's eye;Hydra's fang;Hydra's heart",8,3))
add(27,same("Noxious point;Noxious blade;Noxious pommel",10,3))
add(28,same("Unsired",12,2,False))
add(29,same("Granite hammer;Granite ring;Granite gloves;Black tourmaline core",12,2))
add(30,[group("Enhanced crystal weapon seed",25),group("Crystal armour seed",7,2,False)])
for names in (
    "Ahrim's hood;Ahrim's robetop;Ahrim's robeskirt;Ahrim's staff",
    "Dharok's helm;Dharok's platebody;Dharok's platelegs;Dharok's greataxe",
    "Guthan's helm;Guthan's platebody;Guthan's chainskirt;Guthan's warspear",
    "Karil's coif;Karil's leathertop;Karil's leatherskirt;Karil's crossbow",
    "Torag's helm;Torag's platebody;Torag's platelegs;Torag's hammers",
    "Verac's helm;Verac's brassard;Verac's plateskirt;Verac's flail"):
    add(31,same(names,6,4))
add(32,same("Spectral sigil;Arcane sigil;Elysian sigil",60,1))
add(33,same("Masori mask;Masori body;Masori chaps",13,3))
add(34,[group("Dragon hunter wand",15),group("Tome of earth",10),group("Hueycoatl hide",5,1,False,3)])
# Exact TFA purple list requires staff confirmation; use a distinct, staff
# verified item name, not a blanket approval of every item from the raid.
add(35,same("Rondache",13,3))
add(36,same("Virtus mask;Virtus robe top;Virtus robe bottom",13,3))

ALIASES = {
    "sunfire fanatic helmet":"sunfire fanatic helm",
    "oathplate chestplate":"oathplate chest",
    "oathplate platelegs":"oathplate legs",
    "inquisitor's helm":"inquisitor's great helm",
    "crystal armor seed":"crystal armour seed",
    "hueycoatl hides":"hueycoatl hide",
}
def eligible_keys(tile):
    return sorted({n for groups,_ in PATHS[tile] for names,*_ in groups for n in names})

def parse_claim(tile, note):
    """One qualifying item per proof; optional 'xN' only for Hueycoatl hides.
    Use 'item | source' for ordinary proof metadata; DT2 orbs need exact boss.
    TFA: 'TFA purple: exact item name' (staff must verify equipment eligibility).
    Purple Rain: 'CoX purple | item name', etc. Staff checks actual purple.
    """
    import re
    raw=norm(note)
    if tile==10:
        key=raw
    elif tile==35 and raw.startswith("tfa purple:"):
        item=raw.split(":",1)[1].strip()
        if not item or item in ("pet","ordinary loot","purple","unique"):
            raise ValueError("Enter the exact TFA purple equipment name.")
        return ("tfa:"+item,1)
    else:
        key=raw.split(" | ",1)[0]
    quantity=1
    match=re.fullmatch(r"(.+?)\s+x([1-9][0-9]*)",key)
    if match:
        key,quantity=match.group(1),int(match.group(2))
    key=ALIASES.get(key,key)
    if tile==35 and key=="rondache":
        return ("tfa:rondache",1)
    if key not in eligible_keys(tile):
        raise ValueError("Item is not a recognized V4 scoring key for this tile.")
    if quantity!=1 and not (tile==34 and key=="hueycoatl hide" and quantity<=3):
        raise ValueError("Use one occurrence per proof; only Hueycoatl hides may use x2 or x3.")
    return key,quantity

def tile_score(tile, claims):
    """Return (points, complete, progress units, target units).
    Claims are normalized (item, quantity) pairs, one per approved occurrence.
    """
    counts=Counter()
    for key,qty in claims:
        if qty>0: counts[key]+=qty
    if tile==35:
        n=min(3,len([k for k,v in counts.items() if k.startswith("tfa:") and v]))
        return (13*n+(11 if n==3 else 0), n==3,n,3)
    best=(0,False,0,TILES[tile-1][6])
    for groups,bonus in PATHS[tile]:
        score=progress=target=0
        for names,points,limit,distinct,minimum in groups:
            hits=sum((int(counts[n]>0) if distinct else counts[n]) for n in names)
            earned=min(limit,hits//minimum)
            score+=earned*points;progress+=earned;target+=limit
        complete=progress==target
        candidate=(score+(bonus if complete else 0),complete,progress,target)
        if (candidate[0],candidate[1],candidate[2])>(best[0],best[1],best[2]):best=candidate
    return best

def board_snapshot(rows):
    """Recompute from approved claims, stable ID order; assign incremental
    team credit to the submitting member. Unknown/legacy notes earn nothing."""
    claims=defaultdict(list); member_points=Counter()
    for r in sorted(rows,key=lambda x:x["id"]):
        if r["status"]!="approved" or not 1<=r["tile"]<=36:continue
        tile=r["tile"]
        try: key,qty=parse_claim(tile,r["note"])
        except ValueError:continue
        before=tile_score(tile,claims[tile])[0]
        claims[tile].append((key,qty))
        member_points[r["member"]]+=tile_score(tile,claims[tile])[0]-before
    scores={k:tile_score(k,claims[k]) for k in range(1,37)}
    return scores,member_points

def bonus_scores(completed, megarares=(), pets=(), gambles=0, bounty_wins=0):
    mega={norm(v) for v in ("Twisted bow","Scythe of Vitur","Tumeken's shadow","Obligator")}
    eligible={norm(v) for v in ELIGIBLE_PETS}
    observed={norm(v) for v in pets}
    if observed.intersection({"bran","ric","bran / ric (one pet)"}):
        observed.add("bran / ric (one pet)")
    gambles=max(0,int(gambles)); completed=max(0,int(completed))
    return {
        "Daily Bounties":12*min(20,max(0,int(bounty_wins))),
        "Megarare Jackpot":25*min(2,len(mega.intersection(map(norm,megarares)))),
        "Novus Menagerie":15*len(eligible.intersection(observed)),
        "Novus Milestone":10*(completed>=12)+15*(completed>=18)+30*(completed>=24),
        "Roclave's Hell":10*min(4,gambles//10)+10*(gambles>=40),
    }

def bounty_winners(event_start, evidence):
    """Evidence has day (1..10), kind ('challenge'/'loot'), team,
    completed_at (aware datetime), verified (bool), proof_id. Only the first
    qualifying completion in its 24-hour window wins; tie by stable proof ID.
    Staff verifies the exact challenge or loot requirements from BOUNTIES.
    """
    winners={}
    for e in sorted(evidence,key=lambda x:(x["completed_at"],str(x["proof_id"]))):
        day=e["day"];kind=e["kind"]
        if not e["verified"] or not 1<=day<=len(BOUNTIES) or kind not in ("challenge","loot"):continue
        start=event_start+timedelta(days=day-1)
        if start<=e["completed_at"]<start+timedelta(hours=24):
            winners.setdefault((day,kind),e["team"])
    return winners
assert set(PATHS)==set(range(1,37))
