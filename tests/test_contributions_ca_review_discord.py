"""Staff CA review must originate from a recent complete private ranking audit."""
import unittest
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace as S
from unittest.mock import AsyncMock,Mock,patch

import discord
from discord.ext import commands

from contributions_ca_review_discord import complete_ca_audit,private_staff_channel,CAAuditContext,install_ca_review
from novus_channels import GUILD_ID,MOD_CHAT_ID,SYNC_BOT_ID
from novus_roles import STAFF_IDS


class CAAuditContextTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        now=datetime(2026,12,18,15,tzinfo=timezone.utc)
        self.now=now
        self.staff_id=99
        self.staff_role=Mock(spec=discord.Role)
        self.staff_role.id=min(STAFF_IDS)
        self.staff_role.is_bot_managed.return_value=False
        self.staff_role.permissions=discord.Permissions.none()
        self.default_role=Mock(spec=discord.Role)
        self.default_role.id=GUILD_ID
        self.default_role.is_bot_managed.return_value=False
        self.default_role.permissions=discord.Permissions.none()
        self.guild=S(id=GUILD_ID,chunked=True,me=S(id=1),default_role=self.default_role,
                     roles=[self.default_role,self.staff_role])
        self.reviewer=S(id=self.staff_id,bot=False,roles=[self.default_role,self.staff_role],
                        guild=self.guild,guild_permissions=discord.Permissions.none())
        self.guild.members=[self.reviewer]
        self.guild.get_member=lambda i:self.reviewer if i==self.staff_id else None
        self.channel=Mock(spec=discord.TextChannel)
        self.channel.id=MOD_CHAT_ID
        self.channel.guild=self.guild
        self.channel.overwrites_for.return_value=discord.PermissionOverwrite(view_channel=False)
        self.channel.permissions_for.side_effect=lambda target:discord.Permissions(view_channel=target is self.staff_role or target is self.reviewer)
        self.channel.overwrites={self.staff_role:discord.PermissionOverwrite(view_channel=True)}
        e=discord.Embed(title="NOVUS | Daily Audit")
        e.set_footer(text="December 18, 2026")
        e.add_field(name="Combat Achievement Audit",value="new rank grants require CP eligibility")
        self.message=S(id=101,guild=self.guild,channel=self.channel,
                       author=S(id=SYNC_BOT_ID,bot=True),webhook_id=None,
                       created_at=now,embeds=[e])
        self.channel.fetch_message=AsyncMock(return_value=self.message)
        self.guild.fetch_channel=AsyncMock(return_value=self.channel)
        self.guild.fetch_member=AsyncMock(return_value=self.reviewer)
        self.interaction=S(guild=self.guild,guild_id=GUILD_ID,channel_id=MOD_CHAT_ID,user=self.reviewer)

    def test_audit_source_and_age(self):
        self.assertTrue(complete_ca_audit(self.message,now=self.now))
        self.assertFalse(complete_ca_audit(self.message,now=self.now+timedelta(hours=49)))
        self.message.webhook_id=123
        self.assertFalse(complete_ca_audit(self.message,now=self.now))
        self.message.webhook_id=None
        self.message.embeds[0].title="NOVUS | Daily Audit (Incomplete)"
        self.assertFalse(complete_ca_audit(self.message,now=self.now))
        self.message.embeds[0].title="NOVUS | Daily Audit"
        self.message.embeds[0].set_field_at(0,name="Combat Achievement Audit",value="legacy mode")
        self.assertFalse(complete_ca_audit(self.message,now=self.now))

    def test_private_channel_rejects_ordinary_member(self):
        self.assertTrue(private_staff_channel(self.channel,self.guild))
        other=S(id=55,bot=False,roles=[self.default_role],guild_permissions=discord.Permissions.none())
        self.guild.members.append(other)
        self.channel.permissions_for.side_effect=lambda target:discord.Permissions(view_channel=target in (self.reviewer, self.staff_role,other))
        self.assertFalse(private_staff_channel(self.channel,self.guild))
        self.guild.members.remove(other)
        self.guild.chunked=False
        self.assertFalse(private_staff_channel(self.channel,self.guild))

    async def test_guard_rechecks_original_staff_and_message(self):
        env={"CP_CA_STAFF_REVIEW_ENABLED":"true"}
        context=CAAuditContext(self.interaction,self.message.id,environ=env)
        with patch("contributions_ca_review_discord.complete_ca_audit",wraps=lambda message:complete_ca_audit(message,now=self.now)):
            self.assertTrue(await context.check(self.interaction))
            self.reviewer.roles=[self.default_role]
            self.assertFalse(await context.check(self.interaction))
            self.reviewer.roles=[self.default_role,self.staff_role]
            self.message.author.id=555
            self.assertFalse(await context.check(self.interaction))
        env["CP_CA_STAFF_REVIEW_ENABLED"]="false"
        self.assertFalse(await context.check(self.interaction))

    async def test_context_menu_registration_is_explicit_and_guild_scoped(self):
        bot=commands.Bot(command_prefix="!",intents=discord.Intents.none())
        self.assertIsNone(install_ca_review(bot,S(),environ={}))
        self.assertIsNone(install_ca_review(bot,None,environ={"CP_CA_STAFF_REVIEW_ENABLED":"true"}))
        cmd=install_ca_review(bot,S(),environ={"CP_CA_STAFF_REVIEW_ENABLED":"true"})
        self.assertEqual(cmd.name,"Review CA Rank")
        self.assertEqual(bot.tree.get_commands(),[])
        self.assertIn(cmd,bot.tree.get_commands(guild=discord.Object(id=GUILD_ID)))
        await bot.close()
