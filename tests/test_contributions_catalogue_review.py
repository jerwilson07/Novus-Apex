import copy
import json
import tempfile
import unittest
from pathlib import Path
from collections import Counter
from contributions_catalogue_review import load_review, website_alignment_proposal, preview_catalogue_entry, dt2_component_rule
from contributions_ranking_preview import load_draft

class CatalogueReconciliationTests(unittest.TestCase):
    def test_full_catalogue_review(self):
        review=load_review()
        self.assertEqual(Counter(r["review_state"] for r in review["unique_rows"]),
                         {"matching_drafts":30,"conflicting_floors":23,"missing_bot_floor":6})
        self.assertEqual(Counter(r["review_state"] for r in review["fixed_rows"]),
                         {"matching_drafts":10,"conflicting_points":6,"missing_bot_reward":3})
        self.assertEqual(review["valuation"]["maximum_points_per_person_per_drop"],250)

    def test_conflicting_values_and_unverified_ids_cannot_become_resolved(self):
        review=load_review()
        for key,value in (("resolved_floor_m",30),("canonical_item_ids",[123]),("review_state","matching_drafts")):
            tampered=copy.deepcopy(review)
            tampered["unique_rows"][0][key]=value
            with tempfile.TemporaryDirectory() as directory:
                path=Path(directory)/"audit.json"
                path.write_text(json.dumps(tampered),encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_review(path)

    def test_policy_drift_requires_reconciliation(self):
        draft=load_draft()
        draft["minimum_gp_millions"]["cox"]["prayer scrolls"]=30
        with self.assertRaises(ValueError):
            load_review(draft=draft)
        draft=load_draft()
        draft["drop"]["maximum_points_per_person_per_drop"]=200
        with self.assertRaises(ValueError):
            load_review(draft=draft)


    def test_website_alignment_is_complete_but_never_approved(self):
        proposal=website_alignment_proposal()
        self.assertFalse(proposal["approved"])
        self.assertEqual(proposal["summary"],{
            "catalogue_rows":59,"item_variants":67,"component_decisions":9,
            "floor_conflicts":23,"missing_bot_floors":6,"missing_fixed_rewards":3})
        self.assertEqual(len({r["research_item_id"] for r in proposal["items"]}),67)
        for r in proposal["items"]:
            self.assertFalse(r["encounter_verified"])
            self.assertFalse(r["approved"])
            self.assertEqual(r["proposed_floor_m"],None if r["requires_component_decision"] else r["website_floor_m"])
        rows={r["research_item_id"]:r for r in proposal["items"]}
        self.assertEqual(rows[21079]["proposed_floor_m"],30)
        self.assertEqual(rows[21021]["proposed_floor_m"],100)
        self.assertEqual(rows[21018]["proposed_floor_m"],80)
        self.assertEqual(rows[20997]["proposed_floor_m"],0)
        self.assertIsNone(rows[31109]["proposed_floor_m"])
        rewards={r["reward"]:r for r in proposal["fixed_rewards"]}
        self.assertEqual(rewards["Masori crafting kit"]["proposed_points"],50)
        self.assertIsNone(rewards["Ava’s assembler ornament kit"]["proposed_retroactive"])
        self.assertTrue(all(not r["approved"] and not r["unlock_verified"] for r in rewards.values()))
        # The original comparison and inactive runtime draft are unchanged.
        self.assertIsNone(load_review()["unique_rows"][0]["resolved_floor_m"])
        self.assertEqual(load_draft()["minimum_gp_millions"]["cox"]["prayer scrolls"],20)

    def test_dt2_vestiges_use_correct_ring_quote_and_confirmed_floor(self):
        from contributions_valuation import Quote,value_entry
        cases=((28285,"Vardorvis",28307),(28281,"Duke Sucellus",28313),
               (28279,"Whisperer",28316),(28283,"The Leviathan",28310))
        for item,boss,ring in cases:
            with self.subTest(item=item):
                result=preview_catalogue_entry("dt2",item,verified_encounter=True,encounter_name=boss)
                self.assertEqual(result["status"],"draft_preview")
                entry=result["entry"]
                self.assertEqual(entry.completed_item_id,ring)
                self.assertEqual(value_entry(entry,Quote(ring,95_000_000,1,1)),90_000_000)
                self.assertEqual(value_entry(entry,Quote(ring,25_000_000,1,1)),50_000_000)
                self.assertIsNone(value_entry(entry,Quote(item,95_000_000,1,1)))
                self.assertIsNone(value_entry(entry,None))
                self.assertEqual(result["component_rule"]["floor_status"],"owner_confirmed")
                self.assertFalse(result["component_rule"]["approved_for_live_awards"])

    def test_axe_share_floor_stays_draft_and_requires_correct_encounter(self):
        from contributions_valuation import Quote,value_entry
        cases=((28319,"Vardorvis"),(28321,"Duke Sucellus"),(28323,"The Whisperer"),(28325,"Leviathan"))
        for item,boss in cases:
            with self.subTest(item=item):
                result=preview_catalogue_entry("dt2",item,verified_encounter=True,encounter_name=boss)
                self.assertEqual(result["status"],"draft_preview")
                entry=result["entry"]
                self.assertEqual(entry.completed_item_id,28338)
                self.assertEqual(value_entry(entry,Quote(28338,420_000_000,1,1)),105_000_000)
                self.assertEqual(value_entry(entry,Quote(28338,200_000_000,1,1)),75_000_000)
                self.assertEqual(result["component_rule"]["floor_status"],"draft_council_review")
                self.assertFalse(result["component_rule"]["approved_for_live_awards"])
                self.assertIsNone(preview_catalogue_entry("dt2",item,verified_encounter=True,
                                                        encounter_name="Wintertodt")["entry"])

    def test_component_rules_never_bypass_independent_source_verification(self):
        self.assertEqual(preview_catalogue_entry("dt2",28285,encounter_name="Vardorvis")["status"],"encounter_unverified")
        self.assertIsNone(preview_catalogue_entry("dt2",28285,verified_encounter=True,
                                                encounter_name="Duke Sucellus")["entry"])
        self.assertIsNone(preview_catalogue_entry("doom",28285,verified_encounter=True,
                                                encounter_name="Doom")["entry"])
        self.assertEqual(preview_catalogue_entry("doom",31109,verified_encounter=True,
                                               encounter_name="Doom")["status"],"component_valuation_unresolved")
        rows={r["research_item_id"]:r for r in website_alignment_proposal()["items"]}
        self.assertEqual(rows[28285]["component_rule"],dt2_component_rule(28285))
        self.assertIsNone(rows[31109]["component_rule"])
        self.assertFalse(rows[28285]["approved"])
