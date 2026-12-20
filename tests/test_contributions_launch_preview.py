import tempfile
import unittest
from datetime import datetime,timezone
from pathlib import Path
from dataclasses import replace
from contributions_policy import GUILD_ID
from contributions_membership import MembershipSnapshot
from contributions_review_ledger import ReviewLedger
from contributions_reports import ContributionReports
from contributions_launch_preview import MemberRankEvidence,simulate_launch

class LaunchPreviewTests(unittest.TestCase):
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
        self.ledger.submit("fixture:1",10,"drops",self.now,{10:8000,20:300},"test-policy","fixture")
        self.ledger.decide("fixture:1","approve:1",99,"approve",1,staff_ids={99},
                           active_recipient_ids={10,20},approved_policy_versions={"test-policy"})

    def test_manual_claim_readback_changes_only_provisional_placement(self):
        from contributions_manual_achievement import AchievementClaims
        from contributions_evidence_archive import Screenshot
        import sqlite3
        path=Path(self.ledger.path).with_name("manual.sqlite")
        archive=AchievementClaims(path)
        stamp=int(self.now.timestamp())
        proof=[Screenshot("image/png",b"\x89PNG\r\n\x1a\nfixture")]
        for did,item in ((10,"ancient fabric"),(10,"radiant oathplate"),(20,"radiant oathplate")):
            claim,_=archive.submit(self.snapshot,did,item,proof,now=stamp)
            archive.decide(claim["event_key"],claim["revision"],reviewer=99,staff_ids={99},
                           decision="verified",reason="",snapshot=self.snapshot,now=stamp)
        self.ledger.submit("achievement:infernal_cape:10",10,"progression",self.now,
                           {10:100},"test-policy","fixture")
        self.ledger.decide("achievement:infernal_cape:10","approve:cape",99,"approve",1,
                           staff_ids={99},active_recipient_ids={10},approved_policy_versions={"test-policy"})
        evidence=[MemberRankEvidence(10,"paladin",18),
            MemberRankEvidence(20,"squire",0,trial_pathway="raid_trial",trial_pathway_completed=True,
                trial_started_at=datetime(2026,12,10,tzinfo=timezone.utc),
                trial_deadline=datetime(2026,12,24,tzinfo=timezone.utc))]
        before=path.read_bytes()
        results=simulate_launch(self.reports,self.snapshot,evidence,now=self.now,manual_archive=path)["members"]
        self.assertEqual(path.read_bytes(),before)
        a,b=results[:2]
        self.assertEqual(a["launch_transition"]["starting_rank"],"duellist")
        self.assertEqual(a["launch_transition"]["retroactive_evidence"]["projected_unawarded_cp"],250)
        self.assertEqual(a["launch_transition"]["retroactive_evidence"]["approved_cp"],100)
        self.assertFalse(a["launch_transition"]["final_placement_ready"])
        self.assertEqual(a["authorized_role_changes"],[])
        self.assertEqual(b["trial"]["trial_points"],300)
        self.assertEqual(b["lifetime_cp_after_graduation"],300)
        self.assertEqual(b["manual_achievement_states"],{"radiant oathplate":"verified"})
        self.assertEqual(self.ledger.totals(10)["points"],8100)
        # Canonical ledger approval takes precedence over the same manual proof.
        self.ledger.submit("achievement:ancient_fabric:10",10,"cosmetics",self.now,
                           {10:50},"test-policy","fixture")
        self.ledger.decide("achievement:ancient_fabric:10","approve:fabric",99,"approve",1,
                           staff_ids={99},active_recipient_ids={10},approved_policy_versions={"test-policy"})
        retro=simulate_launch(self.reports,self.snapshot,evidence,now=self.now,manual_archive=path)["members"][0]["launch_transition"]["retroactive_evidence"]
        self.assertEqual(retro["approved_cp"],150)
        self.assertEqual(retro["projected_unawarded_cp"],200)
        # Tampered archives cannot supply candidate CP.
        with sqlite3.connect(path) as db:
            db.execute("UPDATE evidence_blobs SET data=?",(b"bad",))
        a=simulate_launch(self.reports,self.snapshot,evidence,now=self.now,manual_archive=path)["members"][0]
        self.assertEqual(a["manual_achievement_states"],{"ancient fabric":"held","radiant oathplate":"held"})
        self.assertEqual(a["launch_transition"]["retroactive_evidence"]["projected_unawarded_cp"],0)
        missing=path.with_name("missing.sqlite")
        with self.assertRaises(ValueError):
            simulate_launch(self.reports,self.snapshot,evidence,now=self.now,manual_archive=missing)
        self.assertFalse(missing.exists())

    def test_pete_kayer_permanent_cosmetic_pending_and_reviewed(self):
        from contributions_community import VerifiedCommunityEvent, queue_community
        from contributions_ranking_preview import preview_fixed_reward
        from contributions_catalogue_review import load_review
        load_review()
        self.assertEqual(preview_fixed_reward("ancient fabric",historical=True,
            verified_active=True,verified_evidence=True)["points"],50)
        self.assertEqual(preview_fixed_reward("ancient fabric",historical=True,
            verified_active=True,verified_evidence=False)["points"],0)
        self.assertEqual(preview_fixed_reward("ancient fabric",historical=True,
            verified_active=True,verified_evidence=True,prior_item_award=True)["points"],0)
        event=VerifiedCommunityEvent("pete-proof","fixed_achievement",1,self.now,"fixture",
            True,True,fixed_item="ancient fabric")
        result=queue_community(self.ledger,event,self.snapshot,now=int(self.now.timestamp()),launch_at=self.now)
        self.assertEqual(result["event_key"],"achievement:ancient_fabric:10")
        self.assertEqual(result["points"],50)
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT category FROM reviewed_submissions WHERE event_key=?",
                (result["event_key"],)).fetchone()[0],"cosmetics")
        self.assertEqual(self.ledger.totals(10)["points"],8000)
        with self.assertRaisesRegex(ValueError,"Policy is not approved"):
            self.ledger.decide(result["event_key"],"approve:pete",99,"approve",1,
                staff_ids={99},active_recipient_ids={10},approved_policy_versions={"test-policy"})
        row=MemberRankEvidence(10,"paladin",18)
        preview=simulate_launch(self.reports,self.snapshot,[row],now=self.now)["members"][0]
        self.assertIn("ancient fabric",preview["launch_transition"]["retroactive_evidence"]["held_achievements"])
        self.assertNotIn("ancient fabric",preview["launch_transition"]["retroactive_evidence"]["approved_achievements"])

    def test_squire_migration_is_preview_not_role_change_and_trials_separate(self):
        result=simulate_launch(self.reports,self.snapshot,[
            MemberRankEvidence(10,"paladin",18,("challenger","master"),frozenset({"master_ca"})),
            MemberRankEvidence(20,"squire",0,trial_pathway="raid_trial",trial_pathway_completed=True,
                trial_started_at=datetime(2026,12,10,tzinfo=timezone.utc),
                trial_deadline=datetime(2026,12,24,tzinfo=timezone.utc))
        ],now=self.now)
        a,b,c=result["members"]
        self.assertFalse(result["approved"])
        self.assertEqual(a["actual_rank"],"paladin")
        self.assertEqual(a["launch_transition"]["starting_rank"],"squire")
        self.assertEqual(a["launch_transition"]["retroactive_evidence"]["approved_cp"],0)
        self.assertFalse(a["launch_transition"]["final_placement_ready"])
        self.assertEqual(a["authorized_role_changes"],[])
        self.assertEqual(a["skills"]["challenger"]["status"],"grandfathered")
        self.assertEqual(a["skills"]["master"]["status"],"grandfathered")
        self.assertEqual(b["trial"]["status"],"review_required")
        self.assertEqual(b["trial"]["trial_points"],300)
        self.assertEqual(b["lifetime_cp_after_graduation"],300)
        self.assertEqual(c["status"],"missing_evidence")
        self.assertEqual(result["summary"]["migration_candidate_distribution"]["squire"],1)
        self.assertEqual(result["summary"]["migration_evidence_incomplete"],2)
        self.assertEqual(result["summary"]["missing_evidence"],1)

    def test_migration_uses_same_primary_ca_and_deduplicates_permanent_credits(self):
        self.ledger.submit("achievement:master_ca:10",10,"progression",self.now,{10:500},"test-policy","fixture")
        self.ledger.decide("achievement:master_ca:10","approve:ca",99,"approve",1,staff_ids={99},
                           active_recipient_ids={10},approved_policy_versions={"test-policy"})
        row=MemberRankEvidence(10,"paladin",18,ca_tier="grandmaster",prestige_wom_id=1)
        result=simulate_launch(self.reports,self.snapshot,[row],now=self.now)["members"][0]["launch_transition"]
        self.assertEqual(result["starting_rank"],"inquisitor")
        self.assertEqual(result["retroactive_evidence"]["approved_cp"],500)
        self.assertEqual(result["retroactive_evidence"]["projected_unawarded_cp"],1000)
        self.assertFalse(result["final_placement_ready"])
        short=simulate_launch(self.reports,self.snapshot,[replace(row,completed_months=1)],now=self.now)["members"][0]["launch_transition"]
        self.assertEqual(short["starting_rank"],"duellist")
        mismatch=simulate_launch(self.reports,self.snapshot,[replace(row,prestige_wom_id=3)],now=self.now)["members"][0]["launch_transition"]
        self.assertEqual(mismatch["retroactive_evidence"]["projected_unawarded_cp"],0)
        self.assertEqual(mismatch["starting_rank"],"duellist")
        self.assertEqual(self.ledger.totals(10)["points"],8500)

    def test_denied_ca_not_reintroduced_by_migration(self):
        self.ledger.submit("achievement:master_ca:10",10,"progression",self.now,{10:500},"test-policy","fixture")
        self.ledger.decide("achievement:master_ca:10","deny:ca",99,"deny",1,reason="disputed proof",staff_ids={99},
                           active_recipient_ids={10},approved_policy_versions={"test-policy"})
        row=MemberRankEvidence(10,"paladin",18,ca_tier="master",prestige_wom_id=1)
        result=simulate_launch(self.reports,self.snapshot,[row],now=self.now)["members"][0]["launch_transition"]
        self.assertEqual(result["starting_rank"],"squire")
        self.assertIn("master ca",result["retroactive_evidence"]["held_achievements"])

    def test_migration_does_not_auto_assign_prestige(self):
        from contributions_ranking_preview import preview_migration_placement
        result=preview_migration_placement(24,20000,verified_active=True,ca_tier="grandmaster",
                raid_kc={"cox_cm":100,"tob_hm":100,"toa_expert":100,"tfa":100})
        self.assertEqual(result["starting_rank"],"paladin")
        self.assertEqual(result["next_gate"]["rank"],"templar")
        self.assertEqual(result["next_gate"]["status"],"review_required")

    def test_lifetime_cp_cannot_substitute_for_current_trial_window(self):
        row=MemberRankEvidence(20,"squire",0,trial_pathway="raid_trial",trial_pathway_completed=True)
        self.ledger.submit("prior:1",20,"drops",datetime(2026,11,1,tzinfo=timezone.utc),
                           {20:600},"test-policy","fixture")
        self.ledger.decide("prior:1","approve:prior",99,"approve",1,staff_ids={99},
                           active_recipient_ids={20},approved_policy_versions={"test-policy"})
        result=simulate_launch(self.reports,self.snapshot,[row],now=self.now)["members"][1]
        self.assertEqual(result["status"],"missing_trial_window")
        self.assertEqual(result["reviewed_cp"],900)
        row=replace(row,trial_started_at=self.now,trial_deadline=datetime(2026,12,28,tzinfo=timezone.utc))
        result=simulate_launch(self.reports,self.snapshot,[row],now=self.now)["members"][1]
        self.assertEqual(result["trial"]["trial_points"],300)
        self.assertEqual(result["lifetime_cp_after_graduation"],900)
        self.assertEqual(result["authorized_role_changes"],[])

    def test_prestige_requires_linked_account_and_staff_gate(self):
        evidence=MemberRankEvidence(10,"paladin",18,ca_tier="master",
            raid_kc={"cox_cm":25,"tob_hm":25,"toa_expert":25,"tfa":25},prestige_wom_id=1)
        ready=simulate_launch(self.reports,self.snapshot,[evidence],now=self.now)["members"][0]
        self.assertEqual(ready["next_gate"]["rank"],"templar")
        self.assertEqual(ready["next_gate"]["status"],"review_required")
        missing=simulate_launch(self.reports,self.snapshot,[replace(evidence,prestige_wom_id=3)],now=self.now)["members"][0]
        self.assertEqual(missing["next_gate"]["status"],"pending_policy_or_evidence")
        self.assertEqual(missing["authorized_role_changes"],[])

    def test_no_skipping_rank_and_duplicate_evidence_held(self):
        row=MemberRankEvidence(10,"squire",24)
        result=simulate_launch(self.reports,self.snapshot,[row],now=self.now)
        self.assertEqual(result["members"][0]["next_gate"]["rank"],"duellist")
        with self.assertRaises(ValueError):
            simulate_launch(self.reports,self.snapshot,[row,row],now=self.now)
        self.assertEqual(self.ledger.totals(10)["points"],8000)


    def test_authenticated_rank_snapshot_and_missing_evidence(self):
        from contributions_launch_preview import simulate_sync_snapshot
        import time
        doc={"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":int(self.now.timestamp()),"complete":True,
            "roster":[{"wom_id":1,"rsn":"Main"},{"wom_id":2,"rsn":"Trial"},{"wom_id":3,"rsn":"Third"}],
            "links":[{"wom_id":1,"discord_id":10,"primary":True},{"wom_id":2,"discord_id":20,"primary":True},
                     {"wom_id":3,"discord_id":30,"primary":True}],
            "active_discord_ids":[10,30],"trial_discord_ids":[20],"ineligible_wom_ids":[],
            "rank_evidence":[
                {"discord_id":10,"current_rank":"paladin","completed_months":18,"held_skill_ranks":["challenger"]},
                {"discord_id":20,"current_rank":None,"completed_months":None,"held_skill_ranks":[]},
                {"discord_id":30,"current_rank":None,"completed_months":None,"held_skill_ranks":[]}]}
        snapshot=MembershipSnapshot(doc,now=int(self.now.timestamp()))
        result=simulate_sync_snapshot(self.reports,snapshot,now=self.now)
        self.assertEqual(result["members"][0]["actual_rank"],"paladin")
        self.assertEqual(result["members"][0]["skills"]["challenger"]["status"],"grandfathered")
        self.assertEqual(result["members"][0]["next_gate"]["status"],"pending_policy_or_evidence")
        self.assertEqual(result["members"][1]["status"],"missing_trial_evidence")
        self.assertEqual(result["members"][0]["authorized_role_changes"],[])
        with self.assertRaises(ValueError):
            simulate_sync_snapshot(self.reports,self.snapshot,now=self.now)
        doc["rank_evidence"][1]["completed_months"]=1
        with self.assertRaises(ValueError):
            MembershipSnapshot(doc,now=int(self.now.timestamp()))
        doc["rank_evidence"].pop()
        with self.assertRaises(ValueError):
            MembershipSnapshot(doc,now=int(self.now.timestamp()))


    def test_trial_and_ca_import_uses_correct_membership_and_account(self):
        from contributions_launch_preview import simulate_sync_snapshot
        doc={"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
             "generated_at":int(self.now.timestamp()),"complete":True,
             "roster":[{"wom_id":1,"rsn":"Main"},{"wom_id":2,"rsn":"Trial"},{"wom_id":3,"rsn":"Third"}],
             "links":[{"wom_id":1,"discord_id":10,"primary":True},{"wom_id":2,"discord_id":20,"primary":True},
                      {"wom_id":3,"discord_id":30,"primary":True}],
             "active_discord_ids":[10,30],"trial_discord_ids":[20],"ineligible_wom_ids":[],
             "rank_evidence":[
                 {"discord_id":10,"current_rank":"paladin","completed_months":18,"held_skill_ranks":[],
                  "ca_tier":"grandmaster","prestige_wom_id":1},
                 {"discord_id":20,"current_rank":None,"completed_months":None,"held_skill_ranks":[],
                  "trial_completed_months":1,"trial_pathway":"raid_trial"},
                 {"discord_id":30,"current_rank":None,"completed_months":None,"held_skill_ranks":[]}]}
        snapshot=MembershipSnapshot(doc,now=int(self.now.timestamp()))
        self.assertEqual(snapshot.rank_evidence[10]["verified_achievements"],frozenset({"master_ca","grandmaster_ca"}))
        result=simulate_sync_snapshot(self.reports,snapshot,now=self.now)
        self.assertEqual(result["members"][0]["skills"]["grandmaster"]["status"],"review_required")
        self.assertEqual(result["members"][1]["status"],"missing_trial_evidence")
        self.assertEqual(result["members"][1]["completed_months"],1)
        self.assertIsNone(result["members"][1]["pathway_completed"])
        doc["rank_evidence"][0]["prestige_wom_id"]=3
        with self.assertRaises(ValueError):
            MembershipSnapshot(doc,now=int(self.now.timestamp()))


    def test_prestige_kc_import_requires_same_primary_and_exact_metrics(self):
        from contributions_launch_preview import simulate_sync_snapshot
        doc={"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
             "generated_at":int(self.now.timestamp()),"complete":True,
             "roster":[{"wom_id":1,"rsn":"Main"},{"wom_id":2,"rsn":"Trial"},{"wom_id":3,"rsn":"Third"}],
             "links":[{"wom_id":1,"discord_id":10,"primary":True},{"wom_id":2,"discord_id":20,"primary":True},
                      {"wom_id":3,"discord_id":30,"primary":True}],
             "active_discord_ids":[10,30],"trial_discord_ids":[20],"ineligible_wom_ids":[],
             "rank_evidence":[
                 {"discord_id":10,"current_rank":"paladin","completed_months":18,"held_skill_ranks":[],
                  "ca_tier":"master","prestige_wom_id":1,
                  "raid_kc":{"cox_cm":25,"tob_hm":25,"toa_expert":25,"tfa":25}},
                 {"discord_id":20,"current_rank":None,"completed_months":None,"held_skill_ranks":[]},
                 {"discord_id":30,"current_rank":None,"completed_months":None,"held_skill_ranks":[]}]}
        snap=MembershipSnapshot(doc,now=int(self.now.timestamp()))
        self.assertEqual(simulate_sync_snapshot(self.reports,snap,now=self.now)["members"][0]["next_gate"]["status"],"review_required")
        doc["rank_evidence"][0]["raid_kc"]["tfa"]=None
        snap=MembershipSnapshot(doc,now=int(self.now.timestamp()))
        self.assertEqual(simulate_sync_snapshot(self.reports,snap,now=self.now)["members"][0]["next_gate"]["status"],"pending_policy_or_evidence")
        doc["rank_evidence"][0]["raid_kc"]["tfa"]=True
        with self.assertRaises(ValueError):
            MembershipSnapshot(doc,now=int(self.now.timestamp()))


class CohortDiaryPreviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_diary_enrichment_is_bounded_read_only_and_reports_missing_source(self):
        from unittest.mock import AsyncMock,patch
        from contributions_launch_preview import simulate_with_diary
        now=datetime.now(timezone.utc)
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ledger=ReviewLedger(Path(tmp.name)/"review.sqlite3")
        reports=ContributionReports(ledger)
        snap=MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":int(now.timestamp()),"complete":True,
            "roster":[{"wom_id":1,"rsn":"Main"},{"wom_id":2,"rsn":"Trial"}],
            "links":[{"wom_id":1,"discord_id":10,"primary":True},{"wom_id":2,"discord_id":20,"primary":True}],
            "active_discord_ids":[10],"trial_discord_ids":[20],"ineligible_wom_ids":[],
            "rank_evidence":[{"discord_id":10,"current_rank":"squire","completed_months":3,"held_skill_ranks":[]},
                {"discord_id":20,"current_rank":None,"completed_months":None,"held_skill_ranks":[]}]},now=int(now.timestamp()))
        result=await simulate_with_diary(reports,snap,None,now=now)
        self.assertEqual(result["summary"]["diary_lookup_failed_or_skipped"],1)
        async def enrich(cog,snapshot,row,**kwargs):
            return replace(row,verified_achievements=frozenset({"diary_4"}))
        with patch("contributions_diary_evidence.enrich_diary_evidence",side_effect=enrich) as adapter:
            result=await simulate_with_diary(reports,snap,object(),now=now)
            adapter.assert_awaited_once()
        self.assertEqual(result["summary"]["diary_lookup_failed_or_skipped"],0)
        self.assertFalse(result["approved"])
        self.assertTrue(all(not row["authorized_role_changes"] for row in result["members"]))
        self.assertEqual(ledger.totals(10)["points"],0)


