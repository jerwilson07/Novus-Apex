"""Founder/Council self-service rank simulation; no ledger writes or role mutations."""
import asyncio
import json
import os
import re
import secrets
import time
import logging
from datetime import date,datetime,timezone,timedelta
from math import ceil,isfinite
from pathlib import Path
import aiohttp
import discord
from discord import app_commands
from novus_roles import COUNCIL_IDS, STAFF_IDS
from contributions_proof_discord import eligible_roles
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
from achievement_sprites import with_achievement_icon
from contributions_rank_bar import progress_bar
from contributions_manual_achievement import validate_achievement_policy

log=logging.getLogger(__name__)
PATH="/contributions/council-rank-preview"
AUDIT_PATH="/contributions/council-evidence-audit"
EVIDENCE_ISSUES={
    "primary_missing":"No linked primary. Confirm /rsn and WOM ownership.",
    "primary_ambiguous":"Multiple primary links. Verify the intended primary.",
    "primary_invalid":"Primary is missing a valid WOM ID.",
    "primary_outside_roster":"Linked primary is not in the current WOM clan roster.",
    "primary_not_eligible":"Primary is not in the verified membership snapshot.",
    "primary_link_conflict":"WOM primary is linked more than once. Verify account ownership.",
    "rank_missing_or_ambiguous":"No unique tenure rank role. Verify the held rank.",
    "tenure_unverified":"No verified effective tenure date.",
    "tenure_evidence_unavailable":"Tenure records could not be read.",
    "trial_episode_missing":"No current trial episode.",
    "trial_episode_ambiguous":"Multiple active trial episode records.",
    "trial_episode_invalid":"Invalid trial episode identity.",
    "trial_primary_mismatch":"Trial episode does not match the linked WOM primary.",
    "trial_start_unverified":"Trial start was not observed as a role event.",
    "trial_pathway_unverified":"Trial pathway is missing or unverified.",
    "trial_timestamp_invalid":"Trial timing evidence is invalid or in the future.",
    "trial_deadline_unverified":"Trial deadline could not be verified.",
    "trial_extension_ambiguous":"Conflicting trial extensions.",
    "trial_window_expired":"Current verified trial window has expired.",
    "trial_evidence_unavailable":"Trial timing records could not be read.",
}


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

def validate_audit_document(document,nonce,now):
    if (not isinstance(document,dict) or set(document)!={"schema_version","nonce","generated_at","issues"}
            or type(document["schema_version"]) is not int or document["schema_version"]!=1
            or document["nonce"]!=nonce or type(document["generated_at"]) is not int
            or not 0<=now-document["generated_at"]<=30
            or not isinstance(document["issues"],list) or len(document["issues"])>2000):
        raise ValueError("Invalid evidence audit envelope")
    seen=set()
    for issue in document["issues"]:
        if (not isinstance(issue,dict) or set(issue)!={"discord_id","membership","issue"}
                or type(issue["discord_id"]) is not int or not 0<issue["discord_id"]<=2**64-1
                or issue["membership"] not in ("member","trial")
                or not isinstance(issue["issue"],str) or issue["issue"] not in EVIDENCE_ISSUES
                or (issue["issue"].startswith("trial_") and issue["membership"]!="trial")
                or (issue["issue"].startswith(("rank_","tenure_")) and issue["membership"]!="member")):
            raise ValueError("Invalid evidence audit issue")
        key=(issue["discord_id"],issue["issue"])
        if key in seen:
            raise ValueError("Duplicate evidence audit issue")
        seen.add(key)
    return document["issues"]


async def fetch_evidence_audit(url,token,did):
    nonce=secrets.token_hex(16)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25),trust_env=False) as session:
        async with session.get(url,allow_redirects=False,headers={"Authorization":"Bearer "+token,
            "X-Novus-Probe-Nonce":nonce,"X-Novus-Council-User":str(did),"Accept":"application/json","Cache-Control":"no-store"}) as response:
            if response.status!=200 or response.content_type!="application/json":
                raise ValueError("Council evidence audit unavailable")
            if "no-store" not in {v.strip().lower() for v in response.headers.get("Cache-Control","").split(",")}:
                raise ValueError("Unsafe cache control")
            raw=bytearray()
            async for chunk in response.content.iter_chunked(2048):
                raw.extend(chunk)
                if len(raw)>256*1024:
                    raise ValueError("Evidence audit too large")
    return validate_audit_document(json.loads(raw,object_pairs_hook=unique),nonce,int(time.time()))



