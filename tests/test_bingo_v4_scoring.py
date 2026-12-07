import unittest
from datetime import datetime, timedelta, timezone
from bingo_v4 import TILES, BOARD_ORDER, BOARD_MAX, BONUS_MAX, BOUNTY_MAX, TOTAL_MAX, ELIGIBLE_PETS, BOUNTIES, EVENT_DAYS
from bingo_v4_scoring import PATHS, tile_score, parse_claim, bonus_scores, board_snapshot, bounty_winners

def score(tile, *notes):
    return tile_score(tile, [parse_claim(tile,n) for n in notes])

class V4ScoringTests(unittest.TestCase):
    def test_reference_totals_and_layout(self):
        self.assertEqual((BOARD_MAX,BOUNTY_MAX,BONUS_MAX,TOTAL_MAX),(1490,240,725,2455))
        self.assertEqual([sum(TILES[k-1][5] for k in BOARD_ORDER[i:i+6]) for i in range(0,36,6)],[260,250,250,250,250,230])
        self.assertEqual([sum(TILES[BOARD_ORDER[i]-1][5] for i in range(col,36,6)) for col in range(6)],[250,250,250,260,230,250])
        self.assertEqual(len(ELIGIBLE_PETS),38)
        self.assertEqual(EVENT_DAYS,10)
        if BOUNTIES:self.assertEqual(len(BOUNTIES),10)

    def test_all_36_maximums_and_each_path(self):
        for tile,paths in PATHS.items():
            for groups,bonus in paths:
                if tile==35:continue
                evidence=[]
                for names,points,limit,distinct,minimum in groups:
                    if distinct:evidence.extend((name,1) for name in names[:limit])
                    else:evidence.extend((names[0],minimum) for _ in range(limit))
                with self.subTest(tile=tile,groups=groups):
                    self.assertEqual(tile_score(tile,evidence)[:2],(TILES[tile-1][5],True))
        self.assertEqual(score(35,"TFA purple: staff verified type A","TFA purple: staff verified type B","Rondache")[:2],(50,True))

    def test_duplicate_policies(self):
        self.assertEqual(score(3,"Voidwaker blade","Voidwaker blade")[0],10)
        self.assertEqual(score(11,"Venator shard","Venator shard")[0],20)
        self.assertEqual(score(17,"Nihil horn","Nihil horn")[:2],(50,True))
        self.assertEqual(score(24,*["Lightbearer"]*5)[:2],(40,True))
        with self.assertRaises(ValueError):score(24,"Osmumten's fang")

    def test_distinct_raid_and_boss(self):
        self.assertEqual(score(10,"Awakener's orb | Vardorvis","Awakener's orb | Vardorvis")[0],6)
        self.assertEqual(score(13,"Dexterous prayer scroll","Arcane prayer scroll","Dexterous prayer scroll","Twisted bow")[0],30)
        self.assertEqual(score(15,"CoX purple | Twisted bow","CoX purple | Ancestral hat")[0],10)
        self.assertEqual(score(35,"Rondache","TFA purple: Rondache")[0],13)

    def test_alternative_collections_never_stack(self):
        self.assertEqual(score(6,"Bandos boots","Armadyl helmet")[0],10)
        self.assertEqual(score(6,"Bandos boots","Armadyl helmet","Armadyl chestplate","Armadyl chainskirt")[:2],(40,True))
        self.assertEqual(score(14,"Blood moon helm","Blue moon spear")[0],8)
        self.assertEqual(score(31,"Ahrim's hood","Dharok's helm")[0],6)
        self.assertEqual(score(21,"Nightmare staff")[0],20)
        self.assertEqual(score(21,"Nightmare staff","Harmonised orb")[:2],(50,True))

    def test_weighted_milestones(self):
        self.assertEqual(score(22,"Ancient hilt","Bandos hilt","Godsword shard 1")[0],20)
        self.assertEqual(score(22,"Ancient hilt","Godsword shard 1","Godsword shard 2","Godsword shard 3")[:2],(40,True))
        self.assertEqual(score(30,"Enhanced crystal weapon seed")[0],25)
        self.assertEqual(score(30,"Enhanced crystal weapon seed","Crystal armour seed")[0],32)
        self.assertEqual(score(30,"Enhanced crystal weapon seed","Crystal armour seed","Crystal armour seed")[:2],(50,True))
        self.assertEqual(score(34,"Hueycoatl hide x2")[0],0)
        self.assertEqual(score(34,"Hueycoatl hide x2","Hueycoatl hide")[0],5)
        self.assertEqual(score(34,"Hueycoatl hide x3","Dragon hunter wand","Tome of earth")[:2],(40,True))

    def test_contributions_reconcile(self):
        rows=[dict(id=i+1,tile=3,member=i+1,status="approved",note=n) for i,n in enumerate(["Voidwaker blade","Voidwaker blade","Voidwaker gem","Voidwaker hilt"])]
        rows.append(dict(id=5,tile=32,member=1,status="pending",note="Elysian sigil"))
        scores,contributors=board_snapshot(rows)
        self.assertEqual(sum(x[0] for x in scores.values()),40)
        self.assertEqual(sum(contributors.values()),40)
        self.assertEqual(dict(contributors),{1:10,2:0,3:10,4:20})

    def test_bonus_caps_and_thresholds(self):
        for n,p in [(11,0),(12,10),(17,10),(18,25),(23,25),(24,55),(36,55)]:
            self.assertEqual(bonus_scores(n)["Novus Milestone"],p)
        for n,p in [(9,0),(10,10),(20,20),(30,30),(39,30),(40,50),(100,50)]:
            self.assertEqual(bonus_scores(0,gambles=n)["Roclave's Hell"],p)
        b=bonus_scores(36,["Twisted bow","Twisted bow","Scythe of Vitur","Obligator"],ELIGIBLE_PETS,40,20)
        self.assertEqual(sum(b.values()),965)
        self.assertEqual(bonus_scores(0,pets=["Bran","Ric"])["Novus Menagerie"],15)

    def test_bounty_first_qualifying_team_and_expiry(self):
        start=datetime(2027,1,1,tzinfo=timezone.utc)
        def entry(id,team,hours,verified=True,day=1,kind="loot"):
            return dict(proof_id=id,team=team,completed_at=start+timedelta(hours=hours),verified=verified,day=day,kind=kind)
        e=[entry(1,"wrong",-1),entry(2,"unverified",1,False),entry(3,"B",3),entry(4,"A",2),entry(5,"expired",24,kind="challenge"),entry(6,"B",25,day=2)]
        self.assertEqual(bounty_winners(start,e),{(1,"loot"):"A",(2,"loot"):"B"})

if __name__=="__main__":
    unittest.main()
