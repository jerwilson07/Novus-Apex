import json
import tempfile
import unittest
from pathlib import Path
from contributions_catalogue_review import load_identities,preview_catalogue_entry,IDENTITIES_PATH

class CatalogueIdentityTests(unittest.TestCase):
    def test_all_catalogue_rows_have_documented_ids(self):
        rows=load_identities()
        self.assertEqual(len(rows),67)
        self.assertEqual(len({(r["source"],r["item"]) for r in rows.values()}),59)
        self.assertEqual(rows[26376]["source"],"nex")
        self.assertEqual(rows[34717]["source"],"tfa")
        self.assertNotIn(26382,rows) # restored Torva helm
        self.assertEqual(sum(r["valuation_status"]=="component_valuation_unresolved" for r in rows.values()),9)

    def test_exact_item_preview_holds_unresolved_inputs(self):
        def preview(source,item_id,verified=True):
            return preview_catalogue_entry(source,item_id,verified_encounter=verified,encounter_name="Verified fixture encounter")
        result=preview("cox",20997)
        self.assertEqual(result["status"],"draft_preview")
        self.assertEqual(result["entry"].minimum_gp,0)
        self.assertEqual(preview("cox",21079)["entry"].minimum_gp,20_000_000)
        self.assertEqual(preview("nex",26372)["entry"].minimum_gp,300_000_000)
        self.assertEqual(preview("doom",31109)["status"],"component_valuation_unresolved")
        self.assertEqual(preview("cox",20997,False)["status"],"encounter_unverified")
        self.assertEqual(preview("tob",20997)["status"],"item_or_source_unresolved")
        self.assertEqual(preview("nex",26382)["status"],"item_or_source_unresolved")
        self.assertEqual(preview("colosseum",28933)["entry"].minimum_gp,5000000)

    def test_incomplete_or_duplicate_identity_manifest_rejected(self):
        data=json.loads(IDENTITIES_PATH.read_text(encoding="utf-8"))
        for rows in (data["rows"][:-1],data["rows"]+[data["rows"][0]]):
            with tempfile.TemporaryDirectory() as folder:
                file=Path(folder)/"identities.json"
                file.write_text(json.dumps(dict(data,rows=rows)),encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_identities(file)
