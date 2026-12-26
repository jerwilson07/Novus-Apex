import unittest
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock, patch
import discord
from contributions_policy import GUILD_ID
from contributions_reports import ContributionReports
from contributions_report_commands import ReportCommands, configured_achievement_service
from contributions_rank_router import install_rank_commands, PrelaunchRank
from contributions_manual_achievement_discord import rank_tools_view
from novus_roles import MEMBER_ROLE_ID, VERIFIED_ROLE_ID, STAFF_IDS, COUNCIL_IDS

def person(id=10,roles=(),bot=False):
    return Obj(id=id,bot=bot,roles=[Obj(id=r) for r in roles])

def interaction(member,*,fresh=None,guild_id=GUILD_ID):
    return Obj(guild_id=guild_id,user=member,guild=Obj(fetch_member=AsyncMock(return_value=member if fresh is None else fresh)),
        response=Obj(defer=AsyncMock(),send_message=AsyncMock()),followup=Obj(send=AsyncMock()))

def labels(view):
    return [b.label for b in view.children]

def make_bot():
    return Obj(tree=discord.app_commands.CommandTree(discord.Client(intents=discord.Intents.none())))

class RankRouterTests(unittest.IsolatedAsyncioTestCase):
    async def test_manual_only_has_one_command_no_ledger_or_standings(self):
        bot=make_bot()
        with patch("contributions_rank_router.configured_council_handler",return_value=None), \
             patch("contributions_rank_router.configured_achievement_service",return_value=Obj()) as configure, \
             patch("contributions_rank_router.configured_report_commands") as reports:
            mode=install_rank_commands(bot,AsyncMock(),{"CP_MANUAL_ACHIEVEMENTS_ENABLED":"true"})
            self.assertEqual(mode,"manual")
            self.assertIsNotNone(bot.tree.get_command("rank",guild=discord.Object(id=GUILD_ID)))
            self.assertIsNone(bot.tree.get_command("contributions",guild=discord.Object(id=GUILD_ID)))
            self.assertIsNone(bot.tree.get_command("rank"))
            configure.assert_called_once()
            reports.assert_not_called()

    async def test_prelaunch_role_gate_and_reviewer_without_primary(self):
        service=Obj(picker=AsyncMock(),queue=AsyncMock())
        council=AsyncMock()
        prelaunch=PrelaunchRank(service,council)
        user=person(roles=(MEMBER_ROLE_ID,VERIFIED_ROLE_ID))
        i=interaction(user)
        await prelaunch.rank(i)
        view=i.followup.send.await_args.kwargs["view"]
        self.assertEqual(labels(view),["Submit Achievement"])
        self.assertIsNone(i.followup.send.await_args.kwargs["embed"].footer.text)
        await view.children[0].callback(i)
        service.picker.assert_awaited_once_with(i,user.id)
        self.assertTrue(i.followup.send.await_args.kwargs["ephemeral"])
        staff=person(roles=(next(iter(COUNCIL_IDS)),))
        i=interaction(staff)
        await prelaunch.rank(i)
        council.assert_awaited_once_with(i,achievement_service=service,predeferred=True)
        i.response.defer.assert_awaited_once()
        i.followup.send.assert_not_awaited()
        self.assertEqual(council.await_count,1)
        for invalid in (interaction(user,guild_id=GUILD_ID+1),
                        interaction(user,fresh=person()),
                        interaction(user,fresh=person(id=99,roles=(MEMBER_ROLE_ID,VERIFIED_ROLE_ID)))):
            await prelaunch.rank(invalid)
            self.assertNotIn("view",invalid.followup.send.await_args.kwargs)

    async def test_report_failure_preserves_council_even_if_profile_missing(self):
        council=AsyncMock()
        reports=ReportCommands(ContributionReports.__new__(ContributionReports),AsyncMock(side_effect=ValueError("unavailable")),
            council_callback=council)
        staff=person(roles=(next(iter(COUNCIL_IDS)),))
        i=interaction(staff)
        await reports.rank(i)
        view=i.followup.send.await_args.kwargs["view"]
        self.assertEqual(labels(view),["Rank Progress"])
        await view.children[0].callback(i)
        council.assert_awaited_once_with(i)
        self.assertIsNone(rank_tools_view(interaction(person()),None,council_callback=council))

    async def test_live_rank_tools_do_not_open_a_second_progress_screen(self):
        council=AsyncMock()
        claims=Obj(picker=AsyncMock(),queue=AsyncMock())
        reports=ReportCommands(ContributionReports.__new__(ContributionReports),AsyncMock(),
            achievement_service=claims,council_callback=council)
        staff=person(roles=(MEMBER_ROLE_ID,VERIFIED_ROLE_ID,next(iter(COUNCIL_IDS))))
        view=reports._rank_tools(interaction(staff))["view"]
        self.assertEqual(labels(view),["Submit Achievement","Review Achievements"])

    async def test_report_configuration_failure_falls_back_to_council(self):
        bot=make_bot()
        council=AsyncMock()
        async def callback(interaction:discord.Interaction):
            await council(interaction)
        with patch("contributions_rank_router.configured_council_handler",return_value=callback), \
             patch("contributions_rank_router.configured_report_commands",side_effect=ValueError("not ready")):
            mode=install_rank_commands(bot,AsyncMock(),{"CP_RANK_REPORTS_ENABLED":"true"})
            self.assertEqual(mode,"council")
            self.assertIsNotNone(bot.tree.get_command("rank",guild=discord.Object(id=GUILD_ID)))
            self.assertIsNone(bot.tree.get_command("contributions",guild=discord.Object(id=GUILD_ID)))

    async def test_disabled_is_noop(self):
        bot=make_bot()
        self.assertEqual(install_rank_commands(bot,AsyncMock(),{}),"disabled")
        self.assertIsNone(bot.tree.get_command("rank",guild=discord.Object(id=GUILD_ID)))
        with patch("contributions_report_commands.configured_evidence_loader") as load:
            self.assertIsNone(configured_achievement_service(GUILD_ID,{}))
            load.assert_not_called()
