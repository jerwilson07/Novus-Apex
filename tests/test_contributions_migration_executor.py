"""Synthetic IDs, proof references, staff and approval only. No live services."""
import copy
import json
from pathlib import Path
from datetime import datetime,timezone,timedelta
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from contributions_migration_executor import apply_batch, reverse_batch, REWARDS, POLICY_COMMIT, digest
from contributions_migration_ledger_audit import inventory,key_for
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID,stamp
from contributions_review_ledger import ReviewLedger

class MigrationExecutorTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.ledger=ReviewLedger(Path(tmp.name)/"ledger.sqlite")
        self.now=datetime(2026,12,20,0,tzinfo=timezone.utc)
        self.doc={"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,"complete":True,
                  "generated_at":int(self.now.timestamp()),"active_discord_ids":[10,20],
                  "trial_discord_ids":[30],"ineligible_wom_ids":[],
                  "roster":[{"wom_id":did*10,"rsn":"test"+str(did)} for did in [10,11,20,30]],
                  "links":[{"wom_id":100,"discord_id":10,"primary":True},
                           {"wom_id":110,"discord_id":10,"primary":False},
                           {"wom_id":200,"discord_id":20,"primary":True},
                           {"wom_id":300,"discord_id":30,"primary":True}]}
        self.snapshot=MembershipSnapshot(self.doc,now=int(self.now.timestamp()))
        self.staff={90,91}
        self.draft=json.loads((Path(__file__).parent.parent/"contributions_ranking_draft.json").read_text())
        self.policy=copy.deepcopy(self.draft); self.policy["approved"]=True
        self.policy["version"]="approved-fixture-only"; self.policy["activation"]["award"]=True
        # An existing unrelated split drop must survive migration and reversal.
        self.drop("fixture:drop")
        with self.ledger.transaction() as db:
            baseline,_=inventory(db,{10,20},REWARDS,self.policy["fixed_points"])
        self.recs=[{"event_key":key_for(did,item),"discord_id":did,"primary_wom_id":did*10,
                    "achievement":item,"points":cp,"evidence":"provider"}
                   for did in (10,20) for item,cp in REWARDS.items()]
        self.total=sum(REWARDS.values())
        sim={"policy_commit":POLICY_COMMIT,"diagnostic_only":True,"ledger_inventory":baseline,
             "unverified_achievement_credit":"verified_only",
             "receipt_plan":{"policy_commit":POLICY_COMMIT,"diagnostic_only":True,
                             "authorized_awards":0,"receipts":self.recs},
             "members":[{"discord_id":did,"primary_wom_id":did*10,"holds":[] if did==10 else ["achievement_evidence"],
                         "proposed_cp":self.total} for did in (10,20)],
             "summary":{"authorized_awards":0,"authorized_role_changes":0,"receipt_count":32,
                        "receipt_members":2,"proposed_cp":self.total*2}}
        self.manifest={"schema_version":1,"kind":"council_migration_review","approved":False,
                       "executable":False,"simulation":sim,"fingerprint":digest(sim)}
        self.approval={"fingerprint":self.manifest["fingerprint"],"policy_version":self.policy["version"],
                       "policy_digest":digest(self.policy),"cutoff":stamp(self.now-timedelta(days=1)),
                       "approval_ref":"fixture:council-decision","council_actor":90,
                       "reviewers":{r["event_key"]:91 for r in self.recs},"deferred_placement_ids":[20]}
        self.proofs={r["event_key"]:(r["primary_wom_id"],r["achievement"],r["points"],"fixture:"+r["event_key"],int(self.now.timestamp())) for r in self.recs}
        self.rev={"approval_ref":"fixture:rollback","council_actor":90,
                  "reviewers":self.approval["reviewers"].copy(),"reason":"fixture reversal"}
    def drop(self,key):
        self.ledger.submit(key,10,"drops",self.now,{10:30,20:20},"approved-fixture-only","fixture")
        self.ledger.decide(key,"approve:"+key,91,"approve",1,staff_ids=self.staff,
                           active_recipient_ids={10,20},approved_policy_versions={"approved-fixture-only"})
    def apply(self,**changes):
        kw=dict(approval=self.approval,approved_policy=self.policy,staff_ids=self.staff,council_ids={90},
                snapshot=self.snapshot,fresh_proofs=self.proofs,now=self.now)
        kw.update(changes)
        return apply_batch(self.ledger,self.manifest,**kw)
    def reverse(self,batch,**changes):
        return reverse_batch(self.ledger,batch,staff_ids=self.staff,council_ids={90},reversal=changes.get("reversal",self.rev))
    def assert_baseline(self):
        self.assertEqual(self.ledger.totals(10)["points"],30)
        self.assertEqual(self.ledger.totals(20)["points"],20)
    def test_roundtrip_and_replay(self):
        applied=self.apply(); batch=applied["batch_id"]
        self.assertEqual(applied["receipts"],32)
        self.assertEqual(self.apply()["state"],"already_applied")
        self.assertEqual(self.ledger.totals(10)["points"],30+self.total)
        self.assertEqual(self.ledger.totals(20)["points"],20+self.total)
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_unlock_acquisitions").fetchone()[0],0)
        self.assertEqual(self.reverse(batch)["state"],"reversed")
        self.assertEqual(self.reverse(batch)["state"],"already_reversed")
        self.assert_baseline()
        with self.assertRaises(ValueError): self.apply()
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points WHERE direction=-1").fetchone()[0],32)
    def test_fail_closed(self):
        for kw in ({"approved_policy":self.draft},{"fresh_proofs":{}},
                   {"now":self.now+timedelta(seconds=121)},{"staff_ids":{90}},{"council_ids":{91}},
                   {"approval":{**self.approval,"deferred_placement_ids":[]}},
                   {"approval":{**self.approval,"fingerprint":"bad"}}):
            with self.subTest(kw=list(kw)):
                with self.assertRaises((ValueError,PermissionError)): self.apply(**kw)
        self.assert_baseline()
    def test_changed_primary(self):
        doc=copy.deepcopy(self.doc)
        doc["links"][0]["primary"]=False;doc["links"][1]["primary"]=True
        with self.assertRaises(ValueError):
            self.apply(snapshot=MembershipSnapshot(doc,now=int(self.now.timestamp())))
        self.assert_baseline()
    def test_changed_ledger_after_review(self):
        self.drop("fixture:another")
        with self.assertRaisesRegex(ValueError,"Ledger changed"): self.apply()
        self.assertEqual(self.ledger.totals(10)["points"],60)
    def test_mid_batch_failure_is_atomic(self):
        original=self.ledger._decide_in_transaction
        calls=0
        def fail_second(*args,**kwargs):
            nonlocal calls
            calls+=1
            if calls==2: raise RuntimeError("injected failure")
            return original(*args,**kwargs)
        with patch.object(self.ledger,"_decide_in_transaction",side_effect=fail_second):
            with self.assertRaisesRegex(RuntimeError,"injected"): self.apply()
        self.assert_baseline()
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],1)
        batch=self.apply()["batch_id"]; calls=0
        with patch.object(self.ledger,"_decide_in_transaction",side_effect=fail_second):
            with self.assertRaises(RuntimeError): self.reverse(batch)
        self.assertEqual(self.ledger.totals(10)["points"],30+self.total)
        self.reverse(batch);self.assert_baseline()
    def test_exact_sixteen_and_primary_proof(self):
        key=self.recs[0]["event_key"]
        proof=dict(self.proofs); proof[key]=(110,*proof[key][1:])
        with self.assertRaises(ValueError): self.apply(fresh_proofs=proof)
        altered=copy.deepcopy(self.policy)
        altered["transition"]["retroactive_achievement_keys"].append("twisted ancestral kit")
        with self.assertRaisesRegex(ValueError,"whitelist"):
            self.apply(approved_policy=altered,approval={**self.approval,"policy_digest":digest(altered)})
        self.assert_baseline()


    def test_actual_32_receipt_batch_checkpoint_restoration_rehearsal(self):
        import sqlite3
        import shutil
        from contextlib import closing
        from contributions_migration_backup import capture_checkpoint,sha256
        from contributions_manual_achievement import AchievementClaims
        with TemporaryDirectory() as tmp:
            root=Path(tmp);data=root/"clan_points";data.mkdir()
            dest=data/"review.sqlite3"
            with closing(sqlite3.connect(Path(self.ledger.path).resolve().as_uri()+"?mode=ro",uri=True)) as source:
                with closing(sqlite3.connect(dest)) as target:
                    source.backup(target)
            self.ledger=ReviewLedger(dest)
            AchievementClaims(data/"manual_achievements.sqlite3")
            receipt=capture_checkpoint(root,self.manifest["fingerprint"])
            self.assertEqual(receipt["manifest_fingerprint"],self.manifest["fingerprint"])
            backup=data/"migration-checkpoints"/receipt["checkpoint_id"]/"review.sqlite3"
            applied=self.apply()
            self.assertEqual(applied["receipts"],32)
            self.assertEqual(self.ledger.totals(10)["points"],30+self.total)
            self.assertEqual(self.ledger.totals(20)["points"],20+self.total)
            restored=root/"isolated-restore.sqlite3"
            shutil.copyfile(backup,restored)
            scratch=ReviewLedger(restored)
            self.assertEqual(scratch.totals(10)["points"],30)
            self.assertEqual(scratch.totals(20)["points"],20)
            self.assertEqual(sha256(backup),receipt["files"]["review.sqlite3"]["sha256"])
            self.reverse(applied["batch_id"])
            self.assert_baseline()

    def test_verified_only_policy_is_bound_to_manifest_and_approval(self):
        altered=copy.deepcopy(self.policy)
        del altered["transition"]["unverified_achievement_credit"]
        approval={**self.approval,"policy_digest":digest(altered)}
        with self.assertRaisesRegex(ValueError,"credit policy mismatch"):
            self.apply(approved_policy=altered,approval=approval)
        self.assert_baseline()
