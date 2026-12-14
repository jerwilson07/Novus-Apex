"""Explicit, read-only Clan Points commands. Never install them at import time."""
import asyncio
import discord
from discord import app_commands
from contributions_policy import GUILD_ID
from contributions_reports import ContributionReports
from novus_brand_palette import BLUE

def profile_embed(profile):
    embed=discord.Embed(title="NOVUS | Clan Points",colour=discord.Colour(BLUE),
        description=f"<@{profile['discord_id']}> · "+("Trial Member" if profile["membership"]=="trial" else "Member"))
    embed.add_field(name="Lifetime CP",value=f"{profile['lifetime']:,}",inline=True)
    embed.add_field(name="This month",value=f"{profile['monthly']:,}",inline=True)
    if profile["categories"]:
        embed.add_field(name="Contributions",value="\n".join(
            f"{name.replace('_',' ').title()} · **{values['lifetime']:,} CP**"
            for name,values in sorted(profile["categories"].items())),inline=False)
    progress=profile.get("rank_progress")
    if progress and progress.get("status")=="preview" and progress.get("next_rank"):
        req=progress["next_requirements"]
        lines=[progress["next_rank"].title(),
               f"CP: {req['points']['current']:,} / {req['points']['required']:,}",
               f"Tenure: {req['tenure']['current']} / {req['tenure']['required']} months"]
        ca=req.get("ca")
        if ca:
            current=ca["current"].title() if ca["current"] else "Unverified"
            lines.append(f"CA: {current} / {ca['required'].title()}")
        names={"cox_cm":"CoX CM","tob_hm":"ToB HM","toa_expert":"ToA Expert","tfa":"TFA"}
        for key,raid in req.get("raids",{}).items():
            current=raid["current"] if raid["current"] is not None else "?"
            lines.append(f"{names[key]}: {current} / {raid['required']} KC")
        if req.get("approval_required"):
            lines.append("Staff approval required")
        else:
            lines.append("Proposed requirements; no automatic promotion")
        embed.add_field(name="Next rank (proposed)",value="\n".join(lines),inline=False)
    embed.set_footer(text="Approved contributions only")
    return embed

def standings_embed(report):
    title="Monthly" if report["period"]=="monthly" else "Lifetime"
    lines=[f"**{row['rank']}.** <@{row['discord_id']}> · **{row['points']:,} CP**"
           +(" · Trial" if row["membership"]=="trial" else "") for row in report["entries"]]
    embed=discord.Embed(title=f"NOVUS | {title} Contributions",colour=discord.Colour(BLUE),
                        description="\n".join(lines) if lines else "No approved contributions recorded.")
    embed.set_footer(text="Current eligible members and trials · Approved contributions only")
    return embed

class ReportCommands:
    def __init__(self,reports,load_membership):
        if not isinstance(reports,ContributionReports) or not callable(load_membership):
            raise TypeError("Trusted report services required")
        self.reports=reports
        self.load_membership=load_membership

    async def _context(self,interaction):
        if interaction.guild_id!=GUILD_ID or interaction.user.bot:
            raise PermissionError("Novus membership required")
        snapshot=await self.load_membership()
        from datetime import datetime,timezone
        eligible=self.reports._eligible(snapshot,datetime.now(timezone.utc))
        if interaction.user.id not in eligible:
            raise PermissionError("Current eligible membership required")
        return snapshot

    async def points(self,interaction):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            snapshot=await self._context(interaction)
            row=(snapshot.rank_evidence or {}).get(interaction.user.id,{})
            profile=await asyncio.to_thread(self.reports.profile,interaction.user.id,snapshot,
                rank=row.get("current_rank"),completed_months=row.get("completed_months"),
                ca_tier=row.get("ca_tier"),raid_kc=row.get("raid_kc"))
            embed=profile_embed(profile)
        except Exception:
            await interaction.followup.send("Clan Points are unavailable for your current membership.",ephemeral=True)
            return
        await interaction.followup.send(embed=embed,ephemeral=True,allowed_mentions=discord.AllowedMentions.none())

    async def contributions(self,interaction,period="monthly"):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            snapshot=await self._context(interaction)
            report=await asyncio.to_thread(self.reports.standings,snapshot,period=period)
            embed=standings_embed(report)
        except Exception:
            await interaction.followup.send("Contributions are unavailable for your current membership.",ephemeral=True)
            return
        await interaction.followup.send(embed=embed,ephemeral=True,allowed_mentions=discord.AllowedMentions.none())

def install_report_commands(tree,service):
    """Explicit future installation only; caller controls sync and activation."""
    if not isinstance(service,ReportCommands):
        raise TypeError("Trusted command service required")
    guild=discord.Object(id=GUILD_ID)
    if any(tree.get_command(name,guild=guild) is not None or tree.get_command(name) is not None
           for name in ("points","contributions")):
        raise ValueError("Clan Points command name already registered")

    async def points(interaction:discord.Interaction):
        await service.points(interaction)
    @app_commands.choices(period=[app_commands.Choice(name="Monthly",value="monthly"),
                                  app_commands.Choice(name="Lifetime",value="lifetime")])
    async def contributions(interaction:discord.Interaction,period:str="monthly"):
        await service.contributions(interaction,period)
    tree.add_command(app_commands.Command(name="points",description="View your approved Clan Points",callback=points),guild=guild)
    tree.add_command(app_commands.Command(name="contributions",description="View the Novus Clan Points standings",callback=contributions),guild=guild)
