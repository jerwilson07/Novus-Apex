"""Single /rank registration for prelaunch claims, member progress and Council audit."""
import asyncio
import logging
import os
import discord
from discord import app_commands
from contributions_policy import GUILD_ID
from contributions_proof_discord import eligible_roles
from contributions_manual_achievement_discord import rank_tools_view
from contributions_report_commands import configured_report_commands, configured_achievement_service, install_report_commands
from cp_council_rank_pilot import configured_council_handler, install as install_council
from novus_brand_palette import CHAMPAGNE
from novus_roles import COUNCIL_IDS

log=logging.getLogger(__name__)

class PrelaunchRank:
    def __init__(self,achievement_service,council_callback=None):
        self.achievements=achievement_service
        self.council_callback=council_callback

    async def rank(self,interaction):
        await interaction.response.defer(ephemeral=True,thinking=True)
        view=None
        try:
            if interaction.guild_id!=GUILD_ID or interaction.guild is None or interaction.user.bot:
                raise PermissionError("Novus member required")
            fresh=await asyncio.wait_for(interaction.guild.fetch_member(interaction.user.id),timeout=5)
            if (fresh.id==interaction.user.id and not fresh.bot and self.council_callback is not None
                    and {r.id for r in fresh.roles}&COUNCIL_IDS):
                await self.council_callback(interaction,achievement_service=self.achievements,predeferred=True)
                return
            view=rank_tools_view(interaction,self.achievements,member=fresh,can_submit=eligible_roles(fresh) is not None)
        except Exception:
            pass
        if view is None:
            await interaction.followup.send("Achievement submissions are unavailable for your current membership.",ephemeral=True)
            return
        card=discord.Embed(title="NOVUS | Rank Progression",colour=CHAMPAGNE,
            description=("Rank progression is not yet available for your membership. Sync RuneProfile for automatic achievement tracking. "+("Select **Submit Achievement** to upload proof." if getattr(self.achievements,"submissions_open",lambda:True)() else "Achievement submissions and CP gains open January 1, 2027.")))
        await interaction.followup.send(embed=card,view=view,ephemeral=True,allowed_mentions=discord.AllowedMentions.none())

def install_prelaunch(tree,service):
    guild=discord.Object(id=GUILD_ID)
    if tree.get_command("rank",guild=guild) or tree.get_command("rank"):
        raise ValueError("Rank command already registered")
    async def rank(interaction:discord.Interaction):
        await service.rank(interaction)
    tree.add_command(app_commands.Command(name="rank",description="View your rank progression and submit achievements",callback=rank),guild=guild)

def start_isolated_feed(bot,env,service):
    if env.get("CP_MANUAL_WEB_ENABLED")!="true":
        return
    from pathlib import Path
    from contributions_manual_web import configuration,run_isolated_feed
    from contributions_trial_projection import ReadOnlyLedger
    from contributions_reports import ContributionReports
    directory=Path("/data/clan_points")
    config=configuration(env,directory)
    reports=ContributionReports(ReadOnlyLedger(directory/"review.sqlite3"))
    bot._cp_manual_web_task=asyncio.create_task(run_isolated_feed(bot,config,reports,service.load_membership),
        name="cp-manual-council-read")


def install_rank_commands(bot,pb_preview,environ=None):
    """Select one registration; manual-only mode never opens the award ledger."""
    env=os.environ if environ is None else environ
    if env.get("CP_MIGRATION_REVIEW_ENABLED")=="true":
        try:
            from contributions_migration_discord import install as install_migration_review
            install_migration_review(bot.tree,env)
            log.info("Private CP migration authorization available; no execution")
        except Exception:
            log.warning("Private CP migration authorization unavailable; no execution")
    if env.get("CP_MIGRATION_EXECUTION_ENABLED")=="true":
        try:
            from contributions_migration_runtime import install as install_migration_execution
            install_migration_execution(bot,env)
            log.info("Private migration maintenance commands installed; no startup execution")
        except Exception:
            log.warning("Private migration maintenance unavailable; no execution")
    council=None
    try:
        council=configured_council_handler(pb_preview,env)
    except Exception:
        log.warning("Council rank preview configuration unavailable")
    if env.get("CP_RANK_REPORTS_ENABLED")=="true":
        try:
            service=configured_report_commands(GUILD_ID,env,council_callback=council)
            if service is not None:
                install_report_commands(bot.tree,service)
                return "reports"
        except Exception:
            log.warning("CP rank reports unavailable; retaining configured private rank tools")
    if env.get("CP_MANUAL_ACHIEVEMENTS_ENABLED")=="true":
        try:
            achievements=configured_achievement_service(GUILD_ID,env)
            if achievements is not None:
                install_prelaunch(bot.tree,PrelaunchRank(achievements,council))
                try:
                    start_isolated_feed(bot,env,achievements)
                except Exception:
                    log.warning("Manual achievement feed configuration unavailable")
                return "manual"
        except Exception:
            log.warning("Manual achievement capture unavailable; retaining Council preview")
    if council is not None and install_council(bot,pb_preview,handler=council,environ=env):
        return "council"
    return "disabled"


