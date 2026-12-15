import unittest
from datetime import datetime,timezone
from cp_cohort_pilot import validate_and_summarize,settings

class CohortTests(unittest.TestCase):
    def test_aggregate_only_and_cap_comparison(self):
        now=int(datetime(2026,12,15,23,tzinfo=timezone.utc).timestamp())
        data={"schema_version":1,"nonce":"a"*32,"generated_at":now,
              "unresolved_primary":{"member":1,"trial":2},"rows":[
              {"discord_id":1,"membership":"member","rank":"paladin","completed_months":18,"effective_tenure_date":"2025-06-14"},
              {"discord_id":2,"membership":"member","rank":"duellist","completed_months":2,"effective_tenure_date":"2026-10-15"},
              {"discord_id":3,"membership":"member","rank":None,"completed_months":None,"effective_tenure_date":None},
              {"discord_id":4,"membership":"trial","rank":None,"completed_months":None,"effective_tenure_date":None}]}
        summary=validate_and_summarize(data,"a"*32,now)
        self.assertEqual(summary["compared"],2)
        self.assertEqual(summary["affected_by_cap"],1)
        self.assertEqual(summary["missing_rank_or_tenure"],1)
        self.assertEqual(summary["cap_distribution"]["inquisitor"],1)
        self.assertEqual(summary["missing_trial_primary"],2)
        self.assertNotIn("rows",summary)
        with self.assertRaises(ValueError):
            validate_and_summarize(dict(data,rows=data["rows"]+[data["rows"][0]]),"a"*32,now)
        with self.assertRaises(ValueError):
            validate_and_summarize(data,"b"*32,now)
        with self.assertRaises(ValueError):
            validate_and_summarize(data,"a"*32,now+31)
        data["rows"][0]["completed_months"]=19
        with self.assertRaises(ValueError):
            validate_and_summarize(data,"a"*32,now)

    def test_credential_separation(self):
        self.assertIsNone(settings({}))
        with self.assertRaises(ValueError):
            settings({"CP_COHORT_PILOT_ENABLED":"true","CP_COHORT_PILOT_TOKEN":"a"*64,
                      "CP_CONNECTIVITY_PILOT_TOKEN":"a"*64,"CP_COHORT_PILOT_URL":"https://test.up.railway.app/contributions/cohort-preview"})
