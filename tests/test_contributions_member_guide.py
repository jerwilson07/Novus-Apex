import json
from pathlib import Path
from unittest import TestCase
from contributions_member_guide import render,configured_policy,TITLES
from contributions_migration_executor import digest

class MemberGuideTests(TestCase):
    def setUp(self):
        self.policy=json.loads((Path(__file__).parent.parent/"contributions_ranking_draft.json").read_text())

    def test_catalogue_and_rank_requirements_come_from_policy(self):
        sections=render(self.policy)
        self.assertEqual([t for t,_ in sections],["NOVUS | "+t for t in TITLES])
        text="\n".join(b for _,b in sections)
        for row in self.policy["rank_gates"]:
            self.assertIn(f"{row['months']} mo · {row['points']:,} NP",text)
        for key,value in self.policy["fixed_points"].items():
            self.assertIn(f"{key.title()} · **{value:,} NP**",text)
        for items in self.policy["minimum_gp_millions"].values():
            for key,value in items.items():
                self.assertIn(f"{key.title()} · **{value}M GP**",text)
        self.assertIn("within 48 hours",text)
        self.assertIn("RuneProfile",text)
        self.assertIn("Submit Achievement",text)
        self.assertIn("300 eligible NP",text)
        self.assertTrue(all(len(body)<=4096 for _,body in sections))

    def test_disabled_draft_and_digest_gate(self):
        self.assertIsNone(configured_policy({}))
        env={"CP_RANK_GUIDE_ENABLED":"true","CP_MIGRATION_APPROVED_POLICY_JSON":json.dumps(self.policy),
             "CP_MIGRATION_APPROVED_POLICY_DIGEST":digest(self.policy)}
        with self.assertRaises(ValueError):configured_policy(env)
        self.policy["approved"]=True
        self.policy["version"]="approved-fixture-only"
        self.policy["activation"].update(award=True,promote=True)
        env.update(CP_MIGRATION_APPROVED_POLICY_JSON=json.dumps(self.policy),
                   CP_MIGRATION_APPROVED_POLICY_DIGEST=digest(self.policy))
        self.assertEqual(configured_policy(env),self.policy)
        with self.assertRaises(ValueError):configured_policy({**env,"CP_MIGRATION_APPROVED_POLICY_DIGEST":"0"*64})
