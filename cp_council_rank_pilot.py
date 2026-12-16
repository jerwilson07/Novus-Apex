"""Founder/Council self-service rank simulation; no ledger writes or role mutations."""
import asyncio
import json
import os
import re
import secrets
import logging
from datetime import date,datetime,timezone,timedelta
from math import ceil,isfinite
from pathlib import Path
import aiohttp
import discord
from discord import app_commands
from novus_roles import COUNCIL_IDS
from contributions_policy import GUILD_ID
from contributions_membership import MembershipSnapshot
from contributions_reports import ContributionReports
from contributions_ranking_preview import load_draft, preview_member_progress
from contributions_report_commands import outstanding_rank_requirements
from cp_vecs_profile_pilot import PilotReadOnlyLedger, score_achievements
from cp_cohort_pilot import unique
from contributions_tenure_dates import anniversary,local_date
from novus_brand_palette import CHAMPAGNE
from novus_emojis import EMOJIS, rank_label, refresh_prestige_rank_icons

log=logging.getLogger(__name__)
PATH="/contributions/council-rank-preview"

def allowed(interaction):
    return (interaction.guild_id==GUILD_ID and not interaction.user.bot
            and bool({r.id for r in getattr(interaction.user,"roles",[])} & COUNCIL_IDS))

def validate_document(document,nonce,did):
    if not isinstance(document,dict) or set(document)!={"nonce","snapshot","evidence"} or document["nonce"]!=nonce:
        raise ValueError("Invalid Council profile envelope")
    snapshot=MembershipSnapshot(document["snapshot"])
    if snapshot.active_members!={did} or snapshot.active_trials or snapshot.ineligible or len(snapshot.identities)!=1:
        raise ValueError("Unexpected Council profile identity")
    if not snapshot.rank_evidence or did not in snapshot.rank_evidence:
        raise ValueError("Missing rank evidence")
    return snapshot,document["evidence"]

async def fetch_profile(url,token,did):
    nonce=secrets.token_hex(16)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=35),trust_env=False) as session:
        async with session.get(url,allow_redirects=False,headers={"Authorization":"Bearer "+token,
            "X-Novus-Probe-Nonce":nonce,"X-Novus-Council-User":str(did),"Accept":"application/json","Cache-Control":"no-store"}) as response:
            if response.status!=200 or response.content_type!="application/json":
                raise ValueError("Council profile unavailable")
            if "no-store" not in {v.strip().lower() for v in response.headers.get("Cache-Control","").split(",")}:
                raise ValueError("Unsafe cache control")
            raw=bytearray()
            async for chunk in response.content.iter_chunked(2048):
                raw.extend(chunk)
                if len(raw)>32768:
                    raise ValueError("Profile response too large")
    return validate_document(json.loads(raw,object_pairs_hook=unique),nonce,did)

def achievement_label(key):
    if key in ("master ca","grandmaster ca"):
        return rank_label(key.removesuffix(" ca"),ca=True)
    return {"master ca":"Master CA","grandmaster ca":"Grandmaster CA",
            "dizana's quiver":"Dizana's Quiver","jalrek-jad":"JalRek-Jad",
            "blorva":"Blorva"}.get(key,key.title().replace(" Of "," of "))

def estimated_rank_up(req,profile,snapshot_row,*,complete,today=None):
    """Later of verified tenure anniversary and recurring-earned-CP forecast.
    Retroactive credit reduces the CP gap but never contributes to weekly pace.
    A partial simulation or unverified additional gate cannot give a date.
    """
    if not complete:
        return "Awaiting complete CP evidence"
    if outstanding_rank_requirements({**req,"approval_required":False}):
        return "Pending CA / raid KC requirements"
    today=today or local_date(datetime.fromisoformat(profile["as_of"]) if profile.get("as_of") else datetime.now(timezone.utc))
    start=snapshot_row.get("effective_tenure_date")
    if isinstance(start,str):
        start=date.fromisoformat(start)
    if req["tenure"]["remaining"] and type(start) is not date:
        return "Awaiting verified tenure date"
    tenure_date=anniversary(start,req["tenure"]["required"]) if type(start) is date else today
    remaining=req["points"]["remaining"]
    cp_date=today
    if remaining:
        pace=profile.get("weekly_pace")
        if type(pace) not in (int,float) or not isfinite(pace) or pace<=0:
            return "Pending"
        try:
            cp_date=today+timedelta(days=ceil(remaining*7/pace))
        except (OverflowError,ValueError):
            return "Pending"
    estimate=max(today,tenure_date,cp_date)
    label=estimate.strftime("%b %d, %Y").replace(" 0"," ")
    if req.get("approval_required"):
        label+=" • subject to staff approval"
    return label