class TrialWindowTransportTests(unittest.TestCase):
    def test_expired_trial_review_does_not_break_or_qualify_entire_cohort(self):
        from contributions_launch_preview import simulate_sync_snapshot
        from datetime import timedelta
        with tempfile.TemporaryDirectory() as tmp:
            ledger=ReviewLedger(Path(tmp)/"trial.sqlite3")
            reports=ContributionReports(ledger)
            now=datetime(2026,12,19,14,tzinfo=timezone.utc)
            start=now-timedelta(days=15)
            deadline=now-timedelta(days=1)
            for key,at,points in (("before",deadline-timedelta(seconds=1),299),
                                  ("after",deadline,100)):
                ledger.submit(key,20,"drops",at,{20:points},"test-policy","fixture")
                ledger.decide(key,"approve:"+key,99,"approve",1,staff_ids={99},
                    active_recipient_ids={20},approved_policy_versions={"test-policy"})
            doc={"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
                 "generated_at":int(now.timestamp()),"complete":True,
                 "roster":[{"wom_id":1,"rsn":"Main"},{"wom_id":2,"rsn":"Trial"}],
                 "links":[{"wom_id":1,"discord_id":10,"primary":True},{"wom_id":2,"discord_id":20,"primary":True}],
                 "active_discord_ids":[10],"trial_discord_ids":[20],"ineligible_wom_ids":[],
                 "rank_evidence":[{"discord_id":10,"current_rank":"duellist","completed_months":3,"held_skill_ranks":[]},
                    {"discord_id":20,"current_rank":None,"completed_months":None,"held_skill_ranks":[],
                     "trial_pathway":"raid_trial","trial_review_episode_id":7,
                     "trial_review_started_at":start.isoformat(),"trial_review_deadline":deadline.isoformat()}]}
            snap=MembershipSnapshot(doc,now=int(now.timestamp()))
            result=simulate_sync_snapshot(reports,snap,now=now)
            member,trial=result["members"]
            self.assertEqual(member["status"],"member_preview")
            self.assertEqual(trial["status"],"trial_deadline_review")
            self.assertEqual(trial["trial"]["status"],"deadline_review_required")
            self.assertEqual(trial["trial"]["trial_points"],299)
            self.assertEqual(trial["reviewed_cp"],399)
            self.assertIsNone(trial["pathway_completed"])
            self.assertEqual(result["summary"]["expired_trial_reviews"],1)
            self.assertEqual(result["summary"]["trial_review_ready"],0)
            self.assertEqual(trial["authorized_role_changes"],[])
            profile=reports.rank_profile(20,snap,now=now)
            self.assertEqual(profile["trial_progress"]["trial_points"],299)
            self.assertEqual(profile["trial_deadline"],deadline)
            self.assertTrue(profile["trial_deadline_expired"])
            self.assertIsNone(profile["estimated_eligibility_on"])
            self.assertIn("staff review required",profile["promotion_estimate"])
            self.assertEqual(ledger.totals(20)["points"],399)

    def test_authenticated_window_supplies_current_episode_to_preview(self):
        from contributions_launch_preview import simulate_sync_snapshot
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ledger=ReviewLedger(Path(tmp.name)/"trial.sqlite3")
        now=datetime(2026,12,14,14,tzinfo=timezone.utc)
        doc={"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
             "generated_at":int(now.timestamp()),"complete":True,
             "roster":[{"wom_id":2,"rsn":"Trial"}],
             "links":[{"wom_id":2,"discord_id":20,"primary":True}],
             "active_discord_ids":[],"trial_discord_ids":[20],"ineligible_wom_ids":[],
             "rank_evidence":[{"discord_id":20,"current_rank":None,"completed_months":None,
                 "held_skill_ranks":[],"trial_pathway":"raid_trial","trial_pathway_completed":True,
                 "trial_episode_id":7,"trial_started_at":"2026-12-10T15:00:00+00:00",
                 "trial_deadline":"2026-12-24T15:00:00+00:00"}]}
        for key,at,points in (("prior",datetime(2026,12,1,tzinfo=timezone.utc),500),("current",now,350)):
            ledger.submit(key,20,"drops",at,{20:points},"test-policy","fixture")
            ledger.decide(key,"approve:"+key,99,"approve",1,staff_ids={99},
                active_recipient_ids={20},approved_policy_versions={"test-policy"})
        snap=MembershipSnapshot(doc,now=int(now.timestamp()))
        row=simulate_sync_snapshot(ContributionReports(ledger),snap,now=now)["members"][0]
        self.assertEqual(row["trial"]["status"],"review_required")
        self.assertEqual(row["trial"]["trial_points"],350)
        self.assertEqual(row["lifetime_cp_after_graduation"],850)
        self.assertEqual(row["authorized_role_changes"],[])
        del doc["rank_evidence"][0]["trial_pathway_completed"]
        for key in ("trial_episode_id","trial_started_at","trial_deadline"):
            del doc["rank_evidence"][0][key]
        snap=MembershipSnapshot(doc,now=int(now.timestamp()))
        self.assertEqual(simulate_sync_snapshot(ContributionReports(ledger),snap,now=now)["members"][0]["status"],"missing_trial_evidence")