AUDIT_PAGE_SIZE=8

def audit_page_count(issues):
    return max(1,ceil(len(issues)/AUDIT_PAGE_SIZE))


def audit_embed(issues,page=0):
    pages=audit_page_count(issues)
    if not 0<=page<pages:
        raise ValueError("Invalid audit page")
    e=discord.Embed(title="NOVUS | Ranking Evidence Audit",colour=discord.Colour(CHAMPAGNE))
    if not issues:
        e.description="No unresolved primary, rank, tenure or trial-window evidence in the current eligible cohort."
    else:
        e.description=f"**{len(issues)} unresolved evidence record"+("s" if len(issues)!=1 else "")+"**"
        sorted_issues=sorted(issues,key=lambda x:(x["membership"],x["discord_id"],x["issue"]))
        shown=sorted_issues[page*AUDIT_PAGE_SIZE:(page+1)*AUDIT_PAGE_SIZE]
        for kind,label in (("member","Full Members"),("trial","Trial Members")):
            rows=[x for x in shown if x["membership"]==kind]
            if rows:
                e.add_field(name=label,value="\n".join(f"<@{x['discord_id']}> · {EVIDENCE_ISSUES[x['issue']]}" for x in rows),inline=False)
    e.set_footer(text=f"Council only · Page {page+1}/{pages} · No roles or points changed")
    return e


async def fresh_council(interaction,owner):
    if not allowed(interaction) or interaction.user.id!=owner or interaction.guild is None:
        return False
    try:
        member=await asyncio.wait_for(interaction.guild.fetch_member(owner),timeout=5)
        return member.id==owner and not member.bot and bool({r.id for r in member.roles}&COUNCIL_IDS)
    except Exception:
        return False


class EvidenceAuditView(discord.ui.View):
    def __init__(self,owner,issues,page,renderer,audit_loader,loaded_at=None,rank_actions=None):
        super().__init__(timeout=180)
        self.owner=owner
        self.issues=tuple(issues)
        self.page=page
        self.renderer=renderer
        self.audit_loader=audit_loader
        self.rank_actions=rank_actions
        self.loaded_at=time.monotonic() if loaded_at is None else loaded_at
        for delta,label in ((-1,"Previous"),(1,"Next")):
            target=page+delta
            b=discord.ui.Button(label=label,style=discord.ButtonStyle.secondary,
                               disabled=not 0<=target<audit_page_count(self.issues))
            async def move(interaction,target=target):
                await self.show_page(interaction,target)
            b.callback=move
            self.add_item(b)
        if renderer is not None:
            b=discord.ui.Button(label="Back to Rank",style=discord.ButtonStyle.secondary)
            async def back(interaction):
                await interaction.response.edit_message(embed=renderer("overview"),
                    view=RankView(owner,renderer,audit_loader=audit_loader,rank_actions=self.rank_actions),allowed_mentions=discord.AllowedMentions.none())
                self.stop()
            b.callback=back
            self.add_item(b)

    async def interaction_check(self,interaction):
        if time.monotonic()-self.loaded_at>180 or not await fresh_council(interaction,self.owner):
            await interaction.response.send_message("Evidence audit expired or unavailable. Run /rank again.",ephemeral=True)
            return False
        return True

    async def show_page(self,interaction,page):
        await interaction.response.edit_message(embed=audit_embed(self.issues,page),
            view=EvidenceAuditView(self.owner,self.issues,page,self.renderer,self.audit_loader,self.loaded_at,self.rank_actions),
            allowed_mentions=discord.AllowedMentions.none())
        self.stop()


def achievement_projection_policy(policy):
    """Use the canonical draft; fail closed if the manual catalogue disagrees."""
    validate_achievement_policy(policy)
    return {**policy, "fixed_points": dict(policy["fixed_points"])}


