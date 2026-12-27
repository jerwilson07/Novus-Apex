"""Regression tests for draft-only CP evidence and allocation boundaries."""
import unittest
from fractions import Fraction
from contributions_policy import VerifiedIdentity
from contributions_ranking_preview import (
    Participant, load_draft, preview_drop, preview_rank, preview_rank_transition,
    preview_member_progress, preview_community_reward, preview_fixed_reward,
    preview_bingo_reward, preview_tournament_reward, preview_pb_reward,
)
from contributions_valuation import CatalogueEntry, Quote


class EvidenceBoundaryTests(unittest.TestCase):
    def drop(self, party, flag=True, gp=100_000_000, quantity=1):
        return preview_drop(CatalogueEntry(123,"fixture"),Quote(123,gp,1,1),
                            quantity,"p0",party,verified_party=flag)

    def members(self,count):
        return [Participant("p"+str(i),VerifiedIdentity(100+i,200+i,True)) for i in range(count)]

    def test_only_explicit_verified_roster_and_disjoint_identities(self):
        for flag in (None, 1, "false", [], {}):
            self.assertEqual(self.drop(self.members(1),flag)["awards"],{})
        twin=self.members(1)+[Participant("p1",VerifiedIdentity(101,200,True))]
        self.assertEqual(self.drop(twin)["status"],"needs_review")
        alt=self.members(1)+[Participant("p1",VerifiedIdentity(100,201,True))]
        self.assertEqual(self.drop(alt)["status"],"needs_review")
        invalid=[Participant("p0",VerifiedIdentity(100,200,True),0)]
        self.assertEqual(self.drop(invalid)["status"],"needs_review")
        self.assertEqual(self.drop(self.members(1)+[Participant("guest",None,True)])["status"],"ineligible_party")
        self.assertEqual(self.drop(self.members(1)+[Participant("guest",None,True),Participant("guest2",None,True)])["status"],"ineligible_party")

    def test_exact_gp_split_cap_quantity_and_guest_boundary_matrix(self):
        for members in range(1,11):
            for guests in range(4):
                if guests and members<2:
                    continue
                party=self.members(members)+[Participant("guest"+str(i),None,True) for i in range(guests)]
                team=members+guests
                for gp in (499_999,999_999,1_000_000,1_500_000,
                           team*500_000-1,team*500_000,
                           team*249_500_000-1,team*249_500_000,
                           team*250_500_000,1_000_000_000):
                    for quantity in (1,2,3):
                        with self.subTest(members=members,guests=guests,gp=gp,qty=quantity):
                            expected=(min(250,int(Fraction(gp*quantity,team*1_000_000)+Fraction(1,2)))
                                      if gp>=1_000_000 else 0)
                            result=self.drop(party,gp=gp,quantity=quantity)
                            self.assertEqual(result["status"],"preview")
                            self.assertEqual(result["team_size"],members)
                            self.assertEqual(result["awards"],{100+i:expected for i in range(members)} if expected else {})

    def test_malformed_reward_evidence_does_not_qualify(self):
        for malformed in ("false", 1, None):
            with self.subTest(flag=malformed):
                self.assertEqual(preview_community_reward("server_boost",
                    verified_active=malformed,verified_evidence=True)["points"],0)
                self.assertEqual(preview_community_reward("botw",content_type="standard_boss",
                    kc_gained=25,won=malformed,verified_active=True,verified_evidence=True)["points"],0)
                self.assertEqual(preview_fixed_reward("pvm pet",verified_active=True,
                    verified_evidence=True,already_awarded=malformed)["points"],0)
                self.assertEqual(preview_fixed_reward("pvm pet",verified_active=True,
                    verified_evidence=True,historical=malformed)["points"],0)
                self.assertEqual(preview_fixed_reward("master ca",verified_active=True,
                    verified_evidence=True,prior_item_award=malformed)["points"],0)
                self.assertEqual(preview_bingo_reward(verified_active=True,
                    verified_contribution=True,mvp=malformed)["points"],0)
                self.assertEqual(preview_tournament_reward(verified_active=True,
                    verified_participation=True,won=malformed)["points"],0)
                self.assertEqual(preview_pb_reward(1,6000,None,verified_active=True,
                    verified_evidence=True,historical=malformed)["points"],0)
                self.assertEqual(preview_pb_reward(1,6000,None,verified_active=True,
                    verified_evidence=True,already_awarded=malformed)["points"],0)

    def test_rank_never_turns_malformed_policy_into_automatic_eligibility(self):
        self.assertEqual(preview_rank("paladin",12,5000,verified_active="true")["status"],"pending_policy_or_evidence")
        self.assertEqual(preview_member_progress("expert",9,5000,verified_active=1)["status"],"membership_unverified")
        self.assertEqual(preview_rank_transition("inquisitor",held_at_launch="false",
            verified_active=True,completed_months=12,points=5000)["status"],"pending_policy_or_evidence")
        for approval in ("stafff",None):
            config=load_draft()
            gate=next(g for g in config["rank_gates"] if g["rank"]=="templar")
            if approval is None:
                gate.pop("approval")
            else:
                gate["approval"]=approval
            with self.assertRaisesRegex(ValueError,"approval gate"):
                preview_rank("templar",18,8000,verified_active=True,ca_tier="master",
                    raid_kc={"cox_cm":25,"tob_hm":25,"toa_expert":25,"tfa":25},config=config)
        config=load_draft()
        config["skill_gates"][0].pop("achievement")
        with self.assertRaisesRegex(ValueError,"achievement gate"):
            preview_rank("challenger",3,1000,verified_active=True,config=config)