def render(profile,board,achievement,snapshot_row,avatar,section="overview"):
    name=discord.utils.escape_markdown(profile["username"])
    pb=board["cp"] if board is not None else None
    ach=achievement["cp"] if achievement is not None else None
    complete=pb is not None and ach is not None
    total=(pb or 0)+(ach or 0)
    total_label=f"{total:,} CP" if complete else f"{total:,} CP (partial)"
    e=discord.Embed(title="NOVUS | "+{"overview":"Rank Progression","breakdown":"CP Breakdown","achievements":"Achievements & Cosmetics","pbs":"Personal Bests"}[section],
        colour=discord.Colour(CHAMPAGNE),description=f"**{name}**")
    if avatar:
        e.set_thumbnail(url=avatar)
    def field(label,value,inline=False):
        e.add_field(name=label,value=value,inline=inline)
    if section=="overview":
        field("Current Rank",rank_label(profile.get("current_rank")),True)
        months=profile.get("completed_months")
        field("Simulated Clan Points",f"**{total_label}**")
        tier=achievement.get("ca_tier") if achievement else None
        progress=preview_member_progress(profile.get("current_rank"),months,total,verified_active=True,ca_tier=tier.lower() if tier else None)
        if progress.get("next_rank"):
            req=progress["next_requirements"]
            cp=req["points"]; ten=req["tenure"]
            cp_status=(f"{EMOJIS['neoncheck']} CP requirement met" if cp["remaining"]==0 and complete else
                       f"{cp['remaining']:,} CP remaining" if complete else "Partial evidence")
            filled=min(10,max(0,int(cp["fraction"]*10)))
            pct=min(100,max(0,int(cp["fraction"]*100)))
            bar="▰"*filled+"▱"*(10-filled)
            lines=[f"**{cp['current']:,} / {cp['required']:,} CP**",
                   f"{bar}  {pct}%"+(" (partial)" if not complete else ""),
                   cp_status,
                   f"Tenure: **{ten['current']} / {ten['required']} months**"]
            lines.extend(outstanding_rank_requirements(req))
            field("Next Rank",rank_label(progress["next_rank"])+"\n"+"\n".join(lines))
            field("Estimated Rank Up",estimated_rank_up(req,profile,snapshot_row,complete=complete))
        if not complete:
            field("Evidence status","Some sources are unavailable. Missing evidence is not zero.")
    elif section=="breakdown":
        field("Simulated Total",f"**{total_label}**")
        ca=sum(x["cp"] for x in achievement["items"] if x["achievement"] in ("master ca","grandmaster ca")) if achievement else None
        for label,value in (("Combat Achievements",ca),("Personal Bests",pb),("Cosmetics & Unlocks",ach-ca if ach is not None else None)):
            field(label,f"{value:,} CP" if value is not None else "Unavailable")
        field("Awarded CP",f"{profile['lifetime']:,} CP (not included in simulation)")
        pace=profile.get("weekly_pace")
        field("Recent CP Pace",f"~{pace:,.0f} CP/week" if pace is not None else "Insufficient recent history")
    elif section=="achievements":
        if achievement is None:
            field("RuneProfile","Evidence unavailable. Try /rank again later.")
        else:
            field("Verified Preview",f"**{ach:,} CP**")
            ca_keys=("master ca","grandmaster ca")
            ca=[x for key in ca_keys for x in achievement["items"] if x["achievement"]==key]
            cosmetics=[x for x in achievement["items"] if x["achievement"] not in ca_keys]
            for label,rows in (("Combat Achievements",ca),("Cosmetics & Unlocks",cosmetics)):
                if rows:
                    field(label+" • "+f"{sum(x['cp'] for x in rows):,} CP","\n".join(
                        f"{achievement_label(x['achievement'])} • **{x['cp']:,} CP**" for x in rows))
            if not ca and not cosmetics:
                field("Unlocks","No qualifying unlocks observed.")
            missing=achievement["unverified_unlocks"]
            if missing:
                field("Not verified",", ".join(achievement_label(x) for x in missing))
    else:
        if board is None:
            field("PB board","Evidence unavailable.")
        else:
            field("Simulated PB CP",f"**{pb:,} CP**")
            items=board["items"]
            lines=[]
            for n,suffix in ((1,"st"),(2,"nd"),(3,"rd"),(4,"th"),(5,"th")):
                count=sum(x["place"]==n for x in items)
                points=sum(x["cp"] for x in items if x["place"]==n)
                icon=EMOJIS.get(f"pb{n}","")
                label=f"{icon} {n}{suffix}".strip()
                lines.append(f"{label} • {count} placement"+("s" if count!=1 else "")+f" • **{points:,} CP**")
            field("Placements","\n".join(lines))
    e.set_footer(text="Council Pilot • Simulation only")
    return e

