import unittest
from datetime import datetime,timezone
from cp_vecs_profile_pilot import validate_snapshot,simulate,FixtureLedger
from contributions_policy import GUILD_ID
from contributions_membership import GROUP_ID

class VecsRankPilotTests(unittest.TestCase):
    def test_confirmed_ca_rewards_stack_and_rng_is_not_backfilled(self):
        import json
        from pathlib import Path
        from cp_vecs_profile_pilot import score_achievements
        policy=json.loads((Path(__file__).resolve().parents[1]/"contributions_ranking_draft.json").read_text())
        evidence={"username":"Vecs","updated_at":datetime.now(timezone.utc).isoformat(),
                  "collection_obtained":123,"items":[{"id":10,"name":"metamorphic dust"}],
                  "completed_tasks":[],"ca_tier":"Master","ca_points":1000}
        master=score_achievements(evidence,policy)
        self.assertEqual(master["cp"],500)
        self.assertEqual(master["historical_rng_excluded"][0]["achievement"],"metamorphic dust")
        gm=score_achievements({**evidence,"ca_tier":"Grandmaster","ca_points":2000},policy)
        self.assertEqual(gm["cp"],1500)
        self.assertEqual({row["achievement"]:row["cp"] for row in gm["items"]},
                         {"master ca":500,"grandmaster ca":1000})

    def test_menaphite_reward_matches_manual_and_council_projection(self):
        from contributions_ranking_preview import load_draft
        from cp_council_rank_pilot import achievement_projection_policy
        from cp_vecs_profile_pilot import score_achievements
        policy = load_draft()
        evidence = {"username": "Vecs", "updated_at": datetime.now(timezone.utc).isoformat(),
                    "collection_obtained": 123, "items": [{"id": 27255, "name": "menaphite ornament kit"}],
                    "completed_tasks": [], "ca_tier": "Elite", "ca_points": 500}
        direct = score_achievements(evidence, policy)
        projected = score_achievements(evidence, achievement_projection_policy(policy))
        self.assertEqual(direct, projected)
        self.assertEqual(direct["cp"], 50)
        self.assertTrue(direct["diagnostic_only"])

    def test_duplicate_cosmetic_aliases_only_award_once(self):
        import json
        from pathlib import Path
        from cp_vecs_profile_pilot import score_achievements
        policy=json.loads((Path(__file__).resolve().parents[1]/"contributions_ranking_draft.json").read_text())
        evidence={"username":"Vecs","updated_at":datetime.now(timezone.utc).isoformat(),
                  "collection_obtained":123,"items":[{"id":10,"name":"cursed phalanx"},
                  {"id":10,"name":"cursed phalanx"}],"completed_tasks":[],"ca_tier":"Elite","ca_points":500}
        self.assertEqual(score_achievements(evidence,policy)["cp"],100)
        with self.assertRaises(ValueError):
            score_achievements({**evidence,"username":"Other"},policy)


    def test_timezone_unspecified_is_diagnostic_only(self):
        import json
        from pathlib import Path
        from cp_vecs_profile_pilot import score_achievements
        policy=json.loads((Path(__file__).resolve().parents[1]/"contributions_ranking_draft.json").read_text())
        now=datetime.now(timezone.utc)
        evidence={"username":"Vecs","updated_at":now.replace(tzinfo=None).isoformat(),
                  "observed_at":now.isoformat(),"timestamp_kind":"timezone_unspecified",
                  "diagnostic_only":True,"collection_obtained":123,"items":[],
                  "completed_tasks":[],"ca_tier":"Master","ca_points":1000}
        result=score_achievements(evidence,policy)
        self.assertEqual(result["cp"],500)
        self.assertTrue(result["diagnostic_only"])
        self.assertEqual(result["timestamp_kind"],"timezone_unspecified")
        with self.assertRaises(ValueError):
            score_achievements({**evidence,"diagnostic_only":False},policy)
        with self.assertRaises(ValueError):
            score_achievements({**evidence,"timestamp_kind":"offset_verified"},policy)

    def test_actual_renderer_and_isolated_fixture(self):
        now=datetime.now(timezone.utc)
        snapshot,did=validate_snapshot({"nonce":"x","snapshot":{"schema_version":2,"guild_id":GUILD_ID,
            "group_id":GROUP_ID,"generated_at":int(now.timestamp()),"complete":True,
            "roster":[{"wom_id":2,"rsn":"vecs"}],"links":[{"wom_id":2,"discord_id":1,"primary":True}],
            "active_discord_ids":[1],"trial_discord_ids":[],"ineligible_wom_ids":[],
            "rank_evidence":[{"discord_id":1,"current_rank":"inquisitor","completed_months":3,"held_skill_ranks":[]}]}}, "x")
        ledger=FixtureLedger()
        try:
            result=simulate(snapshot,did,ledger,now=now,avatar_url="https://example.invalid/avatar.png")
            self.assertEqual(result["actual_ledger"]["Novus Points"],"**0 NP**")
            self.assertEqual(result["simulation_only_1650_cp"]["Novus Points"],"**1,650 NP**")
            self.assertTrue(result["avatar_included"])
            self.assertFalse(result["live_rank_command_registered"])
            self.assertEqual(ledger.db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)
        finally:
            ledger.close()

    def test_recent_pace_excludes_unlocks_but_retains_lifetime_credit(self):
        from datetime import timedelta
        from contributions_reports import ContributionReports
        now=datetime.now(timezone.utc)
        snapshot,did=validate_snapshot({"nonce":"x","snapshot":{"schema_version":2,"guild_id":GUILD_ID,
            "group_id":GROUP_ID,"generated_at":int(now.timestamp()),"complete":True,
            "roster":[{"wom_id":2,"rsn":"vecs"}],"links":[{"wom_id":2,"discord_id":1,"primary":True}],
            "active_discord_ids":[1],"trial_discord_ids":[],"ineligible_wom_ids":[],
            "rank_evidence":[{"discord_id":1,"current_rank":"inquisitor","completed_months":3,"held_skill_ranks":[]}]}}, "x")
        ledger=FixtureLedger()
        self.addCleanup(ledger.close)
        def award(key,category,points,days,**kwargs):
            ledger.submit(key,did,category,now-timedelta(days=days),{did:points},"fixture-policy","fixture-proof",**kwargs)
            ledger.decide(key,key+":approve",456,"approve",1,staff_ids={456},
                active_recipient_ids={did},approved_policy_versions={"fixture-policy"})
        award("event","events",100,20)
        award("drop","drops",100,10)
        award("new-unlock","cosmetics",200,5,attestor_id=777,verified_unlock_acquisition=True)
        award("new-ca","progression",500,4,attestor_id=777,verified_unlock_acquisition=True)
        award("historical","cosmetics",200,3,retroactive_unlock=True)
        award("undated","progression",1000,2)
        report=ContributionReports(ledger).rank_profile(did,snapshot,now=now)
        self.assertEqual(report["lifetime"],2100)
        self.assertEqual(report["weekly_pace"],50)
        ledger.decide("new-unlock","new-unlock:reverse",456,"reverse",1,staff_ids={456},
            active_recipient_ids={did},reason="fixture reversal")
        reversed_report=ContributionReports(ledger).rank_profile(did,snapshot,now=now)
        self.assertEqual(reversed_report["lifetime"],1900)
        self.assertEqual(reversed_report["weekly_pace"],50)
        with self.assertRaises(ValueError):
            award("conflict","cosmetics",200,1,attestor_id=777,verified_unlock_acquisition=True,retroactive_unlock=True)
