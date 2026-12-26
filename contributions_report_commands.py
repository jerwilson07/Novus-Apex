"""Explicit, read-only Clan Points commands. Never install them at import time."""
import asyncio
import discord
from discord import app_commands
from contributions_policy import GUILD_ID
from contributions_reports import ContributionReports
from novus_brand_palette import BLUE, CHAMPAGNE
from novus_emojis import rank_label, refresh_prestige_rank_icons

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
        lines=[rank_label(progress["next_rank"]),
               f"CP: {req['points']['current']:,} / {req['points']['required']:,}",
               f"Tenure: {req['tenure']['current']} / {req['tenure']['required']} months"]
        ca=req.get("ca")
        if ca:
            current=rank_label(ca["current"])
            lines.append(f"CA: {current} / {rank_label(ca['required'])}")
        names={"cox_cm":"CoX CM","tob_hm":"ToB HM","toa_expert":"ToA Expert","tfa":"TFA"}
        for key,raid in req.get("raids",{}).items():
            current=raid["current"] if raid["current"] is not None else "?"
            lines.append(f"{names[key]}: {current} / {raid['required']} KC")
        if req.get("approval_required"):
            lines.append("Staff approval required")
        else:
            lines.append("Promotion requires all conditions to be met")
        embed.add_field(name="Next Rank",value="\n".join(lines),inline=False)
    return embed

def outstanding_rank_requirements(req):
    """Show only unmet or unknown extra gates; CP and tenure are shown above."""
    lines=[]
    ca=req.get("ca")
    if ca and ca.get("met") is not True:
        current=ca.get("current")
        lines.append(f"• {rank_label(ca['required'],ca=True)} ({rank_label(current,fallback='unverified',ca=True)})")
    names={"cox_cm":"CoX CM","tob_hm":"ToB HM","toa_expert":"ToA Expert","tfa":"TFA"}
    for key,raid in req.get("raids",{}).items():
        if raid.get("remaining")==0:
            continue
        target=raid["required"]
        current,remaining=raid.get("current"),raid.get("remaining")
        if current is None or remaining is None:
            lines.append(f"• {names[key]}: {target:,} KC required (unverified)")
        else:
            lines.append(f"• {names[key]}: {current:,}/{target:,} KC ({remaining:,} remaining)")
    if req.get("approval_required"):
        lines.append("• Staff approval")
    return lines

