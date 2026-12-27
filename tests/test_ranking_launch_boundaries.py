import unittest
from contributions_policy import VerifiedIdentity
from contributions_ranking_preview import Participant, load_draft, preview_drop, preview_trial_approval
from contributions_valuation import CatalogueEntry, Quote

class LaunchBoundaries(unittest.TestCase):
    def setUp(self):
        self.entry = CatalogueEntry(1, "fixture")
        self.owner = Participant("vecs", VerifiedIdentity(10, 100, True))
        self.member = Participant("other", VerifiedIdentity(20, 200, True))
        self.trial = Participant("trial", VerifiedIdentity(30, 300, False, True))
        self.guest = Participant("guest", None, True)
        self.guest2 = Participant("guest2", None, True)

    def drop(self, gp, quantity=1, party=None):
        return preview_drop(self.entry, Quote(1, gp, 1, 1), quantity, "vecs",
                            [self.owner] if party is None else party, verified_party=True)

    def test_individual_threshold_and_rounding(self):
        self.assertEqual(self.drop(999_999, 10)["awards"], {})
        self.assertEqual(self.drop(1_000_000)["awards"], {10: 1})
        self.assertEqual(self.drop(1_499_999)["awards"], {10: 1})
        self.assertEqual(self.drop(1_500_000)["awards"], {10: 2})
        self.assertEqual(self.drop(1_000_000, 3)["awards"], {10: 3})

    def test_cap_is_per_clan_member_after_split(self):
        self.assertEqual(self.drop(1_000_000_000)["awards"], {10: 250})
        self.assertEqual(self.drop(1_000_000_000, party=[self.owner,self.member,self.trial])["awards"],
                         {10: 250,20: 250,30: 250})
        self.assertEqual(self.drop(100_000_000, party=[self.owner,self.member,self.guest])["awards"],
                         {10: 33,20: 33})

    def test_team_eligibility(self):
        for party in ([self.owner,self.guest], [self.owner,self.guest,self.guest2]):
            self.assertEqual(self.drop(100_000_000, party=party)["status"], "ineligible_party")
            self.assertEqual(self.drop(100_000_000, party=party)["awards"], {})
        self.assertEqual(self.drop(100_000_000, party=[self.owner,self.member,self.guest,self.guest2])["awards"], {10:25,20:25})
        self.assertEqual(self.drop(5_000_000, party=[self.owner,self.member])["awards"], {10: 3,20: 3})

    def test_trial_boundary_and_no_cp_cost(self):
        for points, completed, status in [(299,True,"not_eligible"), (300,False,"not_eligible"),
                                          (300,True,"review_required")]:
            result=preview_trial_approval("raid_trial",0,points,verified_active_trial=True,
                                          pathway_completed=completed)
            self.assertEqual(result["status"],status)
            self.assertEqual(result["graduation_cp_cost"],0)
            self.assertTrue(result["carry_approved_trial_points_to_member"])
        self.assertFalse(any(load_draft()["activation"].values()))

    def test_trial_deadline_requires_staff_extension_for_cp_shortfall(self):
        for pathway in load_draft()["trial_membership"]["eligible_pathways"]:
            result = preview_trial_approval(pathway, 1, 299, verified_active_trial=True,
                                            pathway_completed=True, deadline_reached=True)
            self.assertEqual(result["status"], "staff_extension_required")
            self.assertEqual(result["current_rank"], "squire")
            self.assertEqual(result["points_remaining"], 1)
            self.assertTrue(result["staff_approval_required"])
            result = preview_trial_approval(pathway, 1, 300, verified_active_trial=True,
                                            pathway_completed=True, deadline_reached=True)
            self.assertEqual(result["status"], "deadline_review_required")
            result = preview_trial_approval(pathway, 1, 300, verified_active_trial=True,
                                            pathway_completed=True, deadline_reached=False)
            self.assertEqual(result["status"], "review_required")
        self.assertEqual(preview_trial_approval("raid_trial", 1, 299, pathway_completed=True,
                                               deadline_reached=True)["status"], "pending_policy_or_evidence")

    def test_unconfigured_cosmetics_explicitly_excluded(self):
        from contributions_ranking_preview import preview_fixed_reward
        config = load_draft()
        for item in ("ava\'s assembler ornament kit", "zulrah mutagen"):
            self.assertNotIn(item, config["fixed_points"])
            self.assertNotIn(item, config["transition"]["retroactive_achievement_keys"])
            for historical in (False, True):
                self.assertEqual(preview_fixed_reward(item, historical=historical,
                                                     verified_active=True, verified_evidence=True),
                                 {"status":"excluded_by_policy","points":0})

if __name__ == "__main__":
    unittest.main()
