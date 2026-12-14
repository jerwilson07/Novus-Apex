import copy
import json
import tempfile
import unittest
from pathlib import Path
from collections import Counter
from contributions_catalogue_review import load_review
from contributions_ranking_preview import load_draft

class CatalogueReconciliationTests(unittest.TestCase):
    def test_full_catalogue_review(self):
        review=load_review()
        self.assertEqual(Counter(r["review_state"] for r in review["unique_rows"]),
                         {"matching_drafts":30,"conflicting_floors":23,"missing_bot_floor":6})
        self.assertEqual(Counter(r["review_state"] for r in review["fixed_rows"]),
                         {"matching_drafts":15,"missing_bot_reward":4})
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