def rank_embed(profile,*,avatar_url=None):
    """One concise private dashboard. Never present a projected date as guaranteed."""
    def rank_name(value):
        return rank_label(value,fallback="Awaiting verification")
    embed=discord.Embed(title="NOVUS | Rank Progression",colour=discord.Colour(CHAMPAGNE),
        description=f"**{discord.utils.escape_markdown(profile['username'])}**")
    if avatar_url:
        embed.set_thumbnail(url=avatar_url)
    embed.add_field(name="Current Rank",value=rank_name("squire" if profile["membership"]=="trial" else profile.get("current_rank")),inline=True)
    months=profile.get("completed_months")
    days=profile.get("trial_days")
    tenure=(f"{days} day"+("s" if days!=1 else "")+" in current trial" if days is not None else
            f"{months} completed month"+("s" if months!=1 else "") if months is not None else "Awaiting verification")
    extra_days=profile.get("tenure_extra_days")
    if extra_days is not None and months is not None:
        tenure=f"{months} month"+("s" if months!=1 else "")+f", {extra_days} day"+("s" if extra_days!=1 else "")
    embed.add_field(name="Tenure",value=tenure,inline=True)
    embed.add_field(name="Clan Points",value=f"**{profile['lifetime']:,} CP**",inline=False)
    if profile.get("categories"):
        embed.add_field(name="CP Breakdown",value="\n".join(
            f"{name.replace('_',' ').title()} · **{values['lifetime']:,} CP**"
            for name,values in sorted(profile["categories"].items()))+"\n\u200b",inline=False)
    from contributions_rank_bar import progress_bar as bar
    if profile["membership"]=="trial":
        trial=profile.get("trial_progress")
        lines=[]
        if trial:
            n,d=trial["trial_points"],trial["required_trial_points"]
            lines.append(f"**{n:,}/{d:,} trial CP**\n{bar(n,d)}")
            lines.append("CP requirement met" if n>=d else f"{d-n:,} CP remaining")
        else:
            lines.append("Trial CP awaiting verification")
        pathway=profile.get("trial_pathway")
        if pathway:
            lines.append(pathway.replace("_"," ").title()+(" • Complete" if profile["trial_pathway_completed"] else " • Completion pending"))
        else:
            lines.append("Pathway awaiting verification")
        deadline=profile.get("trial_deadline")
        if deadline is not None:
            from contributions_tenure_dates import local_date
            day=local_date(deadline)
            deadline_label="Deadline passed" if profile.get("trial_deadline_expired") else "Deadline"
            lines.append(f"{deadline_label}: {day:%b} {day.day}, {day.year}")
        lines.append("-# Cosmetic and retroactive CP count toward lifetime CP only, not trial graduation.")
        embed.add_field(name="Next Rank • Full Membership",value=rank_label("duellist")+"\n"+"\n".join(lines)+"\n\u200b",inline=False)
        outstanding=[]
        if not profile.get("trial_pathway_completed"):
            outstanding.append("• Assigned trial pathway completion" if pathway else "• Trial pathway verification")
        outstanding.append("• Staff deadline review" if profile.get("trial_deadline_expired") else "• Staff approval")
        embed.add_field(name="Outstanding Requirements",value="\n".join(outstanding)+"\n\u200b",inline=False)
    else:
        progress=profile.get("rank_progress") or {}
        if progress.get("status")=="preview" and progress.get("next_rank"):
            req=progress["next_requirements"]
            cp=req["points"];tenure_req=req["tenure"]
            lines=[f"**{cp['current']:,}/{cp['required']:,} CP**\n{bar(cp['current'],cp['required'])}",
                   ("CP requirement met" if cp["remaining"]==0 else f"{cp['remaining']:,} CP remaining"),
                   f"Tenure: {tenure_req['current']}/{tenure_req['required']} months"]
            if profile.get("tenure_eligible_on") and tenure_req["remaining"]:
                from datetime import date
                eligible_on=date.fromisoformat(profile["tenure_eligible_on"])
                lines.append("Tenure eligible: "+eligible_on.strftime("%b %d, %Y").replace(" 0"," "))
            embed.add_field(name="Next Rank • "+rank_name(progress["next_rank"]),value="\n".join(lines)+"\n\u200b",inline=False)
            outstanding=outstanding_rank_requirements(req)
            if outstanding:
                embed.add_field(name="Outstanding Requirements",value="\n".join(outstanding)+"\n\u200b",inline=False)
    estimate=profile.get("promotion_estimate") or "Awaiting verification"
    projected=profile.get("estimated_eligibility_on")
    if projected:
        from datetime import date
        day=date.fromisoformat(projected)
        eligibility=f"**{day:%B} {day.day}, {day.year}**"
        note="Estimated eligibility"
        if profile.get("estimate_uses_cp_pace") and profile.get("weekly_pace") is not None:
            note+=f" • ~{profile['weekly_pace']:,.0f} CP/week"
        if "may need an extension" in estimate:
            note+=" • May need an extension"
        eligibility+="\n-# "+note
    elif estimate.startswith(("Eligible for staff review","Requirements met","Highest membership rank reached")):
        eligibility=estimate
    elif estimate.startswith("About "):
        # Old internal fixtures may carry an estimate without an exact date.
        eligibility="Pending\n-# "+estimate
    else:
        eligibility="Pending\n-# "+estimate
    embed.add_field(name="Estimated Rank Up",value=eligibility,inline=False)
    return embed