class RankView(discord.ui.View):
    def __init__(self,owner,renderer,section="overview"):
        super().__init__(timeout=300)
        self.owner=owner
        self.renderer=renderer
        if section=="overview":
            b=discord.ui.Button(label="View Breakdown",style=discord.ButtonStyle.secondary)
            async def breakdown(interaction):
                await self.show(interaction,"breakdown")
            b.callback=breakdown
            self.add_item(b)
        else:
            s=discord.ui.Select(placeholder="View CP breakdown",options=[discord.SelectOption(label=label,value=value,default=section==value) for label,value in (
                ("CP Overview","breakdown"),("Achievements & Cosmetics","achievements"),("Personal Bests","pbs"))])
            async def choose(interaction):
                await self.show(interaction,s.values[0])
            s.callback=choose
            self.add_item(s)
            b=discord.ui.Button(label="Back to Rank",style=discord.ButtonStyle.secondary)
            async def back(interaction):
                await self.show(interaction,"overview")
            b.callback=back
            self.add_item(b)
    async def interaction_check(self,interaction):
        if interaction.user.id!=self.owner or not allowed(interaction):
            await interaction.response.send_message("This private Council preview is not available to you.",ephemeral=True)
            return False
        return True
    async def show(self,interaction,section):
        await interaction.response.edit_message(embed=self.renderer(section),view=RankView(self.owner,self.renderer,section))
        self.stop()

def install(bot,pb_preview):
    if os.environ.get("CP_COUNCIL_RANK_PILOT_ENABLED")!="true":
        return False
    base=os.environ.get("CP_COHORT_PILOT_URL","")
    token=os.environ.get("CP_COHORT_PILOT_TOKEN","")
    if not re.fullmatch(r"https://[a-z0-9-]+\.up\.railway\.app/contributions/cohort-preview",base) or not re.fullmatch(r"[0-9a-f]{64}",token):
        raise ValueError("Council preview configuration missing")
    url=base.removesuffix("/contributions/cohort-preview")+PATH
    guild=discord.Object(id=GUILD_ID)
    if bot.tree.get_command("rank",guild=guild) or bot.tree.get_command("rank"):
        raise ValueError("Rank command already registered")
    lock=asyncio.Lock()
    @app_commands.checks.cooldown(1,45.0,key=lambda i:i.user.id)
    async def rank(interaction:discord.Interaction):
        if not allowed(interaction):
            await interaction.response.send_message("Rank preview is currently limited to Founder and Council.",ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True,thinking=True)
        if lock.locked():
            await interaction.followup.send("Another preview is loading. Try again shortly.",ephemeral=True)
            return
        try:
            async with lock:
                did=interaction.user.id
                snapshot,evidence=await fetch_profile(url,token,did)
                profile=await asyncio.to_thread(ContributionReports(PilotReadOnlyLedger(Path("/data"))).rank_profile,did,snapshot)
                policy=load_draft()
                achievement=board=None
                if evidence is not None:
                    try:
                        achievement=score_achievements(evidence,policy,expected_name=profile["username"])
                    except Exception:
                        log.warning("Council rank RuneProfile evidence unavailable")
                try:
                    board=await pb_preview(GUILD_ID,did)
                    if board["policy_version"]!=policy["version"]:
                        board=None
                except Exception:
                    log.warning("Council rank PB evidence unavailable")
                member=await interaction.guild.fetch_member(did)
                if not ({r.id for r in member.roles}&COUNCIL_IDS):
                    raise PermissionError("Council role changed")
                missing_icons=refresh_prestige_rank_icons(interaction.guild.emojis)
                log.info("Council rank prestige icons resolved=%s missing=%s",3-len(missing_icons),",".join(missing_icons) or "none")
                def renderer(section):
                    return render(profile,board,achievement,snapshot.rank_evidence[did],str(member.display_avatar.url),section)
                await interaction.followup.send(embed=renderer("overview"),view=RankView(did,renderer),ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
                log.info("Council rank preview rendered pb=%s achievement=%s",board is not None,achievement is not None)
        except Exception as exc:
            log.warning("Council rank preview withheld reason=%s",type(exc).__name__)
            await interaction.followup.send("Your verified membership, rank or tenure evidence is unavailable. No points have been changed.",ephemeral=True)
    cmd=app_commands.Command(name="rank",description="View your private Council rank and Clan Points preview",callback=rank)
    @cmd.error
    async def on_error(interaction,error):
        if isinstance(error,app_commands.CommandOnCooldown):
            await interaction.response.send_message("Please wait before requesting another rank preview.",ephemeral=True)
        else:
            log.warning("Council rank interaction failed")
    bot.tree.add_command(cmd,guild=guild)
    log.info("Council rank pilot registered")
    return True
