from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from cp_role_preflight import live_role_preflight,ORDER
from contributions_policy import GUILD_ID
from novus_roles import CP_TENURE_ROLE_IDS

class Role:
    def __init__(self,rid,name,pos):
        self.id=rid;self.name=name;self.pos=pos;self.managed=False;self.permissions=NS(administrator=False)
    def is_default(self):return False
    def __lt__(self,other):return self.pos<other.pos

class Guild:
    id=GUILD_ID
    def __init__(self):
        self.roles=[Role(CP_TENURE_ROLE_IDS[name],name,i) for i,name in enumerate(ORDER)]
        self.roles.append(Role(100,"apex",50))
        self.member=NS(id=99,bot=True,guild=self,roles=[NS(id=100)],guild_permissions=NS(manage_roles=True))
    async def fetch_roles(self):return self.roles
    async def fetch_member(self,did):return self.member

class RolePreflightTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.guild=Guild();self.bot=NS(user=NS(id=99),get_guild=lambda _:self.guild)
    async def test_read_only(self):
        result=await live_role_preflight(self.bot)
        self.assertEqual(result["roles_verified"],9)
        self.assertEqual(result["role_writes"],0)
    async def test_missing_or_renamed_role_or_privileged(self):
        self.guild.roles[0].name="wrong"
        with self.assertRaises(PermissionError):await live_role_preflight(self.bot)
        self.guild.roles[0].name="squire";self.guild.roles[0].permissions.administrator=True
        with self.assertRaises(PermissionError):await live_role_preflight(self.bot)
    async def test_bot_hierarchy_and_order(self):
        self.guild.roles[-1].pos=7
        with self.assertRaises(PermissionError):await live_role_preflight(self.bot)
        self.guild.roles[-1].pos=50;self.guild.roles[0].pos=6.5
        with self.assertRaises(ValueError):await live_role_preflight(self.bot)
    async def test_permission(self):
        self.guild.member.guild_permissions.manage_roles=False
        with self.assertRaises(PermissionError):await live_role_preflight(self.bot)
