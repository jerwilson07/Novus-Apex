"""Exercise each provisional skill gate and transition exception without role mutations."""
import unittest

from contributions_ranking_preview import preview_rank, preview_rank_transition, load_draft


class SkillGateBoundaries(unittest.TestCase):
    def test_each_provisional_skill_rank_requires_cp_tenure_and_proof(self):
        config=load_draft()
        expected={"challenger":1000,"vanguard":2000,"paragon":3500,"master":2000,"grandmaster":3500}
        self.assertEqual({gate["rank"]:gate["points"] for gate in config["skill_gates"]},expected)
        for rank,points in expected.items():
            for months,cp,proof,active,status in (
                (3,points,True,True,"review_required"),
                (3,points-1,True,True,"not_eligible"),
                (2,points,True,True,"not_eligible"),
                (3,points,False,True,"not_eligible"),
                (3,points,True,False,"pending_policy_or_evidence"),
                (None,points,True,True,"pending_policy_or_evidence"),
                (3,None,True,True,"pending_policy_or_evidence"),
            ):
                with self.subTest(rank=rank,months=months,cp=cp,proof=proof,active=active):
                    result=preview_rank(rank,months,cp,verified_active=active,achievement_verified=proof,config=config)
                    self.assertEqual(result["status"],status)
                    if status=="not_eligible":
                        self.assertEqual(result["points_remaining"],max(0,points-cp))
                        self.assertEqual(result["months_remaining"],max(0,3-months))

    def test_all_held_skill_ranks_preserved_at_launch(self):
        config=load_draft()
        for rank in ("challenger","vanguard","paragon","master","grandmaster"):
            result=preview_rank_transition(rank,held_at_launch=True,verified_active=True,
                completed_months=0,points=0,achievement_verified=False,config=config)
            self.assertEqual(result,{"status":"grandfathered","starting_rank":rank})
            self.assertEqual(preview_rank_transition(rank,held_at_launch=False,verified_active=True,
                completed_months=0,points=0,achievement_verified=False,config=config)["status"],"not_eligible")
        self.assertFalse(any(config["activation"].values()))
