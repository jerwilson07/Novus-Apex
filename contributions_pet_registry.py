"""Draft pet discovery; species is not proof of a new pet acquisition.

Boss and skilling names are based on OSRS pet collection categories. Skilling
boss pets follow the boss category. Other/minigame pets need explicit policy.
https://osrs.cape-tracker.com/pets
https://oldschool.runescape.wiki/w/Pet
"""
from contributions_ranking_preview import load_draft

BOSS_PETS=(
    "Abyssal orphan","Aggy","Baby mole","Baron","Bran","Beef","Butch","Callisto cub",
    "Dom","Gull","Hellpuppy","Huberte","Ikkle hydra","Jal-nib-rek","Kalphite princess",
    "Lil' Zik","Lil'viathan","Little nightmare","Maggot marquess","Moxi","Muphin",
    "Nexling","Nid","Noon","Olmlet","Orion","Pet chaos elemental","Pet dagannoth prime",
    "Pet dagannoth rex","Pet dagannoth supreme","Pet dark core","Pet general graardor",
    "Pet k'ril tsutsaroth","Pet kraken","Pet kree'arra","Pet smoke devil","Pet snakeling",
    "Pet zilyana","Phoenix","Prince black dragon","Scorpia's offspring","Scurry",
    "Skotos","Smolcano","Smol heredit","Sraracha","Tiny tempor","Tumeken's guardian",
    "Tzrek-jad","Venenatis spiderling","Vet'ion jr.","Vorki","Wisp","Yami","Youngllef",
)
SKILLING_PETS=("Baby chinchompa","Beaver","Giant squirrel","Herbi","Heron","Rift guardian",
               "Rock golem","Rocky","Soup","Tangleroot")
def pet_key(name):
    if not isinstance(name,str):
        raise ValueError("Named pet required")
    return "pet:"+" ".join(name.casefold().replace("’","'").split())
PETS={pet_key(n):(n,"pvm pet") for n in BOSS_PETS}
PETS.update({pet_key(n):(n,"skilling pet") for n in SKILLING_PETS})
def resolve_pet(key):
    return PETS.get(key) if isinstance(key,str) else None
def pet_points(key):
    item=resolve_pet(key)
    if item is None:
        raise ValueError("Unknown eligible pet")
    return load_draft()["fixed_points"][item[1]]
