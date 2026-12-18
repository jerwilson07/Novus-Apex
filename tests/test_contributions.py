import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from contributions_policy import (
    GUILD_ID, DROPS_CHANNEL_ID, DropEnvelope, DropCandidate,
    VerifiedIdentity, Award, month_bounds,
)
from contributions_store import ContributionsStore

NOW=datetime(2026,12,10,19,tzinfo=timezone.utc)
START=NOW-timedelta(days=1)
WEBHOOK=123456789012345678
MEMBER=223456789012345678
ENV=DropEnvelope(GUILD_ID,DROPS_CHANNEL_ID,WEBHOOK,323456789012345678,NOW)
DROP=DropCandidate("Vecs",123,1,"drops","fixture-1")
IDENTITY=VerifiedIdentity(MEMBER,456,True)

class FixtureScore:
    # Test-only values, not a proposed production schedule.
    def evaluate(self,candidate):
        return Award(10,"fixture-v1")

class ContributionsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"contributions.sqlite3"
        self.store=ContributionsStore(self.path)

    def observe(self, envelope=ENV, candidate=DROP, identity=IDENTITY, **kwargs):
        return self.store.observe(envelope,candidate,identity,
            allowed_webhooks={WEBHOOK},start_at=START,**kwargs)

    def test_trusted_source_only(self):
        for changed in (replace(ENV,webhook_id=None),replace(ENV,webhook_id=WEBHOOK+1),
                        replace(ENV,channel_id=1),replace(ENV,guild_id=1),
                        replace(ENV,created_at=START-timedelta(seconds=1))):
            self.assertEqual(self.observe(changed),"ignored")
        self.assertEqual(self.observe(),"observed")

    def test_default_zero_points(self):
        self.assertEqual(self.observe(scoring=FixtureScore()),"observed")
        self.assertEqual(self.store.profile(MEMBER),{"points":0,"categories":{}})

    def test_unknown_and_departed_member(self):
        self.assertEqual(self.observe(identity=None,award_enabled=True,scoring=FixtureScore()),"unresolved")
        self.assertEqual(self.observe(candidate=replace(DROP,event_key="fixture-2"),
            identity=replace(IDENTITY,active_member=False),award_enabled=True,scoring=FixtureScore()),"unresolved")
        self.assertEqual(self.store.profile(MEMBER)["points"],0)

    def test_duplicate_and_persistence(self):
        self.assertEqual(self.observe(award_enabled=True,scoring=FixtureScore()),"awarded")
        self.store=ContributionsStore(self.path)
        self.assertEqual(self.observe(replace(ENV,message_id=ENV.message_id+1),
            award_enabled=True,scoring=FixtureScore()),"duplicate")
        self.assertEqual(self.store.profile(MEMBER)["points"],10)

    def test_concurrent_award(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda _:self.observe(award_enabled=True,scoring=FixtureScore()),range(8)))
        self.assertEqual(results.count("awarded"),1)
        self.assertEqual(self.store.profile(MEMBER)["points"],10)

    def test_monthly_and_active_standings(self):
        self.observe(award_enabled=True,scoring=FixtureScore())
        self.observe(candidate=replace(DROP,event_key="fixture-2",category="pets"),
            identity=replace(IDENTITY,discord_id=MEMBER+1,wom_id=457),
            award_enabled=True,scoring=FixtureScore())
        self.assertEqual([r["rank"] for r in self.store.standings({MEMBER,MEMBER+1},now=NOW)],[1,1])
        self.assertEqual(len(self.store.standings({MEMBER})),1)
        self.assertEqual(self.store.profile(MEMBER,now=NOW)["points"],10)
        self.assertEqual(self.store.profile(MEMBER,now=NOW+timedelta(days=31))["points"],0)
        self.assertEqual(self.store.profile(MEMBER)["points"],10)

    def test_eastern_month_boundary(self):
        start,end=month_bounds(datetime(2026,12,1,3,tzinfo=timezone.utc))
        self.assertTrue(start.startswith("2026-11-01T04:00"))
        self.assertTrue(end.startswith("2026-12-01T05:00"))

    def test_invalid_evidence(self):
        with self.assertRaises(ValueError):
            replace(DROP,quantity=0)
        with self.assertRaises(ValueError):
            replace(DROP,event_key="")
        with self.assertRaises(ValueError):
            Award(0,"fixture")


