import copy
import time
from unittest import TestCase
from contributions_migration_evidence import reconcile_evidence
from contributions_migration_executor import POLICY_COMMIT,digest
from contributions_migration_ledger_audit import key_for
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID

class EvidenceTests(TestCase):
    def setUp(self):
        self.now=1800000000;self.stamp=self.now-300
        self.snapshot=MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "complete":True,"generated_at":self.now,"active_discord_ids":[10],"trial_discord_ids":[],
            "ineligible_wom_ids":[],"roster":[{"wom_id":100,"rsn":"Main"},{"wom_id":101,"rsn":"Alt"}],
            "links":[{"wom_id":100,"discord_id":10,"primary":True},{"wom_id":101,"discord_id":10,"primary":False}]},now=self.now)
        self.rows=[{"discord_id":10,"wom_id":100,"membership":"member","status":"diagnostic_candidate",
                    "positive_achievements":{"infernal cape":100,"fang ornament kit":100}}]
        self.report={"policy_commit":POLICY_COMMIT,"diagnostic_only":True,"roster_revalidated_at":self.stamp,
                     "summary":{"authorized_role_changes":0,"final_placements":0,"ledger_reconciled":False},"members":self.rows}
        self.receipts=[{"discord_id":10,"primary_wom_id":100,"achievement":item,"points":cp,
                       "event_key":key_for(10,item),"evidence":source}
                      for item,cp,source in (("infernal cape",100,"provider"),("fang ornament kit",100,"both"),
                                            ("ancient fabric",50,"manual"))]
        sim={"policy_commit":POLICY_COMMIT,"diagnostic_only":True,"provider_audit_stamp":self.stamp,
             "receipt_plan":{"audit_stamp":self.stamp,"receipts":self.receipts},"summary":{"receipt_count":3}}
        self.manifest={"approved":False,"executable":False,"simulation":sim,"fingerprint":digest(sim)}
        self.states={10:{"fang ornament kit":"verified","ancient fabric":"verified"}}
        self.refs={key_for(10,item):"fixture:archive:"+item for item in self.states[10]}
    def read(self,**kw):
        args=dict(manifest=self.manifest,snapshot=self.snapshot,report=self.report,
                  manual_states=self.states,manual_refs=self.refs,now=self.now);args.update(kw)
        return reconcile_evidence(**args)
    def test_all_sources_and_refs(self):
        result=self.read()
        self.assertEqual(len(result),3)
        self.assertTrue(result[key_for(10,"infernal cape")][3].startswith("provider:"))
        self.assertIn("manual:",result[key_for(10,"fang ornament kit")][3])
        self.assertTrue(result[key_for(10,"ancient fabric")][3].startswith("manual:"))
        self.assertEqual(result[key_for(10,"ancient fabric")][4],self.now)
    def test_changed_report_and_alternate_account(self):
        for change in ({"wom_id":101},{"positive_achievements":{"fang ornament kit":100}}):
            report=copy.deepcopy(self.report);report["members"][0].update(change)
            with self.assertRaises(ValueError):self.read(report=report)
        with self.assertRaises(ValueError):self.read(report={**self.report,"roster_revalidated_at":self.stamp+1})
    def test_conflicting_or_missing_proof(self):
        with self.assertRaises(ValueError):self.read(manual_refs={})
        with self.assertRaises(ValueError):self.read(manual_states={10:{"fang ornament kit":"denied","ancient fabric":"verified"}})
        with self.assertRaises(ValueError):self.read(manual_states={10:{"fang ornament kit":"verified","ancient fabric":"verified","infernal cape":"verified"}})
    def test_stale_membership_and_changed_manifest(self):
        with self.assertRaises(ValueError):self.read(now=self.now+121)
        with self.assertRaises(ValueError):self.read(manifest={**self.manifest,"fingerprint":"bad"})

    def test_exact_retained_report_expires_for_execution_after_one_day(self):
        # Match report and reviewed manifest exactly; age alone must hold.
        for age,allowed in ((86400,True),(86401,False),(2*86400,False)):
            stamp=self.now-age
            report={**self.report,"roster_revalidated_at":stamp}
            sim=copy.deepcopy(self.manifest["simulation"])
            sim["provider_audit_stamp"]=stamp
            sim["receipt_plan"]["audit_stamp"]=stamp
            manifest={**self.manifest,"simulation":sim,"fingerprint":digest(sim)}
            with self.subTest(age=age):
                if allowed:
                    self.assertEqual(len(self.read(report=report,manifest=manifest)),3)
                else:
                    with self.assertRaisesRegex(ValueError,"audit changed or expired"):
                        self.read(report=report,manifest=manifest)
