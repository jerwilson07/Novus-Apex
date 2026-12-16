"""Consumer side of the shared Apex/Sync schema-2 contract."""
import copy
import json
import unittest
from pathlib import Path
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID

class SyncWireContractTests(unittest.TestCase):
    def setUp(self):
        self.doc=json.loads((Path(__file__).parent/"fixtures"/"cp_membership_contract_v2.json").read_text())
        self.now=self.doc["generated_at"]

    def test_accepts_exact_producer_fixture(self):
        snap=MembershipSnapshot(self.doc,now=self.now)
        self.assertEqual(self.doc["guild_id"],GUILD_ID)
        self.assertEqual(snap.active_members,{10})
        self.assertEqual(snap.active_trials,{20})
        self.assertEqual(snap.primary_wom_ids,{10:1,20:5})
        self.assertEqual(snap.ineligible,{3})
        self.assertIsNone(snap.identity(4,now=self.now))
        self.assertEqual(snap.identity(2,now=self.now).discord_id,10)
        self.assertEqual(snap.rank_evidence[10]["raid_kc"],{"cox_cm":50,"tob_hm":30,"toa_expert":40,"tfa":None})
        self.assertEqual(snap.rank_evidence[10]["verified_achievements"],{"master_ca"})
        self.assertEqual(snap.rank_evidence[20]["trial_episode_id"],7)
        self.assertEqual(snap.rank_evidence[20]["trial_pathway"],"raid_trial")

    def test_mutated_or_stale_contract_rejected(self):
        for mutation in ("overlap","wrong-primary","missing-rank","missing-window","wrong-timestamp","external-not-trial"):
            doc=copy.deepcopy(self.doc)
            if mutation=="overlap":doc["active_discord_ids"].append(20)
            if mutation=="wrong-primary":doc["rank_evidence"][0]["prestige_wom_id"]=2
            if mutation=="missing-rank":doc["rank_evidence"].pop()
            if mutation=="missing-window":del doc["rank_evidence"][1]["trial_deadline"]
            if mutation=="wrong-timestamp":doc["rank_evidence"][1]["trial_deadline"]="2026-12-14T15:00:00+00:00"
            if mutation=="external-not-trial":
                doc["trial_discord_ids"]=[]
                doc["active_discord_ids"].append(20)
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):
                MembershipSnapshot(doc,now=self.now)
        with self.assertRaises(ValueError):
            MembershipSnapshot(self.doc,now=self.now+121)