class GrandfatheringComparisonTests(LaunchPreviewTests):
    def test_comparison_retains_actual_rank_and_never_changes_roles(self):
        from contributions_launch_preview import compare_grandfathering
        preview=simulate_launch(self.reports,self.snapshot,[
            MemberRankEvidence(10,"paladin",18),MemberRankEvidence(30,"duellist",2),
            MemberRankEvidence(20,None,None)],now=self.now)
        result=compare_grandfathering(preview)
        self.assertFalse(result["approved"])
        self.assertEqual(result["summary"]["members_compared"],2)
        self.assertEqual(result["summary"]["trials_excluded"],1)
        self.assertEqual(result["summary"]["members_affected_by_cap"],1)
        self.assertEqual(result["summary"]["retain_current_distribution"]["paladin"],1)
        self.assertEqual(result["summary"]["draft_cap_distribution"]["inquisitor"],1)
        a,b=result["private_member_comparison"]
        self.assertEqual(a["retain_current"],{"starting_rank":"paladin","next_rank":"templar"})
        self.assertEqual(a["draft_cap"],{"starting_rank":"inquisitor","next_rank":"expert"})
        self.assertEqual(a["reviewed_cp"],8000)
        self.assertEqual(a["completed_months"],18)
        self.assertFalse(b["affected_by_cap"])
        self.assertTrue(all(not r["authorized_role_changes"] for r in result["private_member_comparison"]))
        self.assertEqual(self.ledger.totals(10)["points"],8000)
        self.assertEqual(preview["members"][0]["actual_rank"],"paladin")

    def test_missing_evidence_excluded_and_unsafe_input_rejected(self):
        from contributions_launch_preview import compare_grandfathering
        preview=simulate_launch(self.reports,self.snapshot,[
            MemberRankEvidence(10,"ascendant",None)],now=self.now)
        result=compare_grandfathering(preview)
        self.assertEqual(result["summary"]["missing_member_evidence"],2)
        self.assertEqual(result["summary"]["members_compared"],0)
        self.assertEqual(result["summary"]["members_affected_by_cap"],0)
        preview["members"][0]["authorized_role_changes"]=["inquisitor"]
        with self.assertRaises(ValueError):
            compare_grandfathering(preview)