def standings_embed(report):
    title="Monthly" if report["period"]=="monthly" else "Lifetime"
    lines=[f"**{row['rank']}.** <@{row['discord_id']}> · **{row['points']:,} CP**"
           +(" · Trial" if row["membership"]=="trial" else "") for row in report["entries"]]
    embed=discord.Embed(title=f"NOVUS | {title} Contributions",colour=discord.Colour(BLUE),
                        description="\n".join(lines) if lines else "No approved contributions recorded.")
    return embed

class ReportCommands:
    def __init__(self,reports,load_membership,*,achievement_service=None,council_callback=None):
        if not isinstance(reports,ContributionReports) or not callable(load_membership):
            raise TypeError("Trusted report services required")
        self.reports=reports
        self.load_membership=load_membership
        self.achievement_service=achievement_service
        self.council_callback=council_callback

    async def _context(self,interaction):
        if interaction.guild_id!=GUILD_ID or interaction.user.bot:
            raise PermissionError("Novus membership required")
        snapshot=await self.load_membership()
        from datetime import datetime,timezone
        eligible=self.reports._eligible(snapshot,datetime.now(timezone.utc))
        if interaction.user.id not in eligible:
            raise PermissionError("Current eligible membership required")
        if interaction.guild is not None:
            refresh_prestige_rank_icons(interaction.guild.emojis)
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

    def _rank_tools(self,interaction,*,can_submit=True,include_council=False):
        if self.achievement_service is None and self.council_callback is None:
            return {}
        from contributions_manual_achievement_discord import rank_tools_view
        view=rank_tools_view(interaction,self.achievement_service,
            council_callback=self.council_callback if include_council else None,can_submit=can_submit)
        return {} if view is None else {"view":view}

    async def rank(self,interaction):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            snapshot=await self._context(interaction)
            profile=await asyncio.to_thread(self.reports.rank_profile,interaction.user.id,snapshot)
            avatar=getattr(getattr(interaction.user,"display_avatar",None),"url",None)
            embed=rank_embed(profile,avatar_url=avatar)
            if self.achievement_service is not None:
                embed.add_field(name="Achievements",value=("Sync RuneProfile for automatic tracking. "+("Select **Submit Achievement** to upload proof." if getattr(self.achievement_service,"submissions_open",lambda:True)() else "Submit achievements from January 1, 2027.")+" Primary account only; one-time credit."),inline=False)
        except Exception:
            await interaction.followup.send("Rank progress is unavailable for your current membership.",
                ephemeral=True,allowed_mentions=discord.AllowedMentions.none(),**self._rank_tools(interaction,can_submit=False,include_council=True))
            return
        await interaction.followup.send(embed=embed,ephemeral=True,allowed_mentions=discord.AllowedMentions.none(),**self._rank_tools(interaction))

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
           for name in ("rank","contributions")):
        raise ValueError("Clan Points command name already registered")

    async def rank(interaction:discord.Interaction):
        await service.rank(interaction)
    @app_commands.choices(period=[app_commands.Choice(name="Monthly",value="monthly"),
                                  app_commands.Choice(name="Lifetime",value="lifetime")])
    async def contributions(interaction:discord.Interaction,period:str="monthly"):
        await service.contributions(interaction,period)
    tree.add_command(app_commands.Command(name="rank",description="View your personal rank, tenure, Clan Points and promotion progress",callback=rank),guild=guild)
    tree.add_command(app_commands.Command(name="contributions",description="View the Novus Clan Points standings",callback=contributions),guild=guild)