class DinkPreviewTests(unittest.TestCase):
    def embed(self):
        # Reconstructed from the visible screenshot, not actual Discord JSON.
        return {
            "title":"Loot Drop","author":{"name":"DataSlob"},
            "description":"DataSlob has looted:\n\n1 x [Venator shard](https://example.invalid/item) (13.6M)\nFrom: [Phantom Muspah](https://example.invalid/boss)",
            "fields":[{"name":"Kill Count","value":"527"},{"name":"Total Value","value":"13.6M gp"},{"name":"Item Rarity","value":"1 in 100.0 (1%)"}],
        }

    def test_visible_single_drop(self):
        from contributions_dink_preview import parse_loot_embed
        result=parse_loot_embed(self.embed())
        self.assertIsNotNone(result)
        self.assertEqual((result.rsn,result.item_name,result.quantity,result.source,result.kill_count,result.displayed_total_value_gp),
                         ("dataslob","Venator shard",1,"Phantom Muspah",527,13600000))

    def test_ambiguous_shapes_ignored(self):
        from contributions_dink_preview import parse_loot_embed
        for change in ("mismatch","missing_kc","multi_item","invalid_value","other_type"):
            embed=self.embed()
            if change=="mismatch":
                embed["author"]["name"]="Other"
            elif change=="missing_kc":
                embed["fields"].pop(0)
            elif change=="multi_item":
                embed["description"]=embed["description"].replace("From:","2 x Other (10M)\nFrom:")
            elif change=="invalid_value":
                embed["fields"][1]["value"]="unknown"
            else:
                embed["title"]="Pet"
            self.assertIsNone(parse_loot_embed(embed),change)


class RankGateTests(unittest.TestCase):
    def gates(self):
        from contributions_rank_policy import Gate,RANKS
        # Synthetic fixture only; these are not Novus tenure or point thresholds.
        return [Gate(rank,i*10,i*100) for i,rank in enumerate(RANKS)]

    def test_both_gates_required(self):
        from contributions_rank_policy import evaluate
        for days,points in ((5,1000),(100,50)):
            result=evaluate("squire",days,points,self.gates(),verified_active=True)
            self.assertIsNone(result["promotion"])
        self.assertEqual(evaluate("squire",20,200,self.gates(),verified_active=True)["promotion"],"inquisitor")

    def test_no_demotions_or_missing_data(self):
        from contributions_rank_policy import evaluate
        self.assertIsNone(evaluate("paladin",0,0,self.gates(),verified_active=True)["promotion"])
        self.assertEqual(evaluate("squire",100,None,self.gates(),verified_active=True)["status"],"unavailable")
        self.assertEqual(evaluate("squire",100,1000,verified_active=True)["status"],"unavailable")
        self.assertEqual(evaluate("squire",100,1000,self.gates(),verified_active=False)["status"],"unavailable")

    def test_next_rank_progress(self):
        from contributions_rank_policy import evaluate
        result=evaluate("duellist",15,150,self.gates(),verified_active=True)
        self.assertEqual(result["next"],{"rank":"inquisitor","days_remaining":5,"points_remaining":50})

    def test_invalid_policy(self):
        from contributions_rank_policy import evaluate,Gate
        gates=self.gates()
        gates[0]=Gate("squire",0,1)
        with self.assertRaises(ValueError):
            evaluate("squire",100,1000,gates,verified_active=True)


