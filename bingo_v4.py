"""Novus Bingo 2027 V4 staff-review template. No Discord side effects.
Source: Novus 2027 Bingo Board Reference Sheet V4 and staff layout/bounty images.
Do not publish daily bounty schedule to participants before reveal.
"""
VERSION = "V4"
EVENT_DAYS = 10
# name, short cue, full objective, individual credit, completion award, maximum, sandbox proof units
TILES = [
    ["Crystal Clear","Crystal tool seed","Obtain a crystal tool seed directly from Zalcano.","40 for seed",0,40,1],
    ["Spoils of the Colosseum","2 Colosseum uniques","Obtain two qualifying Fortis Colosseum rewards: Echo crystal, Sunfire fanatic armour or Tonalztics of ralos. Duplicates allowed; exact eligible list to confirm with staff.","15 per qualifying unique (2)",10,40,2],
    ["The Voidwaker Hunt","Blade + hilt + gem","Obtain all three distinct Voidwaker components from qualifying Wilderness bosses; singles and multi variants qualify.","10 per distinct component (3)",10,40,3],
    ["Lord of the Rings","4 classic DK rings","Berserker, warrior, archers and seers rings; all four distinct items.","6 per distinct ring (4)",6,30,4],
    ["The King's Ransom","Fang OR kisten","Obtain either Elder venator fang or Crimson kisten from Maggot King. No skill alternative.","40 for either qualifying drop",0,40,1],
    ["God Wars Collection I","Bandos OR Armadyl set","Bandos chestplate, tassets and boots OR Armadyl helmet, chestplate and chainskirt. Partial credit within one collection only; no mixing or stacking both paths. Hilts excluded.","10 per distinct matching piece (3)",10,40,3],
    ["God Wars Collection II","Saradomin OR Zamorak set","Saradomin sword, Armadyl crossbow and Saradomin's light OR Zamorakian spear, Steam battlestaff and Staff of the dead. Partial credit within one collection only; no mixing or stacking both paths. Hilts excluded.","10 per distinct matching item (3)",10,40,3],
    ["Oathbound","2 distinct Oathplate pieces","Two distinct Oathplate armour pieces. Natural Yama drops or armour from forgotten lockboxes earned during the event; contract-sourced armour excluded.","20 per distinct piece (2)",10,50,2],
    ["Hook, Line & Sinker","Broken dragon hook","Obtain broken dragon hook from great white shark fishing; eligible bounty/task boosts allowed.","20 for hook",0,20,1],
    ["Pondering the Orb, Jerry.","Orb from each DT2 boss","One Awakener's orb from each of Vardorvis, Duke Sucellus, Leviathan and Whisperer. No duplicate credit from same boss.","6 per boss represented (4)",6,30,4],
    ["Muspah's Revenge","3 Venator shards","Three Venator shard drops from Phantom Muspah; any teammates.","10 per shard (3)",10,40,3],
    ["Tormented Greenlog","Synapse + burning claw","One Tormented synapse and one Burning claw; duplicates do not count.","15 per distinct item (2)",10,40,2],
    ["Olm's Treasure","4 distinct CoX purples","Four distinct CoX purple types: maximum one Dexterous and one Arcane prayer scroll; at least two distinct non-scroll items. Normal and CM qualify. Effective raid scale cannot exceed registered team size (provisional).","10 per distinct purple (4)",10,50,4],
    ["Full Moon","Full matching Moons set","Complete one full matching Blood, Blue or Eclipse Moon equipment set: headwear, body, legs and weapon. Partial credit per distinct matching piece; no mixing or stacking across sets. Full completion requires all four.","8 per distinct matching piece (4)",8,40,4],
    ["Purple Rain","1 purple from each raid","One qualifying purple from each of CoX, ToB, ToA and TFA. Raid qualification standards to confirm; eligible drops may overlap.","10 per raid represented (4)",10,50,4],
    ["Delving for Treasure","2 distinct Doom uniques","Two distinct of Mokhaiotl cloth, Eye of Ayak, Avernic treads; no minimum delve required.","20 per distinct unique (2)",10,50,2],
    ["Ancient Treasury","2 Nex equipment drops","Two Nex equipment uniques: Torva full helm, platebody, platelegs, Zaryte vambraces, Nihil horn, Ancient hilt. Duplicates allowed. Nihil shards/pet excluded.","20 per unique (2)",10,50,2],
    ["Fire and Ice","Both Titan crowns","Fire element staff crown from Branda and Ice element staff crown from Eldric; one of each.","12 per distinct crown (2)",6,30,2],
    ["Serpentine Collection","3 distinct Zulrah uniques","Tanzanite fang, Magic fang, Serpentine visage. Onyx, mutagens, jars and pet excluded.","10 per distinct unique (3)",10,40,3],
    ["Ancient Treasures","2 distinct DT2 major drops","Two distinct of Ultor, Magus, Venator, Bellator vestiges or Executioner's axe head, Eye of the Duke, Leviathan's lure, Siren's staff. Same boss allowed if different items.","20 per distinct major drop (2)",10,50,2],
    ["Sweet Dreams","2 equipment drops OR 1 orb","Two armour/weapon drops (Inquisitor's helm, hauberk, plateskirt, mace or Nightmare staff), duplicates allowed; OR any Harmonised, Eldritch or Volatile orb. Nightmare or Phosani. Score either path, capped at 50.","20 per equipment drop (2); OR 50 for any orb","10 (equipment path only)",50,2],
    ["The True King of God Wars","3 shards + any hilt","All three different Godsword shards and any hilt (Bandos, Armadyl, Saradomin, Zamorak or Ancient). Physical assembly not required.","5 per shard (3), 15 for hilt",10,40,4],
    ["Who am I? I'm Justice.","Full Justiciar set","Justiciar faceguard, chestguard and legguards; all three distinct ToB drops.","13 per distinct piece (3)",11,50,3],
    ["Purple Disappointment","5 C-tier purples","Any five Rondaches, Lightbearers or Avernic defender hilts; duplicates permitted, no raid diversity requirement. Prayer scrolls and Osmumten's fang excluded.","6 per qualifying purple (5)",10,40,5],
    ["The Dog's Drip","3 Cerberus crystals","Primordial, Eternal and Pegasian crystals from Cerberus. No duplicate credit; Smouldering stone excluded.","10 per distinct crystal (3)",10,40,3],
    ["Hydra's Treasure","3 Brimstone ring components","Hydra's eye, fang and heart from regular hydras or Alchemical Hydra. Physical assembly not required.","8 per distinct component (3)",6,30,3],
    ["Something Noxious","3 Noxious halberd components","Noxious point, blade and pommel from Araxxor. Physical assembly not required.","10 per distinct component (3)",10,40,3],
    ["Unsired Desires","2 Unsired drops","Two Unsired drops from Abyssal Sire; redemption rewards do not matter.","12 per Unsired (2)",6,30,2],
    ["Between a Rock and a Hard Place","2 distinct Guardian uniques","Any two distinct of Granite hammer, Granite ring, Granite gloves or Black tourmaline core from Grotesque Guardians.","12 per distinct unique (2)",6,30,2],
    ["Gauntlet Gearing","Enhanced + 2 armour seeds","One enhanced crystal weapon seed and two crystal armour seeds from normal or Corrupted Gauntlet. Regular weapon seed excluded.","25 enhanced seed; 7 per armour seed (2)",11,50,3],
    ["Graveyard Shift","Full matching Barrows set","All four pieces of any one Barrows brother (headwear, body, legs, weapon). Partial credit within one matching collection; no mixing or stacking across brothers.","6 per distinct matching piece (4)",6,30,4],
    ["Corporate Miracle","Any Corp sigil","Any Spectral, Arcane or Elysian sigil from Corporeal Beast. No shield or elixir credit.","60 for any sigil",0,60,1],
    ["Fit for a Pharaoh","Full Masori set","Masori mask, body and chaps; all three distinct ToA drops.","13 per distinct piece (3)",11,50,3],
    ["Huey Lewis and the Loot","Wand + tome + 3 hides","Dragon hunter wand, Tome of earth and three Hueycoatl hides. Partial credit per objective; verify actual hide quantity/drop mechanics.","15 wand; 10 tome; 5 for 3 hides",10,40,3],
    ["The Archivist's Collection","3 distinct TFA purples","Three distinct TFA purple equipment types; Rondaches qualify, duplicates/pets/ordinary loot excluded.","13 per distinct purple (3)",11,50,3],
    ["Ancient Fashion","Full Virtus set","Virtus mask, robe top and robe bottom; all three distinct, from any DT2 boss.","13 per distinct piece (3)",11,50,3],
]
BOARD_ORDER = [7,32,20,30,10,31,19,26,33,15,18,21,36,22,9,35,17,25,27,34,16,12,5,24,3,8,6,1,28,13,14,4,11,29,23,2]
BOUNTIES = [
    ["The Pharaoh's Challenge","Complete a six-man 450+ ToA raid.","Bassically a Unique","Obtain Bass from Phosani's Nightmare."],
    ["Fractured Perfection","One full deathless TFA raid; at least four teammates.","Chaos Theory","Dragon 2h sword from Chaos Elemental."],
    ["Titan Slayers","Three teammates each satisfy Perfect Royal Titans CA conditions.","Axe Me Anything","Dragon axe from any Dagannoth King."],
    ["Race Against Zuk","Two teammates each complete a sub-90 Inferno.","The Queen's Wardrobe","Dragon chainbody from Kalphite Queen."],
    ["Both Sides of the Archive","One full left-route and one full right-route TFA raid.","Monkey Business","Zenyte shard from Demonic Gorilla."],
    ["Queen's Gambit","Two teammates each finish KQ with Vengeance.","Caught in the Web","Sarachnis cudgel from Sarachnis."],
    ["Featherweight Champions","Three Hueycoatl kills under 2:30; small-team standard.","M'Lady","Fedora from Crazy Archaeologist."],
    ["The Black Dragon Hunt","75 KBD KC with at least three teammates contributing.","Never Skip Leg Day","Any two of granite legs, dragon platelegs, or dragon plateskirt from Skeletal Wyverns."],
    ["Rapid Succession","Three teammates each kill all three DKs within nine seconds.","Dragon's Arsenal","Dragon longsword and Dragon battleaxe from Vorkath."],
    ["Someone Call for an Exterminator?","25 KC each at Giant Mole, Scurrius, and KQ.","Scorpia's Sting","Odium shard 3 or Malediction shard 3 from Scorpia."],
]
BOUNTY_POINTS = 12
BOUNTY_RULE = "Two revealed simultaneously each day; first qualifying team wins; 24-hour expiry; no partial credit."
BONUSES = [
    ["Megarare Jackpot","25 per distinct Twisted bow, Scythe of Vitur, Tumeken's shadow or Obligator; max two distinct, duplicates earn nothing.",50],
    ["Novus Menagerie","15 per distinct eligible pet per team; duplicate pets and metamorphoses earn nothing. Pet sacrifices/redemptions must use event-earned items. Pets do not advance main tiles.",570],
    ["Novus Milestone","12 completed main tiles: +10; 18: +15; 24: +30 (55 cumulative). Only fully completed main tiles count.",55],
    ["Roclave's Hell","10 points per 10 BA High Gambles across registered teammates; +10 completion at 40 gambles. Pet Penance Queen eligible for Menagerie.",50],
]
ELIGIBLE_PETS = ["Olmlet","Lil' zik","Tumeken's guardian","Orion","Callisto cub","Venenatis spiderling","Vet'ion jr.","Pet general graardor","Pet kree'arra","Pet zilyana","Pet k'ril tsutsaroth","Nexling","Butch","Baron","Lil'viathan","Wisp","Pet dagannoth rex","Pet dagannoth prime","Pet dagannoth supreme","Little nightmare","Yami","Muphin","Youngllef","Dom","Maggot marquess","Pet snakeling","Bran / Ric (one pet)","Smolcano","Pet Penance Queen","Soup","Hellpuppy","Ikkle Hydra","Nid","Abyssal orphan","Noon","Pet dark core","Huberte","Smol Heredit"]
SCORING_RULE = "All drops must be earned during Bingo by registered teammates. Award individual milestones once per eligible occurrence and the completion award once. No cross-set stacking. Eligible drops may advance different objectives."
STAFF_REVIEW = "Exact Colosseum reward eligibility, raid qualification and scale, pet names/eligibility, and Hueycoatl hide mechanics require staff confirmation."
BOARD_MAX = sum(t[5] for t in TILES)
BONUS_MAX = sum(b[2] for b in BONUSES)
BOUNTY_MAX = len(BOUNTIES) * 2 * BOUNTY_POINTS
TOTAL_MAX = BOARD_MAX + BONUS_MAX + BOUNTY_MAX
assert len(TILES) == 36 and sorted(BOARD_ORDER) == list(range(1, 37))
assert len(BOUNTIES) == 10 and len(ELIGIBLE_PETS) == 38
assert (BOARD_MAX, BOUNTY_MAX, BONUS_MAX, TOTAL_MAX) == (1490, 240, 725, 2455)
