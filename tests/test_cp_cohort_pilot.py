import unittest
from datetime import datetime,timezone
from cp_cohort_pilot import validate_and_summarize,settings,summarize_next_gates,read_next_gate_summary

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


class NextGateAuditTests(unittest.TestCase):
    def setUp(self):
        self.now=int(datetime(2026,12,15,23,tzinfo=timezone.utc).timestamp())
        self.nonce="a"*32
        self.data={"schema_version":1,"nonce":self.nonce,"generated_at":self.now,
                   "unresolved_primary":{"member":1,"trial":1},"rows":[
            {"discord_id":11,"membership":"member","rank":"paladin","completed_months":18,"effective_tenure_date":"2025-06-14"},
            {"discord_id":22,"membership":"member","rank":"duellist","completed_months":3,"effective_tenure_date":"2026-09-15"},
            {"discord_id":33,"membership":"member","rank":"inquisitor","completed_months":2,"effective_tenure_date":"2026-10-15"},
            {"discord_id":44,"membership":"member","rank":None,"completed_months":None,"effective_tenure_date":None},
            {"discord_id":55,"membership":"trial","rank":None,"completed_months":None,"effective_tenure_date":None}]}

    def test_current_and_capped_scenarios_hold_missing_identity_and_trial(self):
        result=summarize_next_gates(self.data,self.nonce,self.now,
            {11:{"lifetime":8000},22:{"lifetime":1000},55:{"lifetime":999999},999:{"lifetime":999999}})
        a=result["scenarios"]["retain_current"]
        b=result["scenarios"]["draft_cap"]
        self.assertEqual((a["compared"],a["eligible_preview"],a["not_eligible"],a["additional_evidence_required"]),(3,1,1,1))
        self.assertEqual((a["cp_shortfall"],a["tenure_shortfall"],a["both_shortfalls"]),(1,1,1))
        self.assertEqual((b["compared"],b["eligible_preview"],b["additional_evidence_required"]),(3,2,0))
        self.assertEqual(a["next_rank_distribution"]["templar"],1)
        self.assertEqual(b["next_rank_distribution"]["expert"],2)
        self.assertEqual(result["unresolved_primary_members"],1)
        self.assertEqual(result["unresolved_rank_or_tenure"],1)
        self.assertEqual(result["trials_held_without_episode_evidence"],2)
        self.assertFalse(result["approved"])
        self.assertEqual(result["authorized_role_changes"],[])
        import json
        encoded=json.dumps(result)
        self.assertNotIn("discord_id",encoded)
        self.assertNotIn("effective_tenure_date",encoded)
        self.assertNotIn("999999",encoded)
        with self.assertRaises(ValueError):
            summarize_next_gates(self.data,self.nonce,self.now,{22:{"lifetime":-1}})
        with self.assertRaises(ValueError):
            summarize_next_gates(self.data,self.nonce,self.now+31,{})

    def test_actual_reviewed_ledger_read_is_non_mutating_and_reversals_count(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from contributions_review_ledger import ReviewLedger
        from cp_vecs_profile_pilot import PilotReadOnlyLedger
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            path=root/"clan_points"/"review.sqlite3"
            path.parent.mkdir()
            ledger=ReviewLedger(path)
            at=datetime.fromtimestamp(self.now,timezone.utc)
            for key,points in (("approved",1000),("reversed",2000),("pending",5000)):
                ledger.submit(key,22,"drops",at,{22:points},"fixture","unit-test evidence")
                if key!="pending":
                    ledger.decide(key,"approve:"+key,99,"approve",1,staff_ids={99},
                                  active_recipient_ids={22},approved_policy_versions={"fixture"})
            ledger.decide("reversed","reverse:approved",98,"reverse",1,staff_ids={98},
                          active_recipient_ids={22},reason="Correction")
            before=path.read_bytes()
            with patch("cp_vecs_profile_pilot.inspect_ledger",return_value={"status":"readable_schema"}), \
                 patch("cp_cohort_pilot.time.time",return_value=self.now):
                ro=PilotReadOnlyLedger(root)
                result=read_next_gate_summary(self.data,self.nonce,self.now,ro)
                self.assertEqual(result["scenarios"]["retain_current"]["eligible_preview"],1)
                self.assertEqual(result["scenarios"]["retain_current"]["not_eligible"],2)
                self.assertEqual(result["scenarios"]["retain_current"]["cp_shortfall"],2)
                with self.assertRaises(ValueError):
                    read_next_gate_summary(self.data,self.nonce,self.now,ledger)
            self.assertEqual(path.read_bytes(),before)