def achievement_label(key):
    label={"master ca":"Master CA","grandmaster ca":"Grandmaster CA",
           "dizana's quiver":"Dizana's Quiver","jalrek-jad":"JalRek-Jad",
           "blorva":"Blorva"}.get(key,key.title().replace(" Of "," of "))
    return with_achievement_icon(key,label)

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
    e=discord.Embed(title="NOVUS | "+{"overview":"Rank Progression","breakdown":"CP Breakdown","achievements":"Achievements","pbs":"Personal Bests"}[section],
        colour=discord.Colour(CHAMPAGNE),description=f"**{name}**")
    if avatar and section=="overview":
        e.set_thumbnail(url=avatar)
    def field(label,value,inline=False):
        e.add_field(name=label,value=value,inline=inline)
    if section=="overview":
        field("Current Rank",rank_label(profile.get("current_rank"))+"\n\u200b")
        months=profile.get("completed_months")
        field("Projected Clan Points",f"**{total_label}**\n\u200b")
        tier=achievement.get("ca_tier") if achievement else None
        progress=preview_member_progress(profile.get("current_rank"),months,total,verified_active=True,ca_tier=tier.lower() if tier else None)
        if progress.get("next_rank"):
            req=progress["next_requirements"]
            cp=req["points"]; ten=req["tenure"]
            cp_status=(f"{EMOJIS['neoncheck']} CP requirement met" if cp["remaining"]==0 and complete else
                       f"{cp['remaining']:,} CP remaining" if complete else "Partial evidence")
            bar=progress_bar(cp["current"],cp["required"],evidence_complete=complete)
            lines=[f"**{cp['current']:,} / {cp['required']:,} CP**",
                   bar,
                   cp_status,
                   f"Tenure: **{ten['current']} / {ten['required']} months**"]
            lines.extend(outstanding_rank_requirements(req))
            field("Next Rank",rank_label(progress["next_rank"])+"\n"+"\n".join(lines)+"\n\u200b")
            field("Estimated Rank Up",estimated_rank_up(req,profile,snapshot_row,complete=complete))
        if not complete:
            field("Evidence status","Some sources are unavailable. Missing evidence is not zero.")
    elif section=="breakdown":
        e.description+=f"\n**{total_label}** projected"
        ca=sum(x["cp"] for x in achievement["items"] if x["achievement"] in ("master ca","grandmaster ca")) if achievement else None
        lines=[]
        for label,value in (("Combat Achievements",ca),("Personal Bests",pb),("Cosmetics & Unlocks",ach-ca if ach is not None else None)):
            lines.append(f"{label} · **{value:,} CP**" if value is not None else f"{label} · Unavailable")
        field("Contributions","\n".join(lines))
        field("Awarded CP",f"{profile['lifetime']:,} CP (recorded separately)")
        pace=profile.get("weekly_pace")
        field("Recent CP Pace",f"~{pace:,.0f} CP/week" if pace is not None else "Insufficient recent history")
    elif section=="achievements":
        if achievement is None:
            field("RuneProfile","Evidence unavailable. Try /rank again later.")
        else:
            e.description+=f"\n**{ach:,} CP** projected from verified achievements"
            ca_keys=("master ca","grandmaster ca")
            ca=[x for key in ca_keys for x in achievement["items"] if x["achievement"]==key]
            cosmetics=[x for x in achievement["items"] if x["achievement"] not in ca_keys]
            pets={"ancient remnant","remnant of akkha","remnant of ba-ba",
                  "remnant of kephri","remnant of zebak","jalrek-jad"}
            gear=[x for x in cosmetics if x["achievement"] not in pets]
            transmogs=[x for x in cosmetics if x["achievement"] in pets]
            for label,rows in (("Combat Achievements",ca),("Gear & Kits",gear),("Pet Transmogs",transmogs)):
                if rows:
                    field(label+" · "+f"{sum(x['cp'] for x in rows):,} CP","\n".join(
                        f"{achievement_label(x['achievement'])} • **{x['cp']:,} CP**" for x in rows)+"\n\u200b")
            if not ca and not cosmetics:
                field("Unlocks","No qualifying unlocks observed.")
            missing=achievement["unverified_unlocks"]
            if missing:
                lines=[achievement_label(x) for x in missing]
                for index in range(0,len(lines),8):
                    field("Not yet verified" if index==0 else "Not yet verified (cont.)","\n".join(lines[index:index+8]))
    else:
        if board is None:
            field("PB board","Evidence unavailable.")
        else:
            e.description+=f"\n**{pb:,} CP** projected from placements"
            items=board["items"]
            lines=[]
            for n,suffix in ((1,"st"),(2,"nd"),(3,"rd"),(4,"th"),(5,"th")):
                count=sum(x["place"]==n for x in items)
                points=sum(x["cp"] for x in items if x["place"]==n)
                icon=EMOJIS.get(f"pb{n}","")
                label=f"{icon} {n}{suffix}".strip()
                if count:
                    lines.append(f"{label} × {count} · **{points:,} CP**")
            field("Placements","\n".join(lines) or "No qualifying placements.")
    return e

