import unittest
import tempfile
from pathlib import Path
from datetime import datetime, timezone
from contributions_policy import GUILD_ID
from contributions_membership import MembershipSnapshot
from contributions_review_ledger import ReviewLedger
from contributions_reports import ContributionReports

class ReportTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger=ReviewLedger(Path(tmp.name)/"review.sqlite3")
        self.reports=ContributionReports(self.ledger)
        self.now=datetime(2026,12,14,14,tzinfo=timezone.utc)
        self.snapshot=MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":int(self.now.timestamp()),"complete":True,
            "roster":[{"wom_id":1,"rsn":"Main"},{"wom_id":2,"rsn":"Trial"},{"wom_id":3,"rsn":"Third"}],
            "links":[{"wom_id":1,"discord_id":10,"primary":True},{"wom_id":2,"discord_id":20,"primary":True},
                     {"wom_id":3,"discord_id":30,"primary":True}],
            "active_discord_ids":[10,30],"trial_discord_ids":[20],"ineligible_wom_ids":[]},
            now=int(self.now.timestamp()))

    def award(self,key,at,awards,category="drops",decision="approve"):
        self.ledger.submit(key,10,category,at,awards,"test-policy","fixture")
        if decision:
            self.ledger.decide(key,"action:"+key,99,decision,1,staff_ids={99},
                               active_recipient_ids=set(awards),approved_policy_versions={"test-policy"},
                               reason="Denied" if decision=="deny" else "")

    def test_month_boundary_approved_only_and_reversal(self):
        # Midnight New York is 05:00 UTC on December 1.
        self.award("old",datetime(2026,12,1,4,59,tzinfo=timezone.utc),{10:100})
        self.award("new",datetime(2026,12,1,5,0,tzinfo=timezone.utc),{10:30,20:30})
        self.award("pending",self.now,{10:500},decision=None)
        self.award("denied",self.now,{10:100},decision="deny")
        self.award("reverse",self.now,{10:50},category="events")
        self.ledger.decide("reverse","reverse:1",98,"reverse",1,staff_ids={98},
                           active_recipient_ids={10},reason="Correction")
        p=self.reports.profile(10,self.snapshot,now=self.now,rank="squire",completed_months=1)
        self.assertEqual((p["monthly"],p["lifetime"]),(30,130))
        self.assertNotIn("events",p["categories"])
        self.assertEqual(p["rank_progress"]["next_rank"],"duellist")
        t=self.reports.profile(20,self.snapshot,now=self.now)
        self.assertEqual(t["membership"],"trial")
        self.assertEqual(t["monthly"],30)
        self.assertIsNone(t["rank_progress"])

    def test_ties_departed_users_and_zero_points(self):
        self.award("a",self.now,{10:50,20:50,30:20,40:100})
        result=self.reports.standings(self.snapshot,now=self.now)
        self.assertEqual([(r["discord_id"],r["rank"]) for r in result["entries"]],[(10,1),(20,1),(30,3)])
        with self.assertRaises(PermissionError):
            self.reports.profile(40,self.snapshot,now=self.now)
        with self.assertRaises(ValueError):
            self.reports.standings(self.snapshot,period="invalid",now=self.now)

    def test_missing_stale_and_empty(self):
        self.assertEqual(self.reports.profile(10,self.snapshot,now=self.now)["lifetime"],0)
        self.assertEqual(self.reports.standings(self.snapshot,now=self.now)["entries"],[])
        with self.assertRaises(ValueError):
            self.reports.standings(None,now=self.now)
        with self.assertRaises(ValueError):
            self.reports.standings(self.snapshot,now=datetime(2026,12,14,14,3,tzinfo=timezone.utc))

    def test_trial_window_net_cp_and_full_membership_retains_balance(self):
        start=datetime(2026,12,10,tzinfo=timezone.utc)
        end=datetime(2026,12,24,tzinfo=timezone.utc)
        self.award("prior_trial",datetime(2026,11,1,tzinfo=timezone.utc),{20:100})
        self.award("start",start,{20:300})
        self.award("extra",self.now,{20:150})
        self.award("pending_trial",self.now,{20:500},decision=None)
        self.award("denied_trial",self.now,{20:500},decision="deny")
        self.award("reversed_trial",self.now,{20:500})
        self.ledger.decide("reversed_trial","reverse:trial",98,"reverse",1,staff_ids={98},
                           active_recipient_ids={20},reason="Correction")
        self.assertEqual(self.reports.trial_window_points(20,self.snapshot,started_at=start,deadline=end,now=self.now),450)
        self.assertEqual(self.reports.profile(20,self.snapshot,now=self.now)["lifetime"],550)
        with self.assertRaises(ValueError):
            self.reports.trial_window_points(20,self.snapshot,started_at=start,deadline=self.now,now=self.now)
        with self.assertRaises(ValueError):
            self.reports.trial_window_points(20,self.snapshot,started_at=None,deadline=end,now=self.now)
        with self.assertRaises(PermissionError):
            self.reports.trial_window_points(10,self.snapshot,started_at=start,deadline=end,now=self.now)
        # Only membership status changes; the same stable Discord ID retains all CP.
        full=MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":int(self.now.timestamp()),"complete":True,
            "roster":[{"wom_id":1,"rsn":"Main"},{"wom_id":2,"rsn":"Trial"},{"wom_id":3,"rsn":"Third"}],
            "links":[{"wom_id":1,"discord_id":10,"primary":True},{"wom_id":2,"discord_id":20,"primary":True},
                     {"wom_id":3,"discord_id":30,"primary":True}],
            "active_discord_ids":[10,20,30],"trial_discord_ids":[],"ineligible_wom_ids":[]},
            now=int(self.now.timestamp()))
        result=self.reports.profile(20,full,now=self.now,rank="duellist",completed_months=0)
        self.assertEqual((result["membership"],result["lifetime"]),("member",550))
        self.assertEqual(result["rank_progress"]["next_requirements"]["points"]["remaining"],450)

    def test_retroactive_unlocks_do_not_satisfy_trial_gate(self):
        start=datetime(2026,12,10,tzinfo=timezone.utc)
        end=datetime(2026,12,24,tzinfo=timezone.utc)
        self.award("old-cape-claimed-today",self.now,{20:100},category="cosmetics")
        self.award("ca-first-observed",self.now,{20:250},category="progression")
        self.award("activity",self.now,{20:200})
        self.assertEqual(self.reports.profile(20,self.snapshot,now=self.now)["lifetime"],550)
        self.assertEqual(self.reports.trial_window_points(20,self.snapshot,started_at=start,deadline=end,now=self.now),200)
        with self.assertRaises(ValueError):
            self.ledger.submit("unverified",20,"cosmetics",self.now,{20:50},"test-policy","fixture",verified_unlock_acquisition=True)
        self.ledger.submit("new-kit",20,"cosmetics",self.now,{20:50},"test-policy","dated-proof",
                           attestor_id=98,verified_unlock_acquisition=True)
        self.ledger.decide("new-kit","approve:new-kit",99,"approve",1,staff_ids={99},
                           active_recipient_ids={20},approved_policy_versions={"test-policy"})
        self.assertEqual(self.reports.profile(20,self.snapshot,now=self.now)["lifetime"],600)
        self.assertEqual(self.reports.trial_window_points(20,self.snapshot,started_at=start,deadline=end,now=self.now),200)
        self.ledger.decide("new-kit","reverse:new-kit",97,"reverse",1,staff_ids={97},
                           active_recipient_ids={20},reason="Correction")
        self.assertEqual(self.reports.trial_window_points(20,self.snapshot,started_at=start,deadline=end,now=self.now),200)

    def test_notice_projection_uses_exact_episode_and_separate_balances(self):
        self.award("historical-cape",self.now,{20:100},category="cosmetics")
        self.award("during-trial",self.now,{20:250})
        doc={"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
             "generated_at":int(self.now.timestamp()),"complete":True,
             "roster":[{"wom_id":2,"rsn":"Trial"}],
             "links":[{"wom_id":2,"discord_id":20,"primary":True}],
             "active_discord_ids":[],"trial_discord_ids":[20],"ineligible_wom_ids":[],
             "rank_evidence":[{"discord_id":20,"current_rank":None,"completed_months":None,
                "held_skill_ranks":[],"trial_pathway":"raid_trial","trial_episode_id":7,
                "trial_started_at":"2026-12-10T15:00:00+00:00",
                "trial_deadline":"2026-12-24T15:00:00+00:00"}]}
        snap=MembershipSnapshot(doc,now=int(self.now.timestamp()))
        result=self.reports.trial_notice_snapshot(20,snap,episode_id=7,now=self.now)
        self.assertEqual((result["trial_points"],result["lifetime_points"],result["required_trial_points"]),(250,350,300))
        self.assertEqual(result["membership_observed_at"],snap.generated_at)
        with self.assertRaises(ValueError):
            self.reports.trial_notice_snapshot(20,snap,episode_id=8,now=self.now)
        with self.assertRaises(ValueError):
            self.reports.trial_notice_snapshot(20,self.snapshot,episode_id=7,now=self.now)

    def test_graduation_preserves_cosmetic_and_eligible_cp_without_reaward(self):
        self.award("eligible",self.now,{20:300})
        self.award("blorva",self.now,{20:200},category="cosmetics")
        start=datetime(2026,12,10,tzinfo=timezone.utc)
        end=datetime(2026,12,24,tzinfo=timezone.utc)
        self.assertEqual(self.reports.trial_window_points(20,self.snapshot,started_at=start,deadline=end,now=self.now),300)
        self.assertEqual(self.reports.profile(20,self.snapshot,now=self.now)["lifetime"],500)
        doc={"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
             "generated_at":int(self.now.timestamp()),"complete":True,
             "roster":[{"wom_id":2,"rsn":"Trial"}],
             "links":[{"wom_id":2,"discord_id":20,"primary":True}],
             "active_discord_ids":[20],"trial_discord_ids":[],"ineligible_wom_ids":[]}
        full=MembershipSnapshot(doc,now=int(self.now.timestamp()))
        for _ in range(2):
            profile=self.reports.profile(20,full,now=self.now,rank="duellist",completed_months=1)
            self.assertEqual((profile["membership"],profile["lifetime"]),("member",500))
        with self.assertRaises(PermissionError):
            self.reports.trial_window_points(20,full,started_at=start,deadline=end,now=self.now)

    def test_tenure_only_eta_uses_exact_anniversary(self):
        self.award("all-needed-cp",self.now,{10:1000})
        doc={"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
             "generated_at":int(self.now.timestamp()),"complete":True,
             "roster":[{"wom_id":1,"rsn":"Main"}],
             "links":[{"wom_id":1,"discord_id":10,"primary":True}],
             "active_discord_ids":[10],"trial_discord_ids":[],"ineligible_wom_ids":[],
             "rank_evidence":[{"discord_id":10,"current_rank":"duellist",
                "completed_months":1,"effective_tenure_date":"2026-10-20","held_skill_ranks":[]}]}
        p=self.reports.rank_profile(10,MembershipSnapshot(doc,now=int(self.now.timestamp())),now=self.now)
        self.assertEqual(p["tenure_eligible_on"],"2027-01-20")
        self.assertEqual(p["estimated_eligibility_on"],"2027-01-20")
        self.assertFalse(p["estimate_uses_cp_pace"])
        self.assertIsNone(p["weekly_pace"])

    def test_trial_eta_counts_only_graduation_eligible_cp_pace(self):
        from datetime import timedelta
        start=self.now-timedelta(days=13)
        self.award("trial-drop1",start,{20:60})
        self.award("trial-drop2",self.now-timedelta(days=7),{20:60})
        self.ledger.submit("trial-cosmetic",20,"cosmetics",self.now-timedelta(days=6),
                           {20:100},"test-policy","dated-proof",attestor_id=98,
                           verified_unlock_acquisition=True)
        self.ledger.decide("trial-cosmetic","approve:trial-cosmetic",99,"approve",1,
                           staff_ids={99},active_recipient_ids={20},
                           approved_policy_versions={"test-policy"})
        doc={"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
             "generated_at":int(self.now.timestamp()),"complete":True,
             "roster":[{"wom_id":2,"rsn":"Trial"}],
             "links":[{"wom_id":2,"discord_id":20,"primary":True}],
             "active_discord_ids":[],"trial_discord_ids":[20],"ineligible_wom_ids":[],
             "rank_evidence":[{"discord_id":20,"current_rank":None,"completed_months":None,
                "held_skill_ranks":[],"trial_pathway":"raid_trial","trial_pathway_completed":True,
                "trial_episode_id":7,"trial_started_at":start.isoformat(),
                "trial_deadline":"2026-12-31T14:00:00+00:00"}]}
        snap=MembershipSnapshot(doc,now=int(self.now.timestamp()))
        p=self.reports.rank_profile(20,snap,now=self.now)
        self.assertEqual(p["lifetime"],220)
        self.assertEqual(p["trial_progress"]["trial_points"],120)
        self.assertAlmostEqual(p["weekly_pace"],120*7/13)
        self.assertEqual(p["estimated_eligibility_on"],"2027-01-03")
        self.assertIn("may need an extension",p["promotion_estimate"])
        del doc["rank_evidence"][0]["trial_pathway_completed"]
        pending=self.reports.rank_profile(20,MembershipSnapshot(doc,now=int(self.now.timestamp())),now=self.now)
        self.assertIsNone(pending["estimated_eligibility_on"])
        self.assertEqual(pending["promotion_estimate"],"Pending pathway completion")

    def test_rank_profile_uses_net_recent_recurring_cp_not_old_unlocks(self):
        from datetime import timedelta
        self.award("old",self.now-timedelta(days=21),{10:200})
        self.award("new",self.now-timedelta(days=7),{10:200})
        self.award("cape",self.now,{10:100},category="cosmetics")
        doc={"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
             "generated_at":int(self.now.timestamp()),"complete":True,
             "roster":[{"wom_id":1,"rsn":"Main"}],
             "links":[{"wom_id":1,"discord_id":10,"primary":True}],
             "active_discord_ids":[10],"trial_discord_ids":[],"ineligible_wom_ids":[],
             "rank_evidence":[{"discord_id":10,"current_rank":"duellist","completed_months":3,"held_skill_ranks":[]}]}
        snapshot=MembershipSnapshot(doc,now=int(self.now.timestamp()))
        p=self.reports.rank_profile(10,snapshot,now=self.now)
        self.assertEqual(p["username"],"main")
        self.assertEqual(p["lifetime"],500)
        self.assertEqual(p["weekly_pace"],100)
        self.assertEqual(p["promotion_estimate"],"About 5 weeks to eligibility")
        self.assertEqual(p["estimated_eligibility_on"],"2027-01-18")
        self.assertTrue(p["estimate_uses_cp_pace"])
        doc["rank_evidence"][0]["current_rank"]="ascendant"
        p=self.reports.rank_profile(10,MembershipSnapshot(doc,now=int(self.now.timestamp())),now=self.now)
        self.assertEqual(p["promotion_estimate"],"Highest membership rank reached")
        self.assertIsNone(p["estimated_eligibility_on"])
        with self.assertRaises(PermissionError):
            self.reports.rank_profile(20,snapshot,now=self.now)


    def test_permanent_rewards_reduce_gap_but_do_not_inflate_recurring_forecast(self):
        from datetime import timedelta
        self.award("drop1",self.now-timedelta(days=21),{10:200})
        self.award("drop2",self.now-timedelta(days=7),{10:200})
        for key,category,points in (("new-cape","cosmetics",100),("new-master","progression",500)):
            self.ledger.submit(key,10,category,self.now-timedelta(days=6),{10:points},
                               "test-policy","dated-proof",attestor_id=98,
                               verified_unlock_acquisition=True)
            self.ledger.decide(key,"approve:"+key,99,"approve",1,staff_ids={99},
                               active_recipient_ids={10},approved_policy_versions={"test-policy"})
        self.award("pet",self.now-timedelta(days=5),{10:100},category="pets")
        doc={"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
             "generated_at":int(self.now.timestamp()),"complete":True,
             "roster":[{"wom_id":1,"rsn":"Main"}],
             "links":[{"wom_id":1,"discord_id":10,"primary":True}],
             "active_discord_ids":[10],"trial_discord_ids":[],"ineligible_wom_ids":[],
             "rank_evidence":[{"discord_id":10,"current_rank":"inquisitor","completed_months":6,"held_skill_ranks":[]}]}
        p=self.reports.rank_profile(10,MembershipSnapshot(doc,now=int(self.now.timestamp())),now=self.now)
        self.assertEqual(p["lifetime"],1100)
        self.assertEqual(p["weekly_pace"],100)
        self.assertEqual(p["rank_progress"]["next_requirements"]["points"]["remaining"],900)

    def test_fully_reversed_event_does_not_manufacture_pace_history(self):
        from datetime import timedelta
        self.award("old-reversed",self.now-timedelta(days=21),{10:200})
        self.ledger.decide("old-reversed","reverse:old",98,"reverse",1,staff_ids={98},
                           active_recipient_ids={10},reason="Correction")
        self.award("new-only",self.now,{10:200})
        doc={"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
             "generated_at":int(self.now.timestamp()),"complete":True,
             "roster":[{"wom_id":1,"rsn":"Main"}],
             "links":[{"wom_id":1,"discord_id":10,"primary":True}],
             "active_discord_ids":[10],"trial_discord_ids":[],"ineligible_wom_ids":[],
             "rank_evidence":[{"discord_id":10,"current_rank":"duellist","completed_months":3,"held_skill_ranks":[]}]}
        p=self.reports.rank_profile(10,MembershipSnapshot(doc,now=int(self.now.timestamp())),now=self.now)
        self.assertEqual(p["lifetime"],200)
        self.assertIsNone(p["weekly_pace"])
        self.assertIsNone(p["estimated_eligibility_on"])

    def test_trial_profile_uses_one_snapshot_and_excludes_unlocks_from_pace_only(self):
        from datetime import timedelta
        from unittest.mock import patch
        start=self.now-timedelta(days=13)
        self.award("drop1",start,{20:60})
        self.award("drop2",self.now-timedelta(days=7),{20:60})
        self.ledger.submit("new-ca",20,"progression",self.now-timedelta(days=6),
                           {20:100},"test-policy","dated-proof",attestor_id=98,
                           verified_unlock_acquisition=True)
        self.ledger.decide("new-ca","approve:new-ca",99,"approve",1,
                           staff_ids={99},active_recipient_ids={20},
                           approved_policy_versions={"test-policy"})
        doc={"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
             "generated_at":int(self.now.timestamp()),"complete":True,
             "roster":[{"wom_id":2,"rsn":"Trial"}],
             "links":[{"wom_id":2,"discord_id":20,"primary":True}],
             "active_discord_ids":[],"trial_discord_ids":[20],"ineligible_wom_ids":[],
             "rank_evidence":[{"discord_id":20,"current_rank":None,"completed_months":None,
                "held_skill_ranks":[],"trial_pathway":"raid_trial","trial_pathway_completed":True,
                "trial_episode_id":7,"trial_started_at":start.isoformat(),
                "trial_deadline":"2026-12-31T14:00:00+00:00"}]}
        snap=MembershipSnapshot(doc,now=int(self.now.timestamp()))
        with patch.object(self.ledger,"transaction",wraps=self.ledger.transaction) as transaction:
            p=self.reports.rank_profile(20,snap,now=self.now)
            transaction.assert_called_once()
        self.assertEqual(p["trial_progress"]["trial_points"],220)
        self.assertEqual(p["lifetime"],p["trial_progress"]["lifetime_points"])
        self.assertAlmostEqual(p["weekly_pace"],120*7/13)