class WikiValuationTests(unittest.TestCase):
    def quote(self):
        from contributions_valuation import quote_from_latest
        return quote_from_latest({"data":{"123":{"high":14000000,"low":13200000,"highTime":1000,"lowTime":990}}},123,1010)

    def test_quote_and_floor(self):
        from contributions_valuation import CatalogueEntry,value_entry
        quote=self.quote()
        self.assertEqual(quote.gp,13600000)
        self.assertEqual(value_entry(CatalogueEntry(123,"fixture"),quote),13600000)
        self.assertEqual(value_entry(CatalogueEntry(123,"fixture",minimum_gp=20000000),quote),20000000)
        self.assertIsNone(value_entry(CatalogueEntry(123,"fixture",minimum_gp=20000000),None))

    def test_component_and_fixed(self):
        from contributions_valuation import CatalogueEntry,value_entry
        from fractions import Fraction
        self.assertEqual(value_entry(CatalogueEntry(124,"fixture",completed_item_id=123,component_share=Fraction(1,4)),self.quote()),3400000)
        self.assertIsNone(value_entry(CatalogueEntry(125,"fixture",fixed_points=10),self.quote()))

    def test_stale_missing_and_future_quotes(self):
        from contributions_valuation import quote_from_latest
        for high,ht in ((None,1000),(100,100),(100,2000)):
            payload={"data":{"123":{"high":high,"low":100,"highTime":ht,"lowTime":990}}}
            self.assertIsNone(quote_from_latest(payload,123,1010,max_age_seconds=100))