class RankView(discord.ui.View):
    def __init__(self,owner,renderer,section="overview",audit_loader=None,rank_actions=None):
        super().__init__(timeout=300)
        self.owner=owner
        self.renderer=renderer
        self.audit_loader=audit_loader
        self.rank_actions=rank_actions
        if section=="overview":
            b=discord.ui.Button(label="View Breakdown",style=discord.ButtonStyle.secondary)
            async def breakdown(interaction):
                await self.show(interaction,"breakdown")
            b.callback=breakdown
            if renderer is not None:
                self.add_item(b)
            if rank_actions is not None:
                service,can_submit,can_review=rank_actions
                if can_submit:
                    submit=discord.ui.Button(label="Submit Achievement",style=discord.ButtonStyle.secondary)
                    async def open_submit(interaction):
                        await service.picker(interaction,self.owner)
                    submit.callback=open_submit
                    self.add_item(submit)
                if can_review:
                    review=discord.ui.Button(label="Review Achievements",style=discord.ButtonStyle.secondary)
                    async def open_review(interaction):
                        await service.queue(interaction,self.owner)
                    review.callback=open_review
                    self.add_item(review)
        else:
            s=discord.ui.Select(placeholder="View CP breakdown",options=[discord.SelectOption(label=label,value=value,default=section==value) for label,value in (
                ("CP Breakdown","breakdown"),("Achievements","achievements"),("Personal Bests","pbs"))])
            async def choose(interaction):
                await self.show(interaction,s.values[0])
            s.callback=choose
            self.add_item(s)
            b=discord.ui.Button(label="Back to Rank",style=discord.ButtonStyle.secondary)
            async def back(interaction):
                await self.show(interaction,"overview")
            b.callback=back
            self.add_item(b)
        # Evidence Audit is a Council data-quality tool. Keep it in breakdown
        # (or as a fallback when no personal progression can be rendered).
        if audit_loader is not None and (renderer is None or section=="breakdown"):
            audit=discord.ui.Button(label="Evidence Audit",style=discord.ButtonStyle.secondary)
            async def open_audit(interaction):
                await self.show(interaction,"audit")
            audit.callback=open_audit
            self.add_item(audit)
    async def interaction_check(self,interaction):
        if interaction.user.id!=self.owner or not allowed(interaction):
            await interaction.response.send_message("This rank projection is restricted to authorized staff.",ephemeral=True)
            return False
        return True
    async def show(self,interaction,section):
        if section=="audit":
            if self.audit_loader is None:
                await interaction.response.send_message("Evidence audit unavailable.",ephemeral=True)
                return
            await interaction.response.defer()
            try:
                issues=await self.audit_loader(interaction)
                await interaction.edit_original_response(embed=audit_embed(issues),view=EvidenceAuditView(
                    self.owner,issues,0,self.renderer,self.audit_loader,rank_actions=self.rank_actions),allowed_mentions=discord.AllowedMentions.none())
            except Exception:
                await interaction.followup.send("Evidence audit unavailable. Try again shortly; no records changed.",ephemeral=True)
                return
        else:
            await interaction.response.edit_message(embed=self.renderer(section),
                view=RankView(self.owner,self.renderer,section,self.audit_loader,self.rank_actions),allowed_mentions=discord.AllowedMentions.none())
        self.stop()

def cooldown_message(seconds):
    return f"Rank progress is available again in {max(1,ceil(seconds))}s."


