import unittest
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock,Mock
import discord
from contributions_report_commands import profile_embed,standings_embed,ReportCommands,install_report_commands
from contributions_reports import ContributionReports
from contributions_policy import GUILD_ID

class ReportCommandTests(unittest.IsolatedAsyncioTestCase):
    def test_profile_card_uses_approved_totals_and_proposed_progress(self):
        embed=profile_embed({"discord_id":10,"membership":"member","lifetime":250,"monthly":100,
            "categories":{"drops":{"lifetime":250,"monthly":100}},
            "rank_progress":{"status":"preview","next_rank":"duellist","next_requirements":{
                "points":{"current":250,"required":300},"tenure":{"current":1,"required":1}}}})
        self.assertEqual(embed.fields[0].value,"250")
        self.assertEqual(embed.fields[1].value,"100")
        self.assertIn("250 / 300",embed.fields[-1].value)
        self.assertIn("proposed",embed.fields[-1].name.lower())

    def test_standings_and_empty_state(self):
        embed=standings_embed({"period":"monthly","entries":[
            {"rank":1,"discord_id":10,"points":100,"membership":"member"},
            {"rank":1,"discord_id":20,"points":100,"membership":"trial"}]})
        self.assertIn("**1.** <@10>",embed.description)
        self.assertIn("**1.** <@20>",embed.description)
        self.assertIn("Trial",embed.description)
        self.assertEqual(standings_embed({"period":"lifetime","entries":[]}).description,
                         "No approved contributions recorded.")

    async def test_foreign_guild_rejected_without_loading_membership(self):
        reports=ContributionReports.__new__(ContributionReports)
        loader=AsyncMock()
        service=ReportCommands(reports,loader)
        interaction=Obj(guild_id=GUILD_ID+1,user=Obj(id=10,bot=False),
                        response=Obj(defer=AsyncMock()),followup=Obj(send=AsyncMock()))
        await service.points(interaction)
        loader.assert_not_awaited()
        self.assertTrue(interaction.followup.send.call_args.kwargs["ephemeral"])

    async def test_commands_are_explicit_and_guild_scoped(self):
        service=ReportCommands(ContributionReports.__new__(ContributionReports),AsyncMock())
        tree=discord.app_commands.CommandTree(discord.Client(intents=discord.Intents.none()))
        self.assertIsNone(tree.get_command("points",guild=discord.Object(id=GUILD_ID)))
        install_report_commands(tree,service)
        self.assertIsNotNone(tree.get_command("points",guild=discord.Object(id=GUILD_ID)))
        self.assertIsNotNone(tree.get_command("contributions",guild=discord.Object(id=GUILD_ID)))
        self.assertIsNone(tree.get_command("points"))
        with self.assertRaises(ValueError):
            install_report_commands(tree,service)
