import unittest
from copy import deepcopy
from contributions_ranking_preview import load_draft, preview_trial_approval, preview_rank

class TrialGateTests(unittest.TestCase):
    def preview(self,months=1,points=300,completed=True,verified=True,pathway="raid_trial",config=None):
        return preview_trial_approval(pathway,months,points,
            verified_active_trial=verified,pathway_completed=completed,config=config)

    def test_all_three_gates(self):
        self.assertEqual(self.preview()["status"],"review_required")
        self.assertEqual(self.preview(months=0)["status"],"review_required")
        self.assertEqual(self.preview(months=None)["status"],"review_required")
        self.assertEqual(self.preview(points=450)["trial_points"],450)
        self.assertEqual(self.preview(points=450)["graduation_cp_cost"],0)
        self.assertTrue(self.preview(points=450)["carry_approved_trial_points_to_member"])
        for kwargs in ({"points":299},{"completed":False}):
            self.assertEqual(self.preview(**kwargs)["status"],"not_eligible")
        self.assertTrue(self.preview()["staff_approval_required"])

    def test_all_pathways_and_configurable_threshold(self):
        config=load_draft()
        for pathway in config["trial_membership"]["eligible_pathways"]:
            self.assertEqual(self.preview(pathway=pathway)["target_rank"],"duellist")
        config["trial_membership"]["trial_points_required"]=400
        self.assertEqual(self.preview(config=config)["points_remaining"],100)

    def test_unknown_state_or_activation(self):
        self.assertEqual(self.preview(verified=False)["status"],"pending_policy_or_evidence")
        self.assertEqual(self.preview(points=None)["status"],"pending_policy_or_evidence")
        config=load_draft()
        config["trial_membership"]["activation"]=True
        with self.assertRaises(ValueError): self.preview(config=config)

    def test_conditional_proposal_only(self):
        rule=load_draft()["trial_membership"]
        self.assertEqual(rule["condition"],"retire_gnome_child_trial_rank_icon")
        self.assertFalse(rule["activation"])
        self.assertEqual(rule["entry_icon"],"bronze_scimitar")
        self.assertTrue(rule["trial_points_eligible"])
        self.assertEqual(rule["deadline_policy"],"staff_approved_extension_if_pathway_complete_cp_shortfall")

    def test_injected_config_cannot_bypass_offline_flags(self):
        for flag in ("observe","award","promote","discord_post"):
            for value in (True,0,None):
                with self.subTest(flag=flag,value=value):
                    config=load_draft()
                    config["activation"][flag]=value
                    with self.assertRaises(ValueError): self.preview(config=config)
                    with self.assertRaises(ValueError):
                        preview_rank("duellist",1,300,verified_active=True,config=config)
        config=load_draft()
        config["approved"]=True
        with self.assertRaises(ValueError): self.preview(config=config)
        config=load_draft()
        del config["activation"]
        with self.assertRaises(ValueError): self.preview(config=config)