def configured_evidence_loader(guild_id,env):
    """Shared source validation for reports and isolated manual submissions."""
    import os
    import re
    from pathlib import Path
    from contributions_membership import fetch_apex_rank_https
    host=env.get("CP_APEX_EVIDENCE_HTTPS_HOST","")
    url=env.get("CP_APEX_RANK_HTTPS_URL","")
    token=env.get("CP_APEX_EVIDENCE_HTTPS_TOKEN","")
    if (guild_id!=GUILD_ID or not re.fullmatch(r"[a-z0-9-]+\.up\.railway\.app",host)
            or url!="https://"+host+"/contributions/rank-evidence"
            or not re.fullmatch(r"[0-9a-f]{64}",token)
            or token in (env.get("CP_TRIAL_PROJECTION_TOKEN"),env.get("CP_MEMBERSHIP_HTTPS_TOKEN"),env.get("RANKING_REGISTRY_TOKEN"))):
        raise ValueError("Dedicated rank evidence transport required")
    root=Path("/data")
    if not os.path.ismount(root) or (root/"clan_points").is_symlink():
        raise ValueError("Existing persistent CP volume required")
    lock=asyncio.Lock()
    async def load():
        # Refuse a pileup rather than starting concurrent full-roster reads.
        if lock.locked():
            raise ValueError("Rank evidence busy")
        async with lock:
            return await asyncio.to_thread(fetch_apex_rank_https,url,token,expected_host=host)
    return root,load


def configured_manual_membership(guild_id,env):
    """No rank evidence, no award runtime, just current verified primaries."""
    import os,re,time
    from pathlib import Path
    from contributions_membership import fetch_membership_https
    host=env.get("CP_MANUAL_MEMBERSHIP_HOST","")
    url=env.get("CP_MANUAL_MEMBERSHIP_URL","")
    token=env.get("CP_MANUAL_MEMBERSHIP_TOKEN","")
    if (guild_id!=GUILD_ID or host!="novus-sync-production.up.railway.app"
            or url!="https://"+host+"/contributions/membership"
            or not re.fullmatch(r"[0-9a-f]{64}",token)
            or any(token==v for k,v in env.items() if k!="CP_MANUAL_MEMBERSHIP_TOKEN")):
        raise ValueError("Dedicated manual membership transport required")
    root=Path("/data")
    if not os.path.ismount(root) or (root/"clan_points").is_symlink():
        raise ValueError("Existing persistent CP volume required")
    lock=asyncio.Lock()
    snapshot=None
    async def load():
        nonlocal snapshot
        if snapshot is not None and 0<=int(time.time())-snapshot.generated_at<=45:
            return snapshot
        if lock.locked():
            raise ValueError("Membership refresh busy")
        async with lock:
            snapshot=await asyncio.to_thread(fetch_membership_https,url,token,expected_host=host)
            return snapshot
    return root,load


def configured_achievement_service(guild_id,environ=None,*,source=None):
    """Manual proof capture can run before any rank reports or awards."""
    import os
    env=os.environ if environ is None else environ
    if env.get("CP_MANUAL_ACHIEVEMENTS_ENABLED")!="true":
        return None
    from contributions_manual_achievement import AchievementClaims
    from contributions_manual_achievement_discord import AchievementService
    root,load=configured_manual_membership(guild_id,env) if source is None else source
    archive=root/"clan_points"/"manual_achievements.sqlite3"
    if archive.is_symlink() or not archive.parent.is_dir():
        raise ValueError("Private persistent achievement archive required")
    from contributions_achievement_lookup import configured_automatic_lookup
    from datetime import datetime,timezone
    return AchievementService(AchievementClaims(archive),load,configured_automatic_lookup(env),
                              submission_starts_at=datetime(2027,1,1,5,tzinfo=timezone.utc))


def configured_report_commands(guild_id,environ=None,*,council_callback=None):
    """Read-only reports can run without starting the award/recovery worker."""
    import os
    from contributions_trial_projection import ReadOnlyLedger
    env=os.environ if environ is None else environ
    if env.get("CP_RANK_REPORTS_ENABLED")!="true":
        return None
    source=configured_evidence_loader(guild_id,env)
    root,load=source
    reports=ContributionReports(ReadOnlyLedger(root/"clan_points"/"review.sqlite3"))
    achievements=configured_achievement_service(guild_id,env,source=source)
    return ReportCommands(reports,load,achievement_service=achievements,council_callback=council_callback)