class RankingSystemTests(unittest.TestCase):
    def test_draft_stays_disabled(self):
        from contributions_ranking_preview import load_draft,preview_rank
        c=load_draft()
        self.assertFalse(c["approved"])
        self.assertFalse(any(c["activation"].values()))
        self.assertEqual(preview_rank("paladin",12,99999,verified_active=True)["status"],"eligible_preview")
        self.assertEqual(preview_rank("paragon",3,99999,verified_active=True,achievement_verified=True)["status"],"review_required")
        self.assertIn("radiant oathplate",c["fixed_points"])
        self.assertIn("obligator",c["megarares"])

    def test_team_allocation_and_cap(self):
        from contributions_ranking_preview import Participant,preview_drop
        from contributions_valuation import CatalogueEntry,Quote
        team=[Participant("Vecs",IDENTITY),Participant("Member2",VerifiedIdentity(MEMBER+1,457,True)),Participant("Guest",None,True)]
        entry=CatalogueEntry(123,"fixture")
        quote=Quote(123,300000000,1000,1000)
        result=preview_drop(entry,quote,1,"Vecs",team,verified_party=True)
        self.assertEqual(result["awards"],{MEMBER:150,MEMBER+1:150})
        self.assertEqual(result["point_pool"],300)
        result=preview_drop(entry,Quote(123,1200000000,1000,1000),1,"Vecs",team,verified_party=True)
        self.assertEqual(result["awards"],{MEMBER:250,MEMBER+1:250})
        self.assertEqual(result["point_pool"],1200)
        self.assertEqual(preview_drop(entry,quote,1,"Vecs",team)["status"],"needs_review")
        self.assertEqual(preview_drop(entry,quote,1,"Vecs",team+[Participant("Unknown",None)],verified_party=True)["status"],"needs_review")

    def test_individual_drop_cap_and_rounding(self):
        from contributions_ranking_preview import Participant,preview_drop
        from contributions_valuation import CatalogueEntry,Quote
        entry=CatalogueEntry(123,"fixture")
        quote=Quote(123,1500000000,1000,1000)
        for count in range(1,7):
            team=[Participant(f"Player{i}",VerifiedIdentity(MEMBER+i,456+i,True)) for i in range(count)]
            result=preview_drop(entry,quote,1,"Player0",team,verified_party=True)
            self.assertEqual(result["point_pool"],1500)
            self.assertEqual(sum(result["awards"].values()),250*count)
            self.assertLessEqual(max(result["awards"].values())-min(result["awards"].values()),1)
            self.assertEqual(result,preview_drop(entry,quote,1,"Player0",list(reversed(team)),verified_party=True))
        result=preview_drop(entry,Quote(123,100000000,1000,1000),1,"Player0",team[:2],verified_party=True)
        self.assertEqual(result["awards"],{MEMBER:50,MEMBER+1:50})

    def test_floor_rounding_and_individual_reward(self):
        from contributions_ranking_preview import Participant,preview_drop
        from contributions_valuation import CatalogueEntry,Quote
        team=[Participant("Vecs",IDENTITY),Participant("Member2",VerifiedIdentity(MEMBER+1,457,True))]
        result=preview_drop(CatalogueEntry(123,"fixture",minimum_gp=15000000),Quote(123,1000000,1000,1000),1,"Vecs",team,verified_party=True)
        self.assertEqual(result["awards"],{MEMBER:8,MEMBER+1:8})
        self.assertEqual(preview_drop(CatalogueEntry(123,"fixture",fixed_points=100),None,1,"Vecs",team,verified_party=True)["awards"],{MEMBER:100})
        self.assertEqual(preview_drop(CatalogueEntry(123,"fixture"),Quote(123,2000000,1000,1000),1,"Vecs",team,verified_party=True)["awards"],{MEMBER:1,MEMBER+1:1})

    def test_prestige_requires_review(self):
        from contributions_ranking_preview import load_draft,preview_rank
        c=load_draft()
        evidence={"ca_tier":"grandmaster","raid_kc":dict.fromkeys(("cox_cm","tob_hm","toa_expert","tfa"),100)}
        self.assertEqual(preview_rank("paladin",12,5000,verified_active=True,config=c)["status"],"eligible_preview")
        self.assertEqual(preview_rank("templar",18,8000,verified_active=True,config=c,**evidence)["status"],"review_required")
        self.assertEqual(preview_rank("ascendant",24,20000,verified_active=True,config=c,**evidence)["approval"],"staff")
        self.assertEqual(preview_rank("templar",18,8000,verified_active=True,config=c,**evidence)["approval"],"staff")
        self.assertEqual(preview_rank("sovereign",24,12000,verified_active=True,config=c,**evidence)["approval"],"staff")
        self.assertEqual(preview_rank("sovereign",24,12000,verified_active=True,config=c,**evidence)["status"],"review_required")
        self.assertEqual(preview_rank("ascendant",24,20000,verified_active=True,config=c,**evidence)["status"],"review_required")
        self.assertEqual(preview_rank("paragon",3,3500,verified_active=True,config=c)["status"],"not_eligible")
        self.assertEqual(preview_rank("paragon",3,3500,verified_active=True,achievement_verified=True,config=c)["status"],"review_required")
        self.assertEqual(preview_rank("templar",17,8000,verified_active=True,config=c,**evidence)["status"],"not_eligible")
        self.assertEqual(preview_rank("templar",18,7999,verified_active=True,config=c,**evidence)["status"],"not_eligible")

    def test_membership_thresholds_require_both_gates(self):
        from contributions_ranking_preview import load_draft,preview_rank
        c=load_draft()
        expected=[("squire",0,0),("duellist",1,300),("inquisitor",3,1000),
                  ("expert",6,2000),("knight",9,3500),("paladin",12,5000),
                  ("templar",18,8000),("sovereign",24,12000),("ascendant",24,20000)]
        self.assertEqual([(g["rank"],g["months"],g["points"]) for g in c["rank_gates"]],expected)
        for rank,months,points in expected[1:]:
            status="review_required" if rank in ("templar","sovereign","ascendant") else "eligible_preview"
            evidence={"ca_tier":"grandmaster","raid_kc":dict.fromkeys(("cox_cm","tob_hm","toa_expert","tfa"),100)}
            self.assertEqual(preview_rank(rank,months,points,verified_active=True,**evidence)["status"],status)
            self.assertEqual(preview_rank(rank,months-1,points,verified_active=True)["status"],"not_eligible")
            self.assertEqual(preview_rank(rank,months,points-1,verified_active=True)["status"],"not_eligible")
            self.assertEqual(preview_rank(rank,months,points,verified_active=False)["status"],"pending_policy_or_evidence")

    def test_skill_rank_thresholds_require_all_three_gates(self):
        from contributions_ranking_preview import load_draft,preview_rank
        c=load_draft()
        expected=[("challenger",3,1000,"diary_4"),("vanguard",3,2000,"diary_7"),
                  ("paragon",3,3500,"diary_10"),("master",3,2000,"master_ca"),
                  ("grandmaster",3,3500,"grandmaster_ca")]
        self.assertEqual([(g["rank"],g["months"],g["points"],g["achievement"]) for g in c["skill_gates"]],expected)
        for rank,months,points,achievement in expected:
            with self.subTest(rank=rank):
                self.assertEqual(preview_rank(rank,months,points,verified_active=True,achievement_verified=True)["status"],"review_required")
                self.assertEqual(preview_rank(rank,months-1,points,verified_active=True,achievement_verified=True)["status"],"not_eligible")
                self.assertEqual(preview_rank(rank,months,points-1,verified_active=True,achievement_verified=True)["status"],"not_eligible")
                self.assertEqual(preview_rank(rank,months,points,verified_active=True,achievement_verified=False)["status"],"not_eligible")
                self.assertEqual(preview_rank(rank,months,points,verified_active=False,achievement_verified=True)["status"],"pending_policy_or_evidence")

    def test_prestige_requires_ca_and_each_raid_independently(self):
        from contributions_ranking_preview import load_draft,preview_rank
        c=load_draft()
        raids=("cox_cm","tob_hm","toa_expert","tfa")
        for rank,months,points,tier,kc in (
            ("templar",18,8000,"master",25),
            ("sovereign",24,12000,"master",50),
            ("ascendant",24,20000,"grandmaster",100),
        ):
            with self.subTest(rank=rank):
                gate=next(g for g in c["rank_gates"] if g["rank"]==rank)
                self.assertEqual(gate["minimum_ca_tier"],tier)
                self.assertEqual(gate["minimum_raid_kc"],dict.fromkeys(raids,kc))
                valid=dict.fromkeys(raids,kc)
                def check(ca=tier,counts=valid):
                    return preview_rank(rank,months,points,verified_active=True,ca_tier=ca,raid_kc=counts)
                self.assertEqual(check()["status"],"review_required")
                self.assertEqual(check("grandmaster")["status"],"review_required")
                self.assertEqual(check("elite")["status"],"not_eligible")
                self.assertEqual(check(None)["status"],"pending_policy_or_evidence")
                for raid in raids:
                    short=dict.fromkeys(raids,kc*10)
                    short[raid]=kc-1
                    result=check(counts=short)
                    self.assertEqual(result["status"],"not_eligible")
                    self.assertEqual(result["raid_kc_remaining"][raid],1)
                    missing=dict(valid)
                    del missing[raid]
                    self.assertEqual(check(counts=missing)["status"],"pending_policy_or_evidence")
                    self.assertEqual(check(counts={**valid,raid:True})["status"],"pending_policy_or_evidence")
                if rank=="ascendant":
                    self.assertEqual(check("master")["status"],"not_eligible")

    def test_fixed_community_rewards(self):
        from contributions_ranking_preview import load_draft,preview_community_reward
        c=load_draft()
        self.assertIs(c["community"]["winner_stacks"],False)
        self.assertEqual(c["community"]["server_boost_cap_per_member_month"],50)
        valid={"verified_active":True,"verified_evidence":True}
        expected={"standard_event_attendance":20,"geotw_attendance":20,"event_host":30,
                  "learner_raid_teacher":25,"successful_recruitment":50,"member_of_month":50,
                  "server_boost":50}
        for activity,points in expected.items():
            self.assertEqual(preview_community_reward(activity,**valid)["points"],points)
            self.assertEqual(preview_community_reward(activity,already_awarded=True,**valid)["points"],0)
            self.assertEqual(preview_community_reward(activity,verified_active=True)["status"],"pending_evidence")
        for activity,kind,minimum in (("botw","standard_boss",10),("botw","long_or_wave_boss",10),("rotw","raid",5)):
            self.assertEqual(preview_community_reward(activity,kc_gained=minimum,content_type=kind,**valid)["points"],25)
            self.assertEqual(preview_community_reward(activity,kc_gained=minimum-1,content_type=kind,**valid)["points"],0)
            self.assertEqual(preview_community_reward(activity,kc_gained=minimum,content_type=kind,won=True,**valid)["points"],50)
            self.assertEqual(preview_community_reward(activity,kc_gained=minimum+1,content_type=kind,**valid)["points"],25)
            self.assertEqual(preview_community_reward(activity,kc_gained=1,content_type=kind,won=True,**valid)["points"],50)
            self.assertEqual(preview_community_reward(activity,kc_gained=minimum,content_type=kind,already_awarded=True,**valid)["points"],0)
            self.assertEqual(preview_community_reward(activity,**valid)["status"],"pending_evidence")
            self.assertEqual(preview_community_reward(activity,kc_gained=0,content_type=kind,won=True,**valid)["points"],0)

    def test_kc_is_eligibility_only_not_an_award(self):
        from contributions_ranking_preview import load_draft,preview_community_reward,preview_rank
        c=load_draft()
        self.assertEqual(c["community"]["raid_kc"],0)
        self.assertEqual(c["community"]["boss_kc"],0)
        for activity in ("raid_kc","boss_kc","ehb"):
            with self.assertRaises(ValueError):
                preview_community_reward(activity,verified_active=True,verified_evidence=True,config=c)
        raids=dict.fromkeys(("cox_cm","tob_hm","toa_expert","tfa"),25)
        self.assertEqual(preview_rank("templar",18,8000,verified_active=True,ca_tier="master",raid_kc=raids,config=c)["status"],"review_required")
        raids["cox_cm"]=24
        self.assertEqual(preview_rank("templar",18,8000,verified_active=True,ca_tier="master",raid_kc=raids,config=c)["status"],"not_eligible")

    def test_launch_membership_cap_and_ca_exceptions(self):
        from contributions_ranking_preview import preview_rank_transition
        active={"held_at_launch":True,"verified_active":True}
        for rank in ("squire","duellist","inquisitor"):
            self.assertEqual(preview_rank_transition(rank,**active),{"status":"grandfathered","starting_rank":rank})
        for rank in ("expert","knight","paladin","templar","sovereign","ascendant"):
            self.assertEqual(preview_rank_transition(rank,**active),{"status":"launch_cap","starting_rank":"inquisitor"})
        for rank in ("challenger","vanguard","paragon"):
            self.assertEqual(preview_rank_transition(rank,**active)["status"],"grandfathered")
        for rank,points in (("master",2000),("grandmaster",3500)):
            self.assertEqual(preview_rank_transition(rank,completed_months=3,points=points-1,achievement_verified=True,**active)["status"],"not_eligible")
            self.assertEqual(preview_rank_transition(rank,completed_months=2,points=points,achievement_verified=True,**active)["status"],"not_eligible")
            self.assertEqual(preview_rank_transition(rank,completed_months=3,points=points,achievement_verified=False,**active)["status"],"not_eligible")
            self.assertEqual(preview_rank_transition(rank,completed_months=3,points=points,achievement_verified=True,**active)["status"],"review_required")
            self.assertEqual(preview_rank_transition(rank,**active)["status"],"pending_policy_or_evidence")
        self.assertEqual(preview_rank_transition("inquisitor",held_at_launch=True)["status"],"pending_policy_or_evidence")

    def test_fixed_achievement_transition(self):
        from contributions_ranking_preview import preview_fixed_reward
        valid={"verified_active":True,"verified_evidence":True}
        for item,points in (("blorva",200),("radiant oathplate",200),("master ca",500),("grandmaster ca",1000),("infernal cape",100),("dizana's quiver",100),("fang ornament kit",100)):
            self.assertEqual(preview_fixed_reward(item,historical=True,**valid)["points"],points)
            self.assertEqual(preview_fixed_reward(item,historical=True,prior_item_award=True,**valid)["points"],0)
        for item,points in (("pvm pet",100),("skilling pet",50)):
            self.assertEqual(preview_fixed_reward(item,historical=True,**valid)["points"],0)
            self.assertEqual(preview_fixed_reward(item,prior_item_award=True,**valid)["points"],points)
            self.assertEqual(preview_fixed_reward(item,already_awarded=True,**valid)["points"],0)
        self.assertEqual(preview_fixed_reward("fang ornament kit",prior_item_award=True,**valid)["points"],0)
        self.assertEqual(preview_fixed_reward("master ca",verified_active=True)["points"],0)

    def test_bingo_and_special_event_rewards(self):
        from contributions_ranking_preview import preview_bingo_reward,preview_tournament_reward
        for placement,points in ((None,100),(3,200),(2,300),(1,500)):
            valid={"verified_active":True,"verified_contribution":True,"placement":placement}
            self.assertEqual(preview_bingo_reward(**valid)["points"],points)
            self.assertEqual(preview_bingo_reward(mvp=True,**valid)["points"],points+150)
            self.assertEqual(preview_bingo_reward(already_awarded=True,**valid)["points"],0)
        self.assertEqual(preview_bingo_reward(verified_active=True,placement=1,mvp=True)["points"],0)
        valid={"verified_active":True,"verified_participation":True}
        self.assertEqual(preview_tournament_reward(**valid)["points"],25)
        self.assertEqual(preview_tournament_reward(won=True,**valid)["points"],100)
        self.assertEqual(preview_tournament_reward(won=True,already_awarded=True,**valid)["points"],0)
        self.assertEqual(preview_tournament_reward(verified_active=True,won=True)["points"],0)

