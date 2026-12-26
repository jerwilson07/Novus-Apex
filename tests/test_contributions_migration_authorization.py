import copy
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
import test_contributions_migration_executor as fixture
from contributions_migration_authorization import issue_staff_review,issue_council_approval,apply_authorized
from contributions_policy import GUILD_ID
from novus_roles import COUNCIL_IDS,STAFF_IDS

class Guild:
    id=GUILD_ID
    def __init__(self):
        self.roles={90:{next(iter(COUNCIL_IDS))},91:{next(iter(STAFF_IDS-COUNCIL_IDS))},
                    10:{next(iter(STAFF_IDS-COUNCIL_IDS))},20:set()}
    async def fetch_member(self,did):
        return NS(id=did,bot=False,guild=self,roles=[NS(id=r) for r in self.roles[did]])
    def interaction(self,did):
        return NS(id=did+999,guild=self,guild_id=self.id,user=NS(id=did,bot=False))

class MigrationAuthorizationTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.fx=fixture.MigrationExecutorTests()
        self.fx.setUp();self.addCleanup(self.fx.doCleanups)
        self.guild=Guild()
        self.key=b"fixture-key-only-0123456789abcdef"
        self.now=int(self.fx.now.timestamp())
        self.keys=list(self.fx.proofs)
    async def review(self,actor=91,keys=None):
        return await issue_staff_review(self.guild.interaction(actor),self.fx.manifest,self.fx.policy,
            cutoff=self.fx.approval["cutoff"],receipt_keys=self.keys if keys is None else keys,
            key=self.key,now=self.now)
    async def authorize(self,reviews,actor=90):
        return await issue_council_approval(self.guild.interaction(actor),self.fx.manifest,self.fx.policy,
            cutoff=self.fx.approval["cutoff"],staff_reviews=reviews,deferred_placement_ids=[20],
            key=self.key,now=self.now)
    async def apply(self,ticket,now=None):
        async def fresh(manifest):
            return self.fx.snapshot,self.fx.proofs
        return await apply_authorized(self.fx.ledger,self.guild,self.fx.manifest,self.fx.policy,ticket=ticket,
            key=self.key,load_fresh_evidence=fresh,now=self.now if now is None else now)
    async def test_complete_authenticated_flow(self):
        ticket=await self.authorize([await self.review()])
        out=await self.apply(ticket)
        self.assertEqual(out["receipts"],32)
        self.assertEqual((await self.apply(ticket))["state"],"already_applied")
    async def test_no_staff_or_self_review(self):
        with self.assertRaises(PermissionError): await self.review(actor=20)
        with self.assertRaises(PermissionError): await self.review(actor=10)
        self.fx.assert_baseline()
    async def test_no_review_overlap_or_partial_or_wrong_council(self):
        good=await self.review()
        for reviews in ([good,good],[await self.review(keys=self.keys[:1])]):
            with self.assertRaises((ValueError,PermissionError)): await self.authorize(reviews)
        with self.assertRaises(PermissionError): await self.authorize([good],actor=91)
        self.fx.assert_baseline()
    async def test_tamper_and_expiry_and_changed_roles(self):
        good=await self.authorize([await self.review()])
        modified=copy.deepcopy(good)
        modified["payload"]["body"]["reviewers"][self.keys[0]]=90
        with self.assertRaises(PermissionError): await self.apply(modified)
        with self.assertRaises(ValueError): await self.apply(good,now=self.now+901)
        self.guild.roles[91]=set()
        with self.assertRaises(PermissionError): await self.apply(good)
        self.fx.assert_baseline()
    async def test_council_authorizer_loses_role(self):
        good=await self.authorize([await self.review()])
        self.guild.roles[90]=set()
        with self.assertRaises(PermissionError): await self.apply(good)
        self.fx.assert_baseline()
