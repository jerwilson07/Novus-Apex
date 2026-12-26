from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
import time
from contributions_discord_rank_transport import DiscordRankTransport,launch_catalogue,EXISTING,verify_authority_receipt
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID
from novus_roles import MEMBER_ROLE_ID,VERIFIED_ROLE_ID,COUNCIL_IDS

class Role:
    def __init__(self,i,name,position):
        self.id=i;self.name=name;self.position=position;self.managed=False
        self.permissions=NS(administrator=False)
    def is_default(self):return False
    def __lt__(self,other):return self.position<other.position

class Guild:
    id=GUILD_ID
    def __init__(self,ids):
        self.roles=[Role(i,k,n) for n,(k,i) in enumerate(ids.items())]
        self.roles.extend([Role(900,"bot",100),Role(901,"other",1)])
        self.member_roles={MEMBER_ROLE_ID,VERIFIED_ROLE_ID,EXISTING["squire"],next(iter(COUNCIL_IDS)),901}
        self.calls=[]
    async def fetch_roles(self):return self.roles
    async def fetch_member(self,did):
        if did==99:return NS(id=99,guild=self,bot=True,roles=[NS(id=900)],guild_permissions=NS(manage_roles=True))
        async def add(role,**kwargs):self.calls.append(("add",role.id,kwargs));self.member_roles.add(role.id)
        async def remove(role,**kwargs):self.calls.append(("remove",role.id,kwargs));self.member_roles.remove(role.id)
        return NS(id=did,guild=self,bot=False,roles=[NS(id=i) for i in self.member_roles],add_roles=add,remove_roles=remove)

class TransportTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.ids=launch_catalogue()
        self.guild=Guild(self.ids);self.owned=False
        async def snapshot():
            now=int(time.time())
            return MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
                "complete":True,"generated_at":now,"active_discord_ids":[10],"trial_discord_ids":[],
                "ineligible_wom_ids":[],"roster":[{"wom_id":100,"rsn":"fixture"}],
                "links":[{"wom_id":100,"discord_id":10,"primary":True}]},now=now)
        async def owns():return self.owned
        self.transport=DiscordRankTransport(self.guild,99,self.ids,snapshot,owns)
    async def test_preflight_has_no_write(self):
        self.assertEqual(await self.transport.preflight(),{"verified":9,"mutations":0})
        self.assertFalse(self.guild.calls)
    async def test_handoff_required_and_narrow_roles(self):
        with self.assertRaises(PermissionError):
            await self.transport.add(10,self.ids["duellist"],"fixture")
        self.owned=True
        with self.assertRaises(PermissionError):
            await self.transport.remove(10,MEMBER_ROLE_ID,"fixture")
        await self.transport.add(10,self.ids["duellist"],"fixture")
        await self.transport.remove(10,self.ids["squire"],"fixture")
        self.assertEqual([(a,r) for a,r,_ in self.guild.calls],
                         [("add",self.ids["duellist"]),("remove",self.ids["squire"])])
        self.assertTrue(all(kw["atomic"] for _,_,kw in self.guild.calls))
        self.assertTrue({MEMBER_ROLE_ID,VERIFIED_ROLE_ID,901}<=self.guild.member_roles)
    async def test_confirmed_departure_or_rank_drift_blocks_write(self):
        from novus_roles import TRIAL_MEMBER_ROLE_ID,CLAN_FRIEND_ROLE_ID
        from unittest.mock import patch
        self.owned=True
        original=self.guild.fetch_member
        for remove,add in ((MEMBER_ROLE_ID,None),(VERIFIED_ROLE_ID,None),
                           (None,TRIAL_MEMBER_ROLE_ID),(None,CLAN_FRIEND_ROLE_ID),
                           (self.ids["squire"],self.ids["expert"])):
            with self.subTest(remove=remove,add=add):
                self.guild.member_roles={MEMBER_ROLE_ID,VERIFIED_ROLE_ID,self.ids["squire"]}
                reads=0
                async def changed(did):
                    nonlocal reads
                    if did==10:
                        reads+=1
                        if reads==2:
                            if remove is not None:self.guild.member_roles.discard(remove)
                            if add is not None:self.guild.member_roles.add(add)
                    return await original(did)
                with patch.object(self.guild,"fetch_member",side_effect=changed):
                    with self.assertRaisesRegex(PermissionError,"changed before write"):
                        await self.transport.add(10,self.ids["duellist"],"fixture")
                self.assertFalse(self.guild.calls)

    async def test_hierarchy_and_permission_drift(self):
        self.owned=True
        self.guild.roles[0].position=101
        with self.assertRaises(PermissionError):await self.transport.preflight()
        self.guild.roles[0].position=0
        self.guild.roles[0].permissions.administrator=True
        with self.assertRaises(PermissionError):await self.transport.add(10,self.ids["duellist"],"fixture")
        self.assertFalse(self.guild.calls)
    async def test_pinned_upper_mapping(self):
        self.assertEqual({r:self.ids[r] for r in ("templar","sovereign","ascendant")},
                         {"templar":1581963954723356773,"sovereign":1581964662847836160,"ascendant":1581964748151324762})
        for bad in ({},{"templar":1001,"sovereign":1001,"ascendant":1003},
                    {"templar":MEMBER_ROLE_ID,"sovereign":1002,"ascendant":1003}):
            with self.assertRaises(ValueError):launch_catalogue(bad)
    async def test_authority_receipt_exact_and_fresh(self):
        d={"schema_version":1,"guild_id":GUILD_ID,"nonce":"fixture","generated_at":100,
           "owner":"apex","legacy_tenure_writes":False}
        self.assertTrue(verify_authority_receipt(d,"fixture",110))
        self.assertFalse(verify_authority_receipt({**d,"owner":"hold"},"fixture",110))
        self.assertFalse(verify_authority_receipt({**d,"legacy_tenure_writes":True},"fixture",110))
        with self.assertRaises(ValueError):verify_authority_receipt(d,"other",110)
        with self.assertRaises(ValueError):verify_authority_receipt(d,"fixture",116)