def configured_council_handler(pb_preview,environ=None):
    """Build the same private preview for a slash command or owner-bound button."""
    env=os.environ if environ is None else environ
    if env.get("CP_COUNCIL_RANK_PILOT_ENABLED")!="true":
        return None
    base=env.get("CP_COHORT_PILOT_URL","")
    token=env.get("CP_COHORT_PILOT_TOKEN","")
    if not re.fullmatch(r"https://[a-z0-9-]+\.up\.railway\.app/contributions/cohort-preview",base) or not re.fullmatch(r"[0-9a-f]{64}",token):
        raise ValueError("Council preview configuration missing")
    url=base.removesuffix("/contributions/cohort-preview")+PATH
    audit_url=base.removesuffix("/contributions/cohort-preview")+AUDIT_PATH
    lock=asyncio.Lock()
    next_allowed={}
    async def rank(interaction:discord.Interaction,*,achievement_service=None,predeferred=False):
        if not allowed(interaction):
            sender=interaction.followup.send if predeferred else interaction.response.send_message
            await sender("Rank projections are restricted to authorized staff.",ephemeral=True)
            return
        if not predeferred:
            await interaction.response.defer(ephemeral=True,thinking=True)
        did=interaction.user.id
        if not await fresh_council(interaction,did):
            await interaction.followup.send("Rank projection is no longer available to you.",ephemeral=True)
            return
        def proof_fallback():
            if achievement_service is None:
                return {}
            actor=interaction.user
            actions=(achievement_service,eligible_roles(actor) is not None,
                bool({r.id for r in actor.roles}&STAFF_IDS))
            return {"view":RankView(did,None,rank_actions=actions)} if any(actions[1:]) else {}
        if lock.locked():
            await interaction.followup.send("Rank progress is loading. Try again shortly.",ephemeral=True,**proof_fallback())
            return
        now=time.monotonic()
        for uid, expiry in list(next_allowed.items()):
            if expiry<=now:
                next_allowed.pop(uid,None)
        if did in next_allowed or len(next_allowed)>=500:
            remaining=next_allowed.get(did,min(next_allowed.values(),default=now+1))-now
            await interaction.followup.send(cooldown_message(remaining),ephemeral=True,**proof_fallback())
            return
        next_allowed[did]=now+45
        async def audit_loader(component):
            if lock.locked() or not await fresh_council(component,did) or lock.locked():
                raise PermissionError("Council audit unavailable")
            async with lock:
                issues=await fetch_evidence_audit(audit_url,token,did)
                if not await fresh_council(component,did):
                    raise PermissionError("Council role changed")
                return issues
        try:
            async with lock:
                snapshot,evidence=await fetch_profile(url,token,did)
                profile=await asyncio.to_thread(ContributionReports(PilotReadOnlyLedger(Path("/data"))).rank_profile,did,snapshot)
                policy=load_draft()
                achievement=board=None
                if evidence is not None:
                    try:
                        achievement=score_achievements(evidence,achievement_projection_policy(policy),expected_name=profile["username"])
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
                actions=(achievement_service,eligible_roles(member) is not None,
                    bool({r.id for r in member.roles}&STAFF_IDS)) if achievement_service is not None else None
                await interaction.followup.send(embed=renderer("overview"),
                    view=RankView(did,renderer,audit_loader=audit_loader,rank_actions=actions),
                    ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
                log.info("Council rank preview rendered pb=%s achievement=%s",board is not None,achievement is not None)
        except Exception as exc:
            log.warning("Council rank preview withheld reason=%s",type(exc).__name__)
            if await fresh_council(interaction,did):
                # A Council member whose own profile is incomplete must still
                # be able to inspect the private cohort evidence audit.
                # Progression can fail independently of the proof service.
                actions=None
                if achievement_service is not None:
                    try:
                        member=await asyncio.wait_for(interaction.guild.fetch_member(did),timeout=5)
                        if member.id==did and not member.bot and {r.id for r in member.roles}&COUNCIL_IDS:
                            actions=(achievement_service,eligible_roles(member) is not None,
                                bool({r.id for r in member.roles}&STAFF_IDS))
                    except Exception:
                        pass
                await interaction.followup.send("Your rank progression is currently unavailable.",
                    view=RankView(did,None,audit_loader=audit_loader,rank_actions=actions),
                    ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
            else:
                await interaction.followup.send("Your verified membership, rank or tenure evidence is unavailable. No points have been changed.",ephemeral=True)
    return rank


def install(bot,pb_preview,*,handler=None,environ=None):
    rank=handler if handler is not None else configured_council_handler(pb_preview,environ)
    if rank is None:
        return False
    guild=discord.Object(id=GUILD_ID)
    if bot.tree.get_command("rank",guild=guild) or bot.tree.get_command("rank"):
        raise ValueError("Rank command already registered")
    async def callback(interaction:discord.Interaction):
        await rank(interaction)
    cmd=app_commands.Command(name="rank",description="View your rank progress and Clan Points projection",callback=callback)
    @cmd.error
    async def on_error(interaction,error):
        if isinstance(error,app_commands.CommandOnCooldown):
            await interaction.response.send_message(cooldown_message(error.retry_after),ephemeral=True)
        else:
            log.warning("Council rank interaction failed")
    bot.tree.add_command(cmd,guild=guild)
    log.info("Council rank pilot registered with private evidence audit")
    return True

