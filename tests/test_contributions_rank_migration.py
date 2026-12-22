from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from contributions_policy import GUILD_ID
from contributions_migration_executor import digest
from contributions_rank_migration import RankMigration,RANKS,read_rank_journal,restore_recorded_rank
from novus_roles import MEMBER_ROLE_ID,VERIFIED_ROLE_ID,COUNCIL_IDS

class FakeTransport:
    def __init__(self,roles):
        self.roles=set(roles);self.calls=[];self.fail=None;self.wid=100
    async def observe(self,did):
        return {"guild_id":GUILD_ID,"discord_id":did,"primary_wom_id":self.wid,
                "bot":False,"role_ids":set(self.roles)}
    async def add(self,did,r,reason):
        self.calls.append(("add",r));self.roles.add(r)
        if self.fail=="add":raise TimeoutError("response lost")
    async def remove(self,did,r,reason):
        self.calls.append(("remove",r));self.roles.discard(r)
        if self.fail=="remove":raise TimeoutError("response lost")

class RankMigrationTests(IsolatedAsyncioTestCase):
    def setUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup);self.path=Path(t.name)/"roles.sqlite"
        self.catalogue={rank:1000+i for i,rank in enumerate(RANKS)}
        self.old=self.catalogue["duellist"];self.new=self.catalogue["inquisitor"]
        self.protected={MEMBER_ROLE_ID,VERIFIED_ROLE_ID,next(iter(COUNCIL_IDS)),98765}
        self.api=FakeTransport(self.protected|{self.old})
        self.service=RankMigration(self.path,self.catalogue,self.api)
        self.p={"discord_id":10,"primary_wom_id":100,"from_rank":"duellist","to_rank":"inquisitor",
                "final":True,"holds":[]}
        self.policy={"version":"approved-fixture","approved":True,"activation":{"promote":True}}
        self.a={"placement_digest":digest(self.p),"policy_digest":digest(self.policy),
                "council_actor":90,"approval_ref":"fixture","allow_lower_rank":False}
    async def apply(self,p=None,a=None):
        return await self.service.apply(self.p if p is None else p,approved_policy=self.policy,
            approval=self.a if a is None else a,staff={90},council={90})
    async def reverse(self,cid):
        return await self.service.reverse(cid,reversal={"change_id":cid,"council_actor":90,"approval_ref":"fixture-reverse"},
            staff={90},council={90})
    async def test_apply_and_reverse_preserve_staff_member_and_other_roles(self):
        result=await self.apply();self.assertEqual(self.api.roles,self.protected|{self.new})
        self.assertEqual((await self.apply())["status"],"already_applied")
        self.api.roles.add(22222)
        cid=result["change_id"];await self.reverse(cid)
        self.assertEqual(self.api.roles,self.protected|{self.old,22222})
        self.assertEqual((await self.reverse(cid))["status"],"already_reversed")
        self.assertEqual(self.api.calls,[("add",self.new),("remove",self.old),("add",self.old),("remove",self.new)])
        with self.assertRaises(ValueError):await self.apply()
    async def test_lost_add_response_is_recoverable_after_restart(self):
        self.api.fail="add"
        with self.assertRaises(TimeoutError):await self.apply()
        self.assertEqual(self.api.roles,self.protected|{self.old,self.new})
        self.api.fail=None;self.service=RankMigration(self.path,self.catalogue,self.api)
        result=await self.apply();self.assertEqual(result["status"],"applied")
        self.assertEqual(self.api.calls,[("add",self.new),("remove",self.old)])
    async def test_lost_remove_response_and_reversal(self):
        self.api.fail="remove"
        with self.assertRaises(TimeoutError):await self.apply()
        self.api.fail=None;result=await self.apply()
        self.api.fail="remove"
        with self.assertRaises(TimeoutError):await self.reverse(result["change_id"])
        self.api.fail=None
        self.assertEqual((await self.reverse(result["change_id"]))["status"],"reversed")
        self.assertEqual(self.api.roles,self.protected|{self.old})
    async def test_provisional_held_or_lower_without_explicit_approval(self):
        for change in ({"final":False},{"holds":["evidence"]},{"to_rank":"squire"}):
            p={**self.p,**change}
            with self.assertRaises((ValueError,PermissionError)):
                await self.apply(p,{**self.a,"placement_digest":digest(p)})
        self.assertFalse(self.api.calls)
    async def test_lower_rank_requalification_preserves_other_roles(self):
        p={**self.p,"to_rank":"squire"}
        a={**self.a,"placement_digest":digest(p),"allow_lower_rank":True}
        with self.assertRaises(PermissionError):
            await self.apply(p,a)
        self.policy["transition"]={"grandfather":False,"preserve_tenure":True,
                                   "require_cp_all_membership_ranks":True}
        a["policy_digest"]=digest(self.policy)
        await self.apply(p,a)
        self.assertEqual(self.api.roles,self.protected|{self.catalogue["squire"]})
        self.assertEqual(self.api.calls,[("add",self.catalogue["squire"]),("remove",self.old)])
    async def test_primary_or_rank_drift_holds_without_mutation(self):
        self.api.wid=101
        with self.assertRaises(ValueError):await self.apply()
        self.api.wid=100;self.api.roles.add(self.catalogue["expert"])
        with self.assertRaises(ValueError):await self.apply()
        self.assertFalse(self.api.calls)
    async def test_incomplete_apply_can_be_reversed(self):
        self.api.fail="add"
        with self.assertRaises(TimeoutError):await self.apply()
        self.api.fail=None
        with self.service._transaction() as db:
            cid=db.execute("SELECT change_id FROM rank_migration_changes").fetchone()[0]
        await self.reverse(cid)
        self.assertEqual(self.api.roles,self.protected|{self.old})
    async def test_process_lock_refuses_race(self):
        other=RankMigration(self.path,self.catalogue,self.api)
        async with self.service._exclusive():
            with self.assertRaises(BlockingIOError):
                await other.apply(self.p,approved_policy=self.policy,approval=self.a,staff={90},council={90})
        self.assertFalse(self.api.calls)

    async def test_read_only_journal_and_scoped_recovery_after_interrupt(self):
        missing=self.path.parent/"missing.sqlite"
        with self.assertRaises(ValueError):read_rank_journal(missing)
        self.assertFalse(missing.exists())
        self.assertEqual(read_rank_journal(self.path),[])
        self.api.fail="add"
        with self.assertRaises(TimeoutError):await self.apply()
        self.api.fail=None
        rows=read_rank_journal(self.path)
        self.assertEqual(len(rows),1)
        row=rows[0]
        self.assertEqual((row["status"],row["from_rank"],row["to_rank"]),("prepared","duellist","inquisitor"))
        self.assertEqual(self.api.roles,self.protected|{self.old,self.new})
        args={"actor":90,"member_id":10,"expected_rank":"duellist","policy":self.policy}
        for change in ({"actor":10},{"member_id":11},{"expected_rank":"squire"},
                       {"policy":{**self.policy,"version":"other"}}):
            with self.assertRaises((PermissionError,ValueError)):
                await restore_recorded_rank(self.service,row["change_id"],**{**args,**change})
        self.assertEqual(self.api.calls,[("add",self.new)])
        # Interrupted restoration retries use the original operator identity.
        self.api.fail="remove"
        with self.assertRaises(TimeoutError):
            await restore_recorded_rank(self.service,row["change_id"],**args)
        self.api.fail=None
        self.assertEqual(read_rank_journal(self.path)[0]["status"],"reversing")
        with self.assertRaises(ValueError):
            await restore_recorded_rank(self.service,row["change_id"],**{**args,"actor":91})
        self.assertEqual((await restore_recorded_rank(self.service,row["change_id"],**args))["status"],"reversed")
        self.assertEqual((await restore_recorded_rank(self.service,row["change_id"],**args))["status"],"already_reversed")
        self.assertEqual(self.api.roles,self.protected|{self.old})