if __name__=="__main__":
    unittest.main()


class MemberProgressPreviewTests(unittest.TestCase):
    def test_expert_next_knight(self):
        from contributions_ranking_preview import preview_member_progress
        result=preview_member_progress("expert",7,2450,verified_active=True)
        self.assertEqual(result["current_rank"],"expert")
        self.assertEqual(result["next_rank"],"knight")
        gates=result["next_requirements"]
        self.assertEqual(gates["points"]["remaining"],1050)
        self.assertEqual(gates["tenure"]["remaining"],2)
        self.assertAlmostEqual(gates["points"]["fraction"],0.7)
        self.assertFalse(gates["approval_required"])

    def test_prestige_missing_evidence_is_not_zero(self):
        from contributions_ranking_preview import preview_member_progress
        result=preview_member_progress("paladin",18,8500,verified_active=True,
                                       ca_tier=None,raid_kc={"cox_cm":25,"tob_hm":20})
        gates=result["next_requirements"]
        self.assertEqual(result["next_rank"],"templar")
        self.assertTrue(gates["approval_required"])
        self.assertEqual(gates["approval"],"staff")
        self.assertIsNone(gates["ca"]["met"])
        self.assertEqual(gates["raids"]["tob_hm"]["remaining"],5)
        self.assertIsNone(gates["raids"]["toa_expert"]["remaining"])
        self.assertEqual(gates["points"]["fraction"],1.0)

    def test_qualified_prestige_still_requires_review(self):
        from contributions_ranking_preview import preview_member_progress
        result=preview_member_progress("paladin",24,9000,verified_active=True,ca_tier="master",
                                       raid_kc={k:25 for k in ("cox_cm","tob_hm","toa_expert","tfa")})
        self.assertEqual(result["next_requirements"]["status"],"review_required")
        self.assertEqual(result["current_rank"],"paladin")

    def test_max_rank_and_unknown_membership(self):
        from contributions_ranking_preview import preview_member_progress
        self.assertIsNone(preview_member_progress("ascendant",24,20000,verified_active=True)["next_rank"])
        self.assertEqual(preview_member_progress("expert",7,2450)["status"],"membership_unverified")
        self.assertEqual(preview_member_progress("expert",None,2450,verified_active=True)["status"],"progress_unavailable")
        self.assertEqual(preview_member_progress("unknown",7,2450,verified_active=True)["status"],"rank_unverified")
