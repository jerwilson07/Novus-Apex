import unittest
from datetime import datetime,timezone,timedelta
from cp_vecs_profile_pilot import FixtureLedger
from contributions_membership import MembershipSnapshot,GROUP_ID
from contributions_policy import GUILD_ID
from contributions_reports import ContributionReports
from contributions_ranking_preview import preview_trial_approval

class TrialCarryoverTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime.now(timezone.utc).replace(microsecond=0)
        self.start=self.now-timedelta(days=10)
        self.deadline=self.now+timedelta(days=20)
        self.ledger=FixtureLedger()
        self.addCleanup(self.ledger.close)
        self.reports=ContributionReports(self.ledger)
        self.did=123
    def snapshot(self,trial=True,completed=True):
        row={"discord_id":self.did,"current_rank":None if trial else "duellist",
             "completed_months":None if trial else 0,"held_skill_ranks":[]}
        if trial:
            row.update(trial_pathway="raid_trial",trial_episode_id=55,
                       trial_started_at=self.start.isoformat(),trial_deadline=self.deadline.isoformat())
            if completed:
                row["trial_pathway_completed"]=True
        return MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":GROUP_ID,
            "generated_at":int(self.now.timestamp()),"complete":True,
            "roster":[{"wom_id":42,"rsn":"fixture"}],"links":[{"wom_id":42,"discord_id":self.did,"primary":True}],
            "active_discord_ids":[] if trial else [self.did],"trial_discord_ids":[self.did] if trial else [],
            "ineligible_wom_ids":[],"rank_evidence":[row]},now=int(self.now.timestamp()))
    def award(self,key,category,points,occurred,attested=False):
        # Synthetic approved policy exists ONLY in the isolated memory ledger.
        kwargs={"attestor_id":777,"verified_unlock_acquisition":True} if attested else {}
        self.ledger.submit(key,self.did,category,occurred,{self.did:points},"fixture-policy","fixture-proof",**kwargs)
        self.ledger.decide(key,key+":approve",456,"approve",1,staff_ids={456},
            active_recipient_ids={self.did},approved_policy_versions={"fixture-policy"})
    def test_lifetime_vs_trial_and_graduation(self):
        self.award("prior","events",100,self.start-timedelta(days=1))
        self.award("retro","cosmetics",200,self.start+timedelta(days=1))
        self.award("earned","drops",250,self.start+timedelta(days=2))
        trial=self.snapshot()
        projection=self.reports.trial_notice_snapshot(self.did,trial,episode_id=55,now=self.now)
        self.assertEqual((projection["trial_points"],projection["lifetime_points"]),(250,550))
        self.assertEqual(preview_trial_approval("raid_trial",0,250,verified_active_trial=True,pathway_completed=True)["points_remaining"],50)
        self.award("dated","cosmetics",50,self.start+timedelta(days=3),attested=True)
        projection=self.reports.trial_notice_snapshot(self.did,trial,episode_id=55,now=self.now)
        self.assertEqual((projection["trial_points"],projection["lifetime_points"]),(250,600))
        self.assertEqual(self.reports.trial_window_points(self.did,trial,started_at=self.start,deadline=self.deadline,now=self.now),250)
        self.award("dated-ca","progression",500,self.start+timedelta(days=4),attested=True)
        self.award("historical-ca","progression",1000,self.start+timedelta(days=4))
        projection=self.reports.trial_notice_snapshot(self.did,trial,episode_id=55,now=self.now)
        self.assertEqual((projection["trial_points"],projection["lifetime_points"]),(750,2100))
        self.assertEqual(self.reports.trial_window_points(self.did,trial,started_at=self.start,deadline=self.deadline,now=self.now),750)
        self.assertEqual(preview_trial_approval("raid_trial",0,300,verified_active_trial=True,pathway_completed=False)["status"],"not_eligible")
        gate=preview_trial_approval("raid_trial",0,300,verified_active_trial=True,pathway_completed=True)
        self.assertEqual(gate["status"],"review_required")
        self.assertEqual(gate["graduation_cp_cost"],0)
        self.assertTrue(gate["carry_approved_trial_points_to_member"])
        # Membership changes only in the fixture snapshot, not Discord or ledger.
        after=self.reports.rank_profile(self.did,self.snapshot(trial=False),now=self.now)
        self.assertEqual(after["lifetime"],2100)
        self.assertEqual(after["current_rank"],"duellist")
    def test_reversal_removes_trial_credit(self):
        self.award("earned","drops",300,self.start+timedelta(days=1))
        self.ledger.decide("earned","earned:reverse",456,"reverse",1,staff_ids={456},
            active_recipient_ids={self.did},reason="fixture reversal")
        self.assertEqual(self.reports.trial_notice_snapshot(self.did,self.snapshot(),episode_id=55,now=self.now)["trial_points"],0)
        with self.assertRaises(ValueError):
            self.reports.trial_notice_snapshot(self.did,self.snapshot(),episode_id=56,now=self.now)
