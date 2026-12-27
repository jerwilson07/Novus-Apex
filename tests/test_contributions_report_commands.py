import unittest
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock,Mock
import discord
from contributions_report_commands import profile_embed,standings_embed,rank_embed,ReportCommands,install_report_commands
from contributions_reports import ContributionReports
from contributions_policy import GUILD_ID
from novus_emojis import rank_label

class ReportCommandTests(unittest.IsolatedAsyncioTestCase):
    def test_profile_card_uses_approved_totals_and_proposed_progress(self):
        embed=profile_embed({"discord_id":10,"membership":"member","lifetime":250,"monthly":100,
            "categories":{"drops":{"lifetime":250,"monthly":100}},
            "rank_progress":{"status":"preview","next_rank":"duellist","next_requirements":{
                "points":{"current":250,"required":300},"tenure":{"current":1,"required":1}}}})
        self.assertIsNone(embed.footer.text)
        self.assertEqual(embed.fields[0].value,"250")
        self.assertEqual(embed.fields[1].value,"100")
        self.assertIn("250 / 300",embed.fields[-1].value)
        self.assertEqual("Next Rank",embed.fields[-1].name)

    def test_standings_and_empty_state(self):
        embed=standings_embed({"period":"monthly","entries":[
            {"rank":1,"discord_id":10,"points":100,"membership":"member"},
            {"rank":1,"discord_id":20,"points":100,"membership":"trial"}]})
        self.assertIsNone(embed.footer.text)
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
        self.assertIsNone(tree.get_command("rank",guild=discord.Object(id=GUILD_ID)))
        install_report_commands(tree,service)
        self.assertIsNotNone(tree.get_command("rank",guild=discord.Object(id=GUILD_ID)))
        self.assertIsNotNone(tree.get_command("contributions",guild=discord.Object(id=GUILD_ID)))
        self.assertIsNone(tree.get_command("rank"))
        with self.assertRaises(ValueError):
            install_report_commands(tree,service)

    def test_rank_dashboard_member_and_trial(self):
        profile={"username":"Vecs","current_rank":"duellist","completed_months":2,
            "membership":"member","lifetime":650,"weekly_pace":100,
            "promotion_estimate":"About 5 weeks to eligibility",
            "estimated_eligibility_on":"2027-01-18","estimate_uses_cp_pace":True,
            "rank_progress":{"status":"preview","next_rank":"inquisitor","next_requirements":{
                "points":{"current":650,"required":1000,"remaining":350},
                "tenure":{"current":2,"required":3},"approval_required":False}}}
        card=rank_embed(profile)
        fields={f.name:f.value for f in card.fields}
        self.assertIn("Vecs",card.description)
        self.assertEqual(card.title,"NOVUS | Rank Progression")
        self.assertEqual(fields["Current Rank"],rank_label("duellist"))
        self.assertIn("650/1,000",fields["Next Rank • "+rank_label("inquisitor")])
        self.assertIn("🟨"*3+"⬛"*2+"  65%",fields["Next Rank • "+rank_label("inquisitor")])
        self.assertEqual(fields["Tenure"],"2 completed months")
        precise=dict(profile,tenure_extra_days=4)
        self.assertEqual({f.name:f.value for f in rank_embed(precise).fields}["Tenure"],"2 months, 4 days")
        self.assertEqual(fields["Novus Points"],"**650 NP**")
        self.assertIn("January 18, 2027",fields["Estimated Rank Up"])
        self.assertIn("~100 NP/week",fields["Estimated Rank Up"])
        self.assertIsNone(card.footer.text)
        pending=dict(profile,estimated_eligibility_on=None,promotion_estimate="Insufficient recent NP history")
        self.assertIn("Pending",{f.name:f.value for f in rank_embed(pending).fields}["Estimated Rank Up"])
        self.assertNotIn("January 18",{f.name:f.value for f in rank_embed(pending).fields}["Estimated Rank Up"])
        trial=dict(profile,membership="trial",current_rank="trial member",trial_days=8,
            trial_pathway="raid_trial",trial_pathway_completed=True,
            trial_progress={"trial_points":250,"required_trial_points":300})
        fields={f.name:f.value for f in rank_embed(trial).fields}
        self.assertIn(rank_label("duellist"),fields["Next Rank • Full Membership"])
        self.assertIn("250/300",fields["Next Rank • Full Membership"])
        self.assertIn("50 NP remaining",fields["Next Rank • Full Membership"])
        self.assertEqual(fields["Current Rank"],rank_label("squire"))
        self.assertEqual(fields["Tenure"],"8 days in current trial")
        self.assertIn("Cosmetic and retroactive NP count toward lifetime NP only",fields["Next Rank • Full Membership"])
        met=dict(trial,trial_progress={"trial_points":350,"required_trial_points":300})
        met_fields={f.name:f.value for f in rank_embed(met).fields}
        self.assertIn("NP requirement met",met_fields["Next Rank • Full Membership"])
        self.assertNotIn("0 NP remaining",met_fields["Next Rank • Full Membership"])
        self.assertIn("Staff approval",met_fields["Outstanding Requirements"])
        member_met=dict(profile,rank_progress={"status":"preview","next_rank":"inquisitor","next_requirements":{
            "points":{"current":1100,"required":1000,"remaining":0},
            "tenure":{"current":2,"required":3},"approval_required":False}})
        completed={f.name:f.value for f in rank_embed(member_met).fields}["Next Rank • "+rank_label("inquisitor")]
        self.assertIn("NP requirement met",completed)
        self.assertIn("Tenure: 2/3 months",completed)
        self.assertIn("650 NP",fields["Novus Points"])
        from datetime import datetime,timezone
        expired=dict(trial,trial_deadline=datetime(2026,12,18,18,tzinfo=timezone.utc),
            trial_deadline_expired=True,trial_pathway_completed=False,estimated_eligibility_on=None,
            promotion_estimate="Trial deadline passed; staff review required")
        fields={f.name:f.value for f in rank_embed(expired).fields}
        self.assertIn("Deadline passed",fields["Next Rank • Full Membership"])
        self.assertIn("Staff deadline review",fields["Outstanding Requirements"])
        self.assertIn("staff review required",fields["Estimated Rank Up"])

    async def test_rank_rejects_foreign_guild_privately(self):
        reports=ContributionReports.__new__(ContributionReports)
        loader=AsyncMock()
        service=ReportCommands(reports,loader)
        interaction=Obj(guild_id=GUILD_ID+1,user=Obj(id=10,bot=False),
            response=Obj(defer=AsyncMock()),followup=Obj(send=AsyncMock()))
        await service.rank(interaction)
        loader.assert_not_awaited()
        self.assertTrue(interaction.followup.send.call_args.kwargs["ephemeral"])

    def test_outstanding_requirements_exclude_completed_gates(self):
        from contributions_report_commands import outstanding_rank_requirements
        req={"ca":{"current":"elite","required":"master","met":False},
             "raids":{"cox_cm":{"current":18,"required":25,"remaining":7},
                      "tob_hm":{"current":30,"required":25,"remaining":0},
                      "toa_expert":{"current":None,"required":25,"remaining":None}},
             "approval_required":True}
        result="\n".join(outstanding_rank_requirements(req))
        self.assertIn(rank_label("master",ca=True),result)
        self.assertIn("7 remaining",result)
        self.assertIn("unverified",result)
        self.assertIn("Staff approval",result)
        self.assertNotIn("ToB HM",result)
        self.assertEqual(outstanding_rank_requirements({"ca":{"met":True},"raids":{"cox_cm":{"remaining":0}}}),[])


    def test_configured_rank_reports_disabled_and_requires_exact_scope(self):
        from contributions_report_commands import configured_report_commands
        from unittest.mock import patch
        self.assertIsNone(configured_report_commands(GUILD_ID,{}))
        env={"CP_RANK_REPORTS_ENABLED":"true","CP_APEX_EVIDENCE_HTTPS_HOST":"test.up.railway.app",
            "CP_APEX_RANK_HTTPS_URL":"https://test.up.railway.app/contributions/rank-evidence",
            "CP_APEX_EVIDENCE_HTTPS_TOKEN":"a"*64}
        with patch("contributions_trial_projection.ReadOnlyLedger") as ledger:
            for gid,config in ((GUILD_ID+1,env),(GUILD_ID,dict(env,CP_TRIAL_PROJECTION_TOKEN="a"*64)),
                (GUILD_ID,dict(env,CP_APEX_RANK_HTTPS_URL="https://wrong.up.railway.app/contributions/rank-evidence"))):
                with self.assertRaises(ValueError):
                    configured_report_commands(gid,config)
            with patch("os.path.ismount",return_value=False):
                with self.assertRaises(ValueError):
                    configured_report_commands(GUILD_ID,env)
            ledger.assert_not_called()

