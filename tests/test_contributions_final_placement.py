import copy
from datetime import datetime,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from contributions_final_placement import build_plan,proposal,issue_placement,apply_placement,evaluate,validate_policy
from contributions_migration_executor import digest
from contributions_membership import MembershipSnapshot
from contributions_rank_migration import RankMigration,RANKS
from novus_roles import MEMBER_ROLE_ID,VERIFIED_ROLE_ID
from test_contributions_migration_authorization import Guild
from test_contributions_rank_migration import FakeTransport
import test_contributions_migration_executor as fixture

class FinalPlacementTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.fx=fixture.MigrationExecutorTests()
        self.fx.setUp();self.addCleanup(self.fx.doCleanups)
        self.fx.policy["activation"]["promote"]=True
        self.fx.policy["transition"].update(grandfather=False,preserve_tenure=True,require_cp_all_membership_ranks=True)
        self.fx.manifest["simulation"]["members"][0]["provider_status"]="profile_missing"
        self.fx.manifest["fingerprint"]=digest(self.fx.manifest["simulation"])
        self.fx.approval.update(policy_digest=digest(self.fx.policy),fingerprint=self.fx.manifest["fingerprint"])
        self.ts=int(self.fx.now.timestamp())
        self.doc=copy.deepcopy(self.fx.doc)
        self.doc["rank_evidence"]=[{"discord_id":10,"current_rank":"paladin","completed_months":11,
            "effective_tenure_date":"2026-01-19","held_skill_ranks":[]},
            {"discord_id":20,"current_rank":"knight","completed_months":2,"effective_tenure_date":"2026-10-19","held_skill_ranks":[]},
            {"discord_id":30,"current_rank":"squire","completed_months":None,"held_skill_ranks":[]}]
        self.snapshot=MembershipSnapshot(self.doc,now=self.ts)
        self.batch=self.fx.apply()["batch_id"]
        self.guild=Guild(); self.key=b"fixture-key-only-0123456789abcdef"
        self.roles={r:1000+i for i,r in enumerate(RANKS)}
        self.protected={MEMBER_ROLE_ID,VERIFIED_ROLE_ID,9999}
        self.transport=FakeTransport(self.protected|{self.roles["paladin"]})
        self.journal=RankMigration(Path(self.fx.ledger.path).parent/"ranks.sqlite",self.roles,self.transport)

    def plan(self,snapshot=None):
        return build_plan(self.fx.ledger,self.fx.manifest,self.fx.policy,snapshot or self.snapshot,self.batch,now=self.ts)
    async def ticket(self,allow=True):
        return await issue_placement(self.guild.interaction(90),self.plan(),10,key=self.key,
             allow_lower_rank=allow,approve_prestige=False,now=self.ts)
    async def apply(self,ticket,now=None):
        async def load(batch):
            self.assertEqual(batch,self.batch)
            return self.plan()
        return await apply_placement(self.journal,self.guild,self.fx.policy,ticket=ticket,key=self.key,load_plan=load,now=self.ts if now is None else now)

    async def test_verified_only_lower_rank_uses_actual_lifetime_cp_and_preserved_tenure(self):
        p=self.plan()
        row=proposal(p,10)["row"]
        self.assertEqual(row["lifetime_cp"],self.fx.total+30)
        self.assertEqual(row["completed_months"],11)
        self.assertEqual(row["candidate"],"expert")
        self.assertEqual(row["effective_tenure_date"],"2026-01-19")
        self.assertEqual(p["authorized_role_changes"],0)
        self.assertEqual(p["rows"][1]["holds"],["achievement_evidence"])
        self.assertFalse(self.transport.calls)
        out=await self.apply(await self.ticket())
        self.assertEqual(out["status"],"applied")
        self.assertEqual(self.transport.roles,self.protected|{self.roles["expert"]})
        self.assertEqual(self.fx.ledger.totals(10)["points"],self.fx.total+30)
    async def test_hold_and_lower_approval(self):
        with self.assertRaises(ValueError): proposal(self.plan(),20)
        with self.assertRaises(PermissionError): await self.ticket(False)
        self.assertFalse(self.transport.calls)
    async def test_cp_drift_and_lost_authorizer(self):
        ticket=await self.ticket()
        self.fx.drop("fixture:after")
        with self.assertRaisesRegex(ValueError,"changed"): await self.apply(ticket)
        ticket=await self.ticket()
        self.guild.roles[90]=set()
        with self.assertRaises(PermissionError): await self.apply(ticket)
        self.assertFalse(self.transport.calls)
    async def test_tamper_and_expiry(self):
        ticket=await self.ticket()
        with self.assertRaises(ValueError): await self.apply(ticket,now=self.ts+901)
        ticket["payload"]["body"]["proposal"]["row"]["candidate"]="ascendant"
        with self.assertRaises(PermissionError): await self.apply(ticket)
        self.assertFalse(self.transport.calls)
    async def test_primary_change_or_reversed_batch_blocks(self):
        doc=copy.deepcopy(self.doc)
        doc["links"][0]["primary"]=False;doc["links"][1]["primary"]=True
        with self.assertRaises(ValueError): self.plan(MembershipSnapshot(doc,now=self.ts))
        self.fx.reverse(self.batch)
        with self.assertRaises(ValueError): self.plan()
        self.assertFalse(self.transport.calls)
    async def test_prestige_gate_and_same_primary(self):
        gates=validate_policy(self.fx.policy)
        row=copy.deepcopy(self.snapshot.rank_evidence[10])
        row.update(effective_tenure_date=datetime(2023,12,19).date(),completed_months=36,
                   ca_tier="grandmaster",prestige_wom_id=100,raid_kc={k:100 for k in ("cox_cm","tob_hm","toa_expert","tfa")})
        self.assertEqual(evaluate(gates,row,100,20000,self.ts),("ascendant",None))
        row["prestige_wom_id"]=110
        self.assertEqual(evaluate(gates,row,100,20000,self.ts),(None,"prestige_evidence_unverified"))
        self.assertEqual(evaluate(gates,row,100,3500,self.ts),("knight",None))


class PlacementBatchTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.guild=Guild()
        self.key=b"fixture-key-only-0123456789abcdef"
        self.plan={"batch_id":"a"*64,"policy_digest":"b"*64,"manifest_fingerprint":"c"*64,
                   "authorized_role_changes":0,"rows":[
            {"discord_id":did,"from_rank":"paladin","candidate":"expert","holds":[],
             "lifetime_cp":2000,"completed_months":12} for did in (10,20,30,90)]}

    async def sign(self,ids=None,reviewed=None,allow=True):
        from contributions_final_placement import issue_placement_batch
        return await issue_placement_batch(self.guild.interaction(90),
            self.plan if reviewed is None else reviewed,self.plan,[10,20,30] if ids is None else ids,
            key=self.key,allow_lower_rank=allow,approve_prestige=False)

    async def test_exact_batch_and_independent_signatory(self):
        from contributions_final_placement import open_placement_batch
        ticket=await self.sign()
        _,p=open_placement_batch(ticket,key=self.key,actor=90)
        self.assertEqual([v["row"]["discord_id"] for v in p],[10,20,30])
        with self.assertRaises(PermissionError):open_placement_batch(ticket,key=self.key,actor=91)
        altered=copy.deepcopy(ticket)
        altered["payload"]["body"]["tickets"].pop()
        with self.assertRaises(PermissionError):open_placement_batch(altered,key=self.key,actor=90)
        for ids in ([],[10,10],list(range(1,12))):
            with self.assertRaises(ValueError):await self.sign(ids)
        with self.assertRaises(PermissionError):await self.sign([10,90])
        with self.assertRaises(PermissionError):await self.sign(allow=False)
        reviewed=copy.deepcopy(self.plan)
        reviewed["rows"][0]["lifetime_cp"]+=1
        with self.assertRaises(ValueError):await self.sign(reviewed=reviewed)

    async def test_drift_before_first_write_and_stop_on_interruption(self):
        from unittest.mock import AsyncMock,patch
        from contributions_final_placement import apply_placement_batch
        ticket=await self.sign()
        loader=AsyncMock(return_value=copy.deepcopy(self.plan))
        guard=AsyncMock()
        loader.return_value["rows"][1]["lifetime_cp"]+=1
        kwargs=dict(ticket=ticket,key=self.key,actor=90,load_plan=loader,before_each=guard)
        with patch("contributions_final_placement.apply_placement",new=AsyncMock()) as apply:
            with self.assertRaises(ValueError):await apply_placement_batch(None,self.guild,{},**kwargs)
            apply.assert_not_awaited()
            guard.assert_not_awaited()
        loader.return_value=self.plan
        with patch("contributions_final_placement.apply_placement",
                   new=AsyncMock(side_effect=[{"status":"applied","change_id":"first"},OSError("interrupted")])) as apply:
            out=await apply_placement_batch(None,self.guild,{},**kwargs)
            self.assertEqual(out["status"],"stopped")
            self.assertEqual(out["results"],[{"discord_id":10,"status":"applied","change_id":"first"},
                                             {"discord_id":20,"status":"interrupted_check_journal"}])
            self.assertEqual(out["not_attempted"],[30])
            self.assertEqual(apply.await_count,2)
            self.assertEqual(guard.await_count,2)
