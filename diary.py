"""Novus Apex diary: read-only progression and existing MEE6 ticket preview.

Approved PB records are the evidence source. Eligibility remains provisional
until the verified WOM membership bridge and approval workflow are available.
Legacy staff rank grants are disabled while CP-based rank eligibility is active.
"""
import asyncio
import logging
import json
import hashlib
import re
import os
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import discord
from novus_logging import check, notice, STATUS_INCOMPLETE, STATUS_WARNING, STATUS_PENDING
from discord import app_commands, ui
from discord.ext import commands, tasks

from novus_channels import SUPPORT_CHANNEL, LEGACY_DIARY_PANEL_MESSAGE
from novus_roles import DIARY_REVIEW_NOTIFY_ROLES
from novus_emojis import EMOJIS
from novus_brand_palette import DIARY_RED
from novus_config import (
    GUILD_ID as GUILD, SYNC_BOT_ID as SYNC, COUNCIL_CHAT_ID as BRIDGE_PARENT,
    MEMBERSHIP_BRIDGE_THREAD_ID as BRIDGE_THREAD_ID, COUNCIL_IDS as COUNCIL_ROLES,
    DIARY_TICKET_CATEGORY_ID as CATEGORY, STAFF_IDS as STAFF,
    DIARY_RANK_IDS as RANK_ROLE_IDS, MEMBER_ROLE_ID, CLAN_FRIEND_ROLE_ID,
)
BRIDGE_THREAD = "Apex verification • internal"
BRIDGE_MARKER = "Novus Sync • Apex membership verification v1"
BRIDGE_FILENAME = "apex-membership.json"
PUBLIC_PANEL_CHANNEL = f"https://discord.com/channels/{GUILD}/{SUPPORT_CHANNEL}"
PANEL = f"{PUBLIC_PANEL_CHANNEL}/{LEGACY_DIARY_PANEL_MESSAGE}"

def ranking_membership_mode(environ=None):
    env=os.environ if environ is None else environ
    return env.get("CP_MEMBERSHIP_APPROVAL_ENABLED")=="true"


def legacy_diary_grant_allowed(best, environ=None):
    """Only a fresh, trusted, explicitly legacy-mode Sync snapshot allows a grant."""
    return not ranking_membership_mode(environ) and getattr(best,"ranking_membership_mode",None) is False


def diary_panel_url():
    if os.environ.get("NATIVE_DIARY_PUBLIC_ENABLED")!="true":
        return PANEL
    configured=os.environ.get("NATIVE_DIARY_PUBLIC_PANEL_URL","")
    return configured if re.fullmatch(re.escape(PUBLIC_PANEL_CHANNEL)+r"/[1-9][0-9]{16,19}",configured) else PUBLIC_PANEL_CHANNEL

MEE6_ID = 159985870458322944
RANKS = ("Challenger", "Vanguard", "Paragon")
COLORS = (0xC7CED8, 0x60C7F3, DIARY_RED)
# Exactly the ten published diary challenges; no HMT, ordinary CoX, or other raid sizes.
CHALLENGES = (
    ("ToB Duo","tob","Raids","Theatre of Blood","Duo",2,("25:00","24:00","23:00")),
    ("ToB Trio","tob","Raids","Theatre of Blood","Trio",3,("17:15","16:45","16:15")),
    ("ToB 4-man","tob","Raids","Theatre of Blood","4-Man",4,("14:45","14:30","14:15")),
    ("ToB 5-man","tob","Raids","Theatre of Blood","5-Man",5,("14:00","13:45","13:30")),
    ("CM Solo","cm","Raids","Chambers of Xeric","Challenge Mode · Solo",1,("35:00","32:00","29:00")),
    ("CM Trio","cm","Raids","Chambers of Xeric","Challenge Mode · Trio",3,("26:00","24:30","23:00")),
    ("CM 5-man","cm","Raids","Chambers of Xeric","Challenge Mode · 5-Man",5,("24:00","22:30","21:00")),
    ("ToA 300 Solo","toa","Raids","Tombs of Amascut","Expert · Solo",1,("20:45","20:15","19:45")),
    ("Inferno","solo","Bosses","Inferno","Standard",1,("61:30","59:00","57:30")),
    ("Colosseum","solo","Bosses","Fortis Colosseum","Standard",1,("21:30","20:00","18:30")),
)
RULES = ((1,1,1,1),(2,2,1,2),(4,3,1,2))
GROUPS = ("tob","cm","toa","solo")
GROUP_LABELS = ("ToB","CoX CM","ToA","Inferno / Colo")
logger = logging.getLogger("Novus Apex")

def native_diary_owner(topic):
    match=re.fullmatch(r"novus-native-ticket:v1:pvm-diary:([1-9][0-9]*)",topic or "")
    if not match:
        match=re.fullmatch(r"Novus Ticket \| PvM Diary Application \| Owner: <@([1-9][0-9]{16,19})>",topic or "")
    return int(match.group(1)) if match else None

def native_diary_marker(topic):
    # Malformed native markers must not fall through to legacy ticket handling.
    return (topic or "").startswith(("novus-native-ticket:","Novus Ticket |"))

def native_diary_receipt(message,channel_id,member_id,*,public=False):
    # A user-authored message or copied topic is never a trusted handoff.
    if message.author.id!=SYNC or message.webhook_id or message.channel.id!=channel_id:
        return False
    control="novus:ticket:v1:public-diary:archive" if public else "novus:ticket:v1:archive"
    if not any(getattr(item,"custom_id",None)==control and not getattr(item,"disabled",True)
               for row in message.components for item in row.children):
        return False
    return any(e.title in ("NOVUS | PvM Diary Application",f"NOVUS | {EMOJIS['paragon']} PvM Diary Application") and
               any(f.name=="Applicant" and f.value==f"<@{member_id}>" for f in e.fields)
               for e in message.embeds)

def diary_topic_owner(topic):
    match=re.fullmatch(r"Ticket #\d+\s+-\s+Type:\s*.+?\s+-\s+Created by:\s*<@!?(\d+)>\s*",topic or "",re.I)
    return int(match.group(1)) if match else None

def diary_opening(message):
    if not message.author.bot:
        return False
    controls={str(getattr(item,"label","")).strip().casefold():item
        for row in message.components for item in row.children}
    return "close" in controls and "delete" in controls and not getattr(controls["close"],"disabled",True)

def threshold(value):
    minutes,seconds=map(int,value.split(":"))
    return (minutes*60+seconds)*1000

def participant_ids(row):
    values=[v.strip() for v in (row["member_ids"] or "").split(",") if v.strip()]
    if not values or any(not v.isdigit() or int(v)<=0 for v in values):
        return None
    result={int(v) for v in values}
    return result if len(result)==len(values) else None

def best_candidates(rows, member_id, today=None):
    """Read approved, dated, proof-bearing, complete-roster records only."""
    today=today or datetime.now(timezone.utc).date()
    result={}
    index={(c[2],c[3],c[4]):c for c in CHALLENGES}
    for row in rows:
        if row["status"]!="approved" or not row["proof"] or not row["reviewer"]:
            continue
        c=index.get((row["category"],row["activity"],row["variant"]))
        if c is None:
            continue
        ids=participant_ids(row)
        if not ids or member_id not in ids or len(ids)!=c[5]:
            continue
        try:
            run_date=date.fromisoformat(row["pb_date"])
            ms=int(row["ms"])
        except (TypeError,ValueError):
            continue
        if run_date>today or ms<=0:
            continue
        previous=result.get(c[0])
        if previous is None or (ms,row["id"])<(previous["ms"],previous["id"]):
            result[c[0]]=row
    return result

class DiaryEvidence(dict):
    def __init__(self,candidates,verified=None,membership=None,snapshot_available=False,award=None):
        super().__init__(candidates)
        self.verified=verified
        self.membership=membership
        self.snapshot_available=snapshot_available
        self.award=award
        self.snapshot=None
        self.ranking_membership_mode=None

def verified_run(row,members):
    try:
        run=date.fromisoformat(row["pb_date"])
        ids=participant_ids(row)
        return bool(ids and all(str(i) in members and run>=date.fromisoformat(members[str(i)]["joined"]) for i in ids))
    except (TypeError,ValueError,KeyError):
        return False

def record_fingerprint(row):
    return hashlib.sha256(json.dumps([row[k] for k in ("id","guild","category","activity","variant","member_ids","ms","pb_date","proof","reviewer")],separators=(",",":")).encode()).hexdigest()

def eligible_record(row,member_id,snapshot,attestation=None):
    try:
        run=date.fromisoformat(row["pb_date"])
        member=snapshot.get(str(member_id))
        if not member or run<date.fromisoformat(member["joined"]):
            return False
        attestation=attestation or {}
        if not verified_run(row,snapshot) and not attestation.get("team_verified"):
            return False
        if row["activity"]=="Tombs of Amascut" and not attestation.get("invocation_300"):
            return False
        return True
    except (TypeError,ValueError,KeyError):
        return False

def rank_ready(best,tier):
    if not getattr(best,"snapshot_available",False) or not getattr(best,"membership",None):
        return False
    eligible=best.membership.get("tenure_eligible")
    if not eligible or datetime.now(ZoneInfo("America/New_York")).date()<date.fromisoformat(eligible):
        return False
    _,done,total=progress(best,tier)
    return done==total

def review_plan(best,tier):
    """Select the minimum required displayed records, preferring verified ones."""
    if not getattr(best,"snapshot_available",False) or not getattr(best,"membership",None):
        return None
    eligible=best.membership.get("tenure_eligible")
    if not eligible or datetime.now(ZoneInfo("America/New_York")).date()<date.fromisoformat(eligible):
        return None
    joined=date.fromisoformat(best.membership["joined"])
    verified=best.verified or {}
    grouped={g:[] for g in GROUPS}
    for name,group,_,_,_,_,times in CHALLENGES:
        row=best.get(name)
        if not row or row["ms"]>threshold(times[tier]) or date.fromisoformat(row["pb_date"])<joined:
            continue
        automatic=name in verified and verified[name]["id"]==row["id"]
        grouped[group].append((not automatic,row["ms"],row["id"],name,row))
    result={}
    for group,cap in zip(GROUPS,RULES[tier]):
        choices=sorted(grouped[group],key=lambda c:c[:3])
        if len(choices)<cap:
            return None
        for _,_,_,name,row in choices[:cap]:
            result[name]=row
    return result

def progress(best,tier):
    # When the bridge is unavailable, these are provisional time goals only.
    if getattr(best,"verified",None) is not None:
        best=best.verified
    counts={k:0 for k in GROUPS}
    for name,group,_,_,_,_,times in CHALLENGES:
        row=best.get(name)
        if row and row["ms"]<=threshold(times[tier]):
            counts[group]+=1
    caps=RULES[tier]
    return counts,sum(min(counts[g],cap) for g,cap in zip(GROUPS,caps)),sum(caps)

def member_role(member):
    ids={role.id for role in getattr(member,"roles",())}
    return not member.bot and MEMBER_ROLE_ID in ids and CLAN_FRIEND_ROLE_ID not in ids

def staff(member):
    return isinstance(member,discord.Member) and (bool(STAFF.intersection(r.id for r in member.roles)) or member.guild_permissions.administrator)

def rank_emoji(guild,tier):
    name=RANKS[tier].casefold()
    candidates={name,"novus"+name,"novus_"+name,"pvm_"+name,"pvm"+name}
    matches=[e for e in guild.emojis if e.name.casefold() in candidates and e.is_usable()]
    if matches:
        return str(sorted(matches,key=lambda e:(e.name.casefold()!=name,e.id))[0])+" "
    return ""

class DiaryView(ui.View):
    def __init__(self,cog,member_id,best,tier=0,*,ticket=False):
        super().__init__(timeout=None if ticket else 900)
        self.cog,self.member_id,self.ticket=cog,member_id,ticket
        self.tier=tier
        self.shown={name:record_fingerprint(row) for name,row in best.items()}
        self.tier_select=ui.Select(
            placeholder="Select Rank",custom_id=f"diary:tier:{member_id}",
            options=[discord.SelectOption(label=rank,value=str(i),default=i==tier) for i,rank in enumerate(RANKS)],
            row=0)
        self.tier_select.callback=self.select_tier
        self.add_item(self.tier_select)
        self.refresh=ui.Button(label="Refresh Diary",style=discord.ButtonStyle.secondary,custom_id=f"diary:refresh:{member_id}:{tier}",row=1)
        self.refresh.callback=self.refresh_diary
        self.add_item(self.refresh)
        if not ticket:
            self.add_item(ui.Button(label="Apply for Rank",style=discord.ButtonStyle.link,url=diary_panel_url(),row=1))
        if ticket:
            self.approve=ui.Button(label=f"Grant {RANKS[tier]}",style=discord.ButtonStyle.success,custom_id=f"diary:approve:{member_id}:{tier}",row=1,disabled=not legacy_diary_grant_allowed(best) or not bool(review_plan(best,tier)) or bool(best.award is not None and best.award>=tier))
            self.approve.callback=self.approve_clicked
            self.add_item(self.approve)
            if getattr(cog,"skill_review",None) is not None or getattr(cog,"skill_authority",None) is not None:
                self.cp_review=ui.Button(label="Review CP Eligibility",style=discord.ButtonStyle.secondary,
                    custom_id=f"diary:cp-review:{member_id}:{tier}",row=1)
                self.cp_review.callback=self.cp_review_clicked
                self.add_item(self.cp_review)
        # The proof picker is a durable fallback, even if a signed link expires.
        fallback=best
        if fallback:
            self.proof=ui.Select(placeholder="View Proof",custom_id=f"diary:proof:{member_id}:{tier}",row=2,
                options=[discord.SelectOption(label=name,description=f"PB #{record['id']}",value=str(record["id"])) for name,record in fallback.items()])
            self.proof.callback=self.view_proof
            self.add_item(self.proof)
    async def interaction_check(self,i):
        if i.guild_id==GUILD and ((i.user.id==self.member_id and member_role(i.user)) or staff(i.user)):
            if self.ticket and not await self.cog.ticket_applicant(i.channel)==self.member_id:
                await notice(i, False, "Ticket ownership could not be confirmed.",ephemeral=True)
                return False
            return True
        await notice(i, False, "This diary belongs to another member.",ephemeral=True)
        return False
    async def approve_clicked(self,i):
        if not staff(i.user):
            return await notice(i, False, "Staff only.",ephemeral=True)
        await self.cog.approve_rank(i,self.member_id,self.tier,self.shown)
    async def cp_review_clicked(self,i):
        authority=getattr(self.cog,"skill_authority",None)
        preview=getattr(self.cog,"skill_review",None)
        if not staff(i.user) or (authority is None and preview is None):
            return await notice(i,False,"Staff skill review only.",ephemeral=True)
        if authority is not None:
            from contributions_skill_review_discord import show_approved_ticket_review
            return await show_approved_ticket_review(i,authority,self.member_id,RANKS[self.tier].lower(),self.cog.approved_skill_ticket_applicant)
        from contributions_skill_review_discord import show_ticket_review
        await show_ticket_review(i,preview,self.member_id,RANKS[self.tier].lower(),self.cog.ticket_applicant)
    async def select_tier(self,i):
        await self.update(i,int(self.tier_select.values[0]),request_review=True)
    async def refresh_diary(self,i):
        await self.update(i,self.tier)
    async def update(self,i,tier,*,request_review=False):
        await i.response.defer()
        if self.ticket and i.message:
            async with self.cog.locks.setdefault(i.channel_id,asyncio.Lock()):
                if await self.cog.ticket_applicant(i.channel)!=self.member_id:
                    return await notice(i, True, "Ticket ownership could not be confirmed.",ephemeral=True)
                best=await self.cog.best(self.member_id)
                if await self.cog.ticket_applicant(i.channel)!=self.member_id:
                    return await notice(i, True, "Ticket ownership could not be confirmed.",ephemeral=True)
                await i.edit_original_response(embed=self.cog.embed(i.guild,self.member_id,best,tier,ticket=True),view=DiaryView(self.cog,self.member_id,best,tier,ticket=True),allowed_mentions=discord.AllowedMentions.none())
                await self.cog.save_ticket(i.channel_id,self.member_id,i.message.id,tier)
                if request_review and i.user.id==self.member_id and legacy_diary_grant_allowed(best) and review_plan(best,tier) and not (best.award is not None and best.award>=tier):
                    await self.cog.notify_native_review(i.channel,self.member_id,tier)

        else:
            best=await self.cog.best(self.member_id)
            await i.edit_original_response(embed=self.cog.embed(i.guild,self.member_id,best,tier),view=DiaryView(self.cog,self.member_id,best,tier),allowed_mentions=discord.AllowedMentions.none())
    async def view_proof(self,i):
        sid=int(self.proof.values[0])
        best=await self.cog.best(self.member_id,resolve_links=False)
        if not any(row["id"]==sid for row in best.values()):
            return await notice(i, False, "That record changed. Refresh the diary.",ephemeral=True)
        # Keep the chosen rank, but clear the repeatable proof action.
        for option in self.proof.options:
            option.default=False
        await i.response.edit_message(view=self)
        await self.cog.show_proof(i,sid)
    async def on_error(self,i,error,item):
        logger.error("Diary interaction failed",exc_info=(type(error),error,error.__traceback__))
        try:
            if i.response.is_done():
                await notice(i, True, "Could not refresh the diary. Try again.",ephemeral=True)
            else:
                await notice(i, False, "Could not refresh the diary. Try again.",ephemeral=True)
        except discord.HTTPException:
            pass

class DiaryCog(commands.Cog):
    def __init__(self,bot,store,fmt,show_proof,proof_link,refresh_proofs):
        self.bot,self.store,self.fmt,self.show_proof=bot,store,fmt,show_proof
        self.proof_link,self.refresh_proofs=proof_link,refresh_proofs
        self.locks={}
        self.started=None
        self.recovered=False
        self.bridge_lock=asyncio.Lock()
        self.bridge_snapshot=None
        self.bridge_ranking_mode=None
        self.bridge_checked=0.0
        self.award_locks={}
        self.bridge_logged=False
        self.skill_review=None
        self.skill_authority=None
        self.skill_recovery=None
        self.ca_review_command=None
        if os.environ.get("CP_SKILL_GRANTS_ENABLED")=="true" and ranking_membership_mode():
            try:
                from contributions_skill_review_discord import configured_approved_skill_authority
                self.skill_authority=configured_approved_skill_authority(self)
            except (ValueError,OSError):
                logger.exception("Approved skill grants disabled: pinned configuration unavailable")
        if os.environ.get("CP_SKILL_REVIEW_PREVIEW_ENABLED")=="true":
            try:
                from contributions_skill_review_discord import configured_skill_review
                self.skill_review=configured_skill_review(self)
            except (ValueError,OSError):
                logger.exception("CP skill review preview disabled: verified configuration unavailable")
        if os.environ.get("CP_SKILL_RECOVERY_ENABLED")=="true":
            try:
                from contributions_skill_recovery import configured_skill_recovery
                self.skill_recovery=configured_skill_recovery(self.skill_authority)
            except (ValueError,OSError):
                logger.exception("Skill grant recovery disabled: persistent journal unavailable")

    def cog_unload(self):
        self.refresh_ticket_cards.cancel()
        self.retry_wom_bridge.cancel()
        self.reconcile_skill_grants.cancel()
        if self.ca_review_command is not None:
            self.bot.tree.remove_command(self.ca_review_command.name,
                guild=discord.Object(id=GUILD),type=self.ca_review_command.type)

    async def initialize(self):
        async with self.store.lock:
            await self.store.conn.execute("CREATE TABLE IF NOT EXISTS diary_ticket_previews (channel INTEGER PRIMARY KEY,member INTEGER NOT NULL,message INTEGER NOT NULL,tier INTEGER NOT NULL DEFAULT 0)")
            await self.store.conn.execute("CREATE TABLE IF NOT EXISTS diary_meta (key TEXT PRIMARY KEY,value TEXT NOT NULL)")
            await self.store.conn.execute("CREATE TABLE IF NOT EXISTS native_diary_review_notices (channel INTEGER PRIMARY KEY,member INTEGER NOT NULL,tier INTEGER NOT NULL,message INTEGER)")
            await self.store.conn.execute("CREATE TABLE IF NOT EXISTS diary_attestations (fingerprint TEXT PRIMARY KEY,pb INTEGER NOT NULL,team_verified INTEGER NOT NULL,invocation_300 INTEGER NOT NULL,evidence TEXT NOT NULL,reviewer INTEGER NOT NULL,reviewed_at TEXT NOT NULL)")
            await self.store.conn.execute("CREATE TABLE IF NOT EXISTS diary_verification_audit (id INTEGER PRIMARY KEY AUTOINCREMENT,pb INTEGER NOT NULL,fingerprint TEXT NOT NULL,team_verified INTEGER NOT NULL,invocation_300 INTEGER NOT NULL,evidence TEXT NOT NULL,reviewer INTEGER NOT NULL,reviewed_at TEXT NOT NULL)")
            await self.store.conn.execute("CREATE TABLE IF NOT EXISTS diary_rank_awards (member INTEGER NOT NULL,tier INTEGER NOT NULL,reviewer INTEGER NOT NULL,channel INTEGER NOT NULL,approved_at TEXT NOT NULL,proof_ids TEXT NOT NULL,status TEXT NOT NULL,PRIMARY KEY(member,tier))")
            await self.store.conn.execute("INSERT OR IGNORE INTO diary_meta VALUES ('preview_started',?)",(datetime.now(timezone.utc).isoformat(),))
            await self.store.conn.commit()
        row=await self.store.one("SELECT value FROM diary_meta WHERE key='preview_started'")
        self.started=datetime.fromisoformat(row["value"])
        for row in await self.store.all("SELECT * FROM diary_ticket_previews"):
            best=await self.best(row["member"],resolve_links=False)
            self.bot.add_view(DiaryView(self,row["member"],best,row["tier"],ticket=True),message_id=row["message"])

    async def membership_snapshot(self, *, force=False):
        async with self.bridge_lock:
            now=asyncio.get_running_loop().time()
            if not force and now-self.bridge_checked<60:
                snapshot=self.bridge_snapshot
                if snapshot and (datetime.now(timezone.utc)-snapshot[0]).total_seconds()<1800:
                    return snapshot[1]
                return None
            self.bridge_checked=now
            self.bridge_snapshot=None
            self.bridge_ranking_mode=None
            guild=self.bot.get_guild(GUILD)
            if not guild:
                return None
            try:
                parent=guild.get_channel(BRIDGE_PARENT) or await self.bot.fetch_channel(BRIDGE_PARENT)
                if not isinstance(parent,discord.TextChannel) or parent.permissions_for(guild.default_role).view_channel:
                    logger.warning("Diary WOM bridge: council privacy unavailable")
                    return None
                if any(r.id not in COUNCIL_ROLES and not r.is_bot_managed() and not r.permissions.administrator and parent.permissions_for(r).view_channel for r in guild.roles):
                    logger.warning("Diary WOM bridge: unexpected council channel visibility")
                    return None
                # Fetch the established private bridge directly rather than depend
                # on the gateway's active-thread cache or list visibility.
                thread=await self.bot.fetch_channel(BRIDGE_THREAD_ID)
                if not isinstance(thread,discord.Thread) or thread.guild.id!=GUILD or thread.parent_id!=BRIDGE_PARENT or not thread.is_private() or thread.owner_id!=SYNC:
                    logger.warning("Diary WOM bridge: unexpected thread identity")
                    return None
                async for msg in thread.history(limit=20):
                    if msg.author.id!=SYNC:
                        continue
                    expected=f"<@{self.bot.user.id}> {BRIDGE_MARKER}"
                    if msg.content not in (BRIDGE_MARKER,expected):
                        logger.warning("Diary WOM bridge: snapshot message not readable or marker mismatch")
                        continue
                    file=next((a for a in msg.attachments if a.filename==BRIDGE_FILENAME and 0<a.size<1000000),None)
                    if not file:
                        logger.warning("Diary WOM bridge: snapshot attachment unavailable")
                        return None
                    data=json.loads(await file.read())
                    generated=datetime.fromisoformat(data["generated"])
                    age=(datetime.now(timezone.utc)-generated).total_seconds()
                    members=data["members"]
                    if data["version"]!=1 or data["guild"]!=GUILD or not isinstance(members,dict) or not 0<=age<1800:
                        logger.warning("Diary WOM bridge: stale or invalid snapshot")
                        return None
                    for key,value in members.items():
                        if not key.isdigit() or not isinstance(value,dict):
                            return None
                        date.fromisoformat(value["joined"])
                        if value.get("effective_joined"):
                            date.fromisoformat(value["effective_joined"])
                        if value.get("tenure_eligible"):
                            date.fromisoformat(value["tenure_eligible"])
                    mode=data.get("ranking_membership_mode")
                    # Older snapshots still supply diary evidence, but cannot authorize a legacy grant.
                    self.bridge_ranking_mode=mode if type(mode) is bool else None
                    self.bridge_snapshot=(generated,members)
                    if not self.bridge_logged:
                        logger.info("Diary WOM verification loaded members=%s",len(members))
                        self.bridge_logged=True
                    return members
                logger.warning("Diary WOM bridge: no trusted snapshot found")
            except (discord.HTTPException,ValueError,TypeError,KeyError,AttributeError) as exc:
                logger.warning("Diary WOM bridge: read failed (%s, status=%s)",type(exc).__name__,getattr(exc,"status",None))
            return None

    async def best(self,member_id,*,resolve_links=True):
        rows=await self.store.approved_for_points(GUILD)
        candidates=best_candidates(rows,member_id)
        snapshot=await self.membership_snapshot() if self.bot.is_ready() else None
        ranking_mode=self.bridge_ranking_mode if snapshot is not None else None
        if snapshot is None:
            best=DiaryEvidence(candidates)
        else:
            # Select the fastest eligible record, not simply the fastest PB.
            # ToA requires invocation evidence; generic Expert Solo is insufficient.
            attestations={r["fingerprint"]:dict(r) for r in await self.store.all("SELECT * FROM diary_attestations")}
            verified=best_candidates([r for r in rows if eligible_record(r,member_id,snapshot,attestations.get(record_fingerprint(r)))],member_id)
            membership=snapshot.get(str(member_id))
            dated=best_candidates([r for r in rows if membership and r["pb_date"] and r["pb_date"]>=membership["joined"]],member_id)
            display={**candidates,**dated,**verified}
            best=DiaryEvidence(display,verified,membership,True)
            best.snapshot=snapshot
            best.ranking_membership_mode=ranking_mode
        award=await self.store.one("SELECT MAX(tier) AS tier FROM diary_rank_awards WHERE member=? AND status='approved'",(member_id,))
        best.award=award["tier"] if award else None
        best.proof_review_pending=False
        if best.award is not None:
            awards=await self.store.all("SELECT proof_ids,approved_at FROM diary_rank_awards WHERE member=? AND status='approved'",(member_id,))
            for award_record in awards:
                for proof_id in json.loads(award_record["proof_ids"]):
                    revision=await self.store.one("SELECT 1 FROM pb_proof_revisions WHERE pb=? AND guild=? AND changed_at>? LIMIT 1",(proof_id,GUILD,award_record["approved_at"]))
                    if revision:
                        best.proof_review_pending=True
                        break
                if best.proof_review_pending:
                    break
        best.cp_skill_status={}
        if resolve_links:
            # The journal is separate from legacy awards. Only a freshly read
            # role can be shown as currently held; never invent proof or CP.
            journal=(self.skill_authority.journal if self.skill_authority is not None else
                     self.skill_recovery.journal if self.skill_recovery is not None else None)
            if journal is not None:
                try:
                    from contributions_skill_review import SKILL_FAMILIES, live_role_ids
                    records=await asyncio.to_thread(journal.member_records,GUILD,member_id)
                    records=[r for r in records if r.intent.rank in SKILL_FAMILIES[0]]
                    roles=None
                    if records:
                        guild=self.bot.get_guild(GUILD)
                        if guild:
                            try:
                                member=await guild.fetch_member(member_id)
                                roles=live_role_ids(member,GUILD,member_id)
                            except (discord.HTTPException,PermissionError):
                                pass
                    for record in records:
                        state=record.state
                        if state in ("confirmed_present","already_present"):
                            state=("held" if roles is not None and record.intent.role_id in roles else
                                   "not_held" if roles is not None else "unverified")
                        best.cp_skill_status[record.intent.rank]=state
                        if state in ("held","not_held","unverified"):
                            issued=datetime.fromtimestamp(record.intent.issued_at,timezone.utc).isoformat()
                            for proof_id in record.intent.proof_ids:
                                revision=await self.store.one("SELECT 1 FROM pb_proof_revisions WHERE pb=? AND guild=? AND changed_at>? LIMIT 1",(proof_id,GUILD,issued))
                                if revision:
                                    best.proof_review_pending=True
                                    break
                except Exception:
                    logger.exception("Skill grant journal status unavailable")
                    best.cp_skill_status={}
                    best.cp_skill_status_unavailable=True
        if resolve_links and best:
            await self.refresh_proofs(list(best.values()))
        return best

    async def update_ticket(self,ch,member_id,tier):
        async with self.locks.setdefault(ch.id,asyncio.Lock()):
            row=await self.store.one("SELECT * FROM diary_ticket_previews WHERE channel=?",(ch.id,))
            if not row or row["member"]!=member_id or await self.ticket_applicant(ch)!=member_id:
                return
            msg=await ch.fetch_message(row["message"])
            if not self.is_diary_message(msg,member_id):
                return
            best=await self.best(member_id)
            if await self.ticket_applicant(ch)!=member_id:
                return
            await msg.edit(embed=self.embed(ch.guild,member_id,best,tier,ticket=True),view=DiaryView(self,member_id,best,tier,ticket=True),allowed_mentions=discord.AllowedMentions.none())
            await self.save_ticket(ch.id,member_id,msg.id,tier)

    async def approve_rank(self,i,member_id,tier,shown):
        if ranking_membership_mode():
            return await notice(i, False, "New diary grants require CP ranking review.",ephemeral=True)
        native=native_diary_marker(getattr(i.channel,"topic",None))
        if native and (os.environ.get("NATIVE_DIARY_PUBLIC_GRANTS_ENABLED")!="true" or await self.ticket_applicant(i.channel,require_public=True)!=member_id):
            return await notice(i, False, "Native diary rank grant is not authorized for this ticket.",ephemeral=True)
        if not staff(i.user) or i.guild_id!=GUILD or await self.ticket_applicant(i.channel)!=member_id:
            return await notice(i, False, "Staff review ticket only.",ephemeral=True)
        if i.user.id==member_id:
            return await notice(i, False, "Another staff member must approve your diary.",ephemeral=True)
        await i.response.defer(ephemeral=True,thinking=True)
        async with self.award_locks.setdefault(member_id,asyncio.Lock()):
            await self.membership_snapshot(force=True)
            best=await self.best(member_id,resolve_links=False)
            if not legacy_diary_grant_allowed(best):
                return await notice(i, True, "New diary grants require confirmed legacy mode or CP ranking review.",ephemeral=True)
            plan=review_plan(best,tier)
            if not plan:
                return await notice(i, True, "Required times or WOM tenure are not met. Refresh the diary.",ephemeral=True)
            if any(shown.get(name)!=record_fingerprint(row) for name,row in plan.items()):
                return await notice(i, True, "The diary evidence changed. Refresh and review the current proof before granting.",ephemeral=True)
            member=await i.guild.fetch_member(member_id)
            if not member_role(member) or await self.ticket_applicant(i.channel)!=member_id:
                return await notice(i, True, "Applicant is no longer a verified ticket owner.",ephemeral=True)
            role=i.guild.get_role(RANK_ROLE_IDS[tier])
            if role is None or role.managed or not role.is_assignable():
                return await notice(i, True, "Apex cannot assign that rank. Council must check role permissions and hierarchy.",ephemeral=True)
            existing_ids={r.id for r in member.roles}
            if any(role_id in existing_ids for role_id in RANK_ROLE_IDS[tier+1:]):
                return await notice(i, True, "Member already holds a higher PvM Diary rank.",ephemeral=True)
            previous=await self.store.one("SELECT status FROM diary_rank_awards WHERE member=? AND tier=?",(member_id,tier))
            if previous and previous["status"]=="approved":
                return await notice(i, True, "This diary rank was already approved.",ephemeral=True)
            ids=json.dumps(sorted(r["id"] for r in plan.values()))
            when=datetime.now(timezone.utc).isoformat()
            async with self.store.lock:
                for record in plan.values():
                    current=await self.store.one("SELECT * FROM submissions WHERE guild=? AND id=?",(GUILD,record["id"]))
                    if not current or current["status"]!="approved" or record_fingerprint(current)!=record_fingerprint(record):
                        return await notice(i, True, "PB evidence changed. Refresh and review again.",ephemeral=True)
                # The final grant is staff's attestation of the displayed proof
                # and any specifically flagged historical membership exceptions.
                for name,record in plan.items():
                    fp=record_fingerprint(record)
                    old=await self.store.one("SELECT * FROM diary_attestations WHERE fingerprint=?",(fp,))
                    team=int(bool(not verified_run(record,best.snapshot) or (old and old["team_verified"])))
                    toa=int(bool(record["activity"]=="Tombs of Amascut" or (old and old["invocation_300"])))
                    if not team and not toa:
                        continue
                    if old and old["team_verified"]==team and old["invocation_300"]==toa:
                        continue
                    evidence="Staff confirmed displayed evidence at final diary grant; ticket "+str(i.channel_id)
                    await self.store.conn.execute("INSERT OR REPLACE INTO diary_attestations VALUES (?,?,?,?,?,?,?)",(fp,record["id"],team,toa,evidence,i.user.id,when))
                    await self.store.conn.execute("INSERT INTO diary_verification_audit(pb,fingerprint,team_verified,invocation_300,evidence,reviewer,reviewed_at) VALUES (?,?,?,?,?,?,?)",(record["id"],fp,team,toa,evidence,i.user.id,when))
                await self.store.conn.execute("INSERT OR REPLACE INTO diary_rank_awards VALUES (?,?,?,?,?,?,?)",(member_id,tier,i.user.id,i.channel_id,when,ids,"pending"))
                await self.store.conn.commit()
            try:
                if native:
                    reviewer=await i.guild.fetch_member(i.user.id)
                    if not staff(reviewer) or reviewer.id==member_id or os.environ.get("NATIVE_DIARY_PUBLIC_GRANTS_ENABLED")!="true" or await self.ticket_applicant(i.channel,require_public=True)!=member_id:
                        return await notice(i, True, "Native diary authorization changed. No rank assigned.",ephemeral=True)
                if not legacy_diary_grant_allowed(best) or self.bridge_ranking_mode is not False:
                    return await notice(i, True, "Ranking authorization changed. No rank assigned.",ephemeral=True)
                if role not in member.roles:
                    await member.add_roles(role,reason=f"Novus PvM Diary approved by {i.user.id}")
                confirmed=await i.guild.fetch_member(member_id)
                if role.id not in {r.id for r in confirmed.roles}:
                    return await notice(i,True,"Staff decision saved; rank assignment not verified. Refresh and retry after checking permissions.",ephemeral=True)
            except discord.HTTPException:
                return await notice(i, True, "Discord did not allow the rank assignment. Council must check Apex permissions.",ephemeral=True)
            async with self.store.lock:
                await self.store.conn.execute("UPDATE diary_rank_awards SET status='approved' WHERE member=? AND tier=?",(member_id,tier))
                await self.store.conn.commit()
            logger.info("Diary rank approved member=%s tier=%s reviewer=%s",member_id,RANKS[tier],i.user.id)
        await self.update_ticket(i.channel,member_id,tier)
        await notice(i, True, f"{check()} {RANKS[tier]} granted.",ephemeral=True)

    def embed(self,guild,member_id,best,tier,*,ticket=False):
        counts,done,total=progress(best,tier)
        e=discord.Embed(
            title="✦ Novus PvM Diary",
            description=f"**{'Applicant' if ticket else 'Member'}:** <@{member_id}>\n**Selected Rank:** {rank_emoji(guild,tier)}{RANKS[tier]}",
            color=COLORS[tier],
        )
        if guild.icon:
            e.set_thumbnail(url=guild.icon.url)
        summary=[]
        for i,name in enumerate(RANKS):
            _,n,required=progress(best,i)
            summary.append(f"{rank_emoji(guild,i)}**{name}:** {n}/{required}")
        # The category headings carry the required counts, avoiding a second
        # dense summary. A zero-width spacer gives each section breathing room.
        e.add_field(name="Rank Progress",value="\n".join(summary)+"\n\u200b",inline=False)
        grouped={group:[] for group in GROUPS}
        link_budget=3500
        for name,group,cat,act,var,size,times in CHALLENGES:
            row=best.get(name)
            label=name.removeprefix("ToB ").removeprefix("CM ") if group in ("tob","cm") else ("300 Solo" if group=="toa" else name)
            if not row:
                line=f"{STATUS_INCOMPLETE} {label}: — / {times[tier]}"
            else:
                verified=getattr(best,"verified",None)
                mark=STATUS_WARNING if verified is not None and name not in verified else (check() if row["ms"]<=threshold(times[tier]) else STATUS_INCOMPLETE)
                actual=self.fmt(row["ms"]).removesuffix(".00")
                evidence=self.proof_link(row) or f"Proof #{row['id']}"
                if len(evidence)>min(750,link_budget):
                    evidence=f"Proof #{row['id']}"
                else:
                    link_budget-=len(evidence)
                line=f"{mark} {label}: **{actual}**/{times[tier]} {evidence}"
            grouped[group].append(line)
        for group,label,cap in zip(GROUPS,("Theatre of Blood","CoX Challenge Mode","Tombs of Amascut","Inferno / Colosseum"),RULES[tier]):
            heading=f"{label}  •  {min(counts[group],cap)}/{cap}"
            batch=[]
            for line in grouped[group]:
                if batch and len("\n".join(batch+[line]))>1000:
                    e.add_field(name=heading,value="\n".join(batch),inline=False)
                    heading="\u200b"
                    batch=[]
                batch.append(line)
            if batch:
                e.add_field(name=heading,value="\n".join(batch)+"\n\u200b",inline=False)
        time_status=f"{check() if done==total else STATUS_INCOMPLETE} **Challenges completed:** {done}/{total}"
        membership=getattr(best,"membership",None)
        if not getattr(best,"snapshot_available",False):
            checks=[time_status,f"{STATUS_WARNING} WOM sync unavailable • provisional"]
        elif not membership:
            checks=[time_status,f"{STATUS_WARNING} WOM membership not verified"]
        else:
            eligible=membership.get("tenure_eligible")
            today=datetime.now(ZoneInfo("America/New_York")).date()
            tenure_met=bool(eligible and today>=date.fromisoformat(eligible))
            checks=[time_status,
                    f"{check()} 3-month tenure met" if tenure_met else (f"{STATUS_PENDING} Tenure eligible: {date.fromisoformat(eligible).strftime('%b %d, %Y').replace(' 0', ' ')}" if eligible else f"{STATUS_WARNING} Tenure date unavailable")]
            if any(name not in best.verified for name in best if name!="ToA 300 Solo"):
                checks.append(f"{STATUS_WARNING} Review flagged team dates")
        if "ToA 300 Solo" in best and (best.verified is None or "ToA 300 Solo" not in best.verified):
            checks.append(f"{STATUS_WARNING} Confirm ToA 300 in proof")
        cp_status=getattr(best,"cp_skill_status",{})
        cp_held=[i for i,rank in enumerate(RANKS) if cp_status.get(rank.casefold())=="held"]
        if best.award is not None and best.award>=tier:
            checks.append(f"{check()} **{RANKS[best.award]} approved**")
        elif cp_held and max(cp_held)>=tier:
            checks.append(f"{check()} **{RANKS[max(cp_held)]} confirmed present**")
        elif review_plan(best,tier) and not any(state in ('reserved','dispatching','uncertain','not_held','unverified') for state in cp_status.values()):
            checks.append(f"{STATUS_PENDING} **Ready for final review**" if legacy_diary_grant_allowed(best) else f"{STATUS_PENDING} **Diary requirements met • Ranking eligibility pending**")
            if legacy_diary_grant_allowed(best) and not rank_ready(best,tier):
                checks.append("-# Grant confirms flagged evidence, including ToA 300 and historical team membership.")
        if getattr(best,'cp_skill_status_unavailable',False):
            checks.append(f"{STATUS_PENDING} Promotion journal verification pending")
        for rank,state in cp_status.items():
            labels={"reserved":"Grant reserved • staff review required",
                    "dispatching":"Grant awaiting reconciliation",
                    "uncertain":"Grant awaiting reconciliation",
                    "not_held":"Previously confirmed • role not currently held",
                    "unverified":"Previously confirmed • live role unverified"}
            if state in labels:
                checks.append(f"{STATUS_PENDING} **{rank.title()}:** {labels[state]}")
        if getattr(best,"proof_review_pending",False):
            checks.append(f"{STATUS_WARNING} Previously awarded rank evidence was replaced; staff review required. Earned rank retained.")
        e.add_field(name="Diary Status",value="\n".join(checks),inline=False)
        e.remove_footer()
        e.timestamp = datetime.now(timezone.utc)
        return e

    @app_commands.command(name="diary",description="View your Novus Apex PvM Diary progress")
    @app_commands.describe(member="Staff only: inspect another member's diary")
    @app_commands.guild_only()
    async def diary(self,i:discord.Interaction,member:discord.Member=None):
        if i.guild_id!=GUILD:
            return await notice(i, False, "Novus only.",ephemeral=True)
        if member is not None and member.id!=i.user.id and not staff(i.user):
            return await notice(i, False, "Only staff can inspect another member's diary.",ephemeral=True)
        target=member or i.user
        if not member_role(target):
            return await notice(i, False, "The PvM Diary is for current Novus Members.",ephemeral=True)
        await i.response.defer(ephemeral=True,thinking=True)
        best=await self.best(target.id)
        await notice(i, True, embed=self.embed(i.guild,target.id,best,0),view=DiaryView(self,target.id,best),ephemeral=True,allowed_mentions=discord.AllowedMentions.none())

    async def approved_skill_ticket_applicant(self,ch):
        """Live grants must preserve the native public-ticket authorization boundary."""
        if not isinstance(ch,discord.TextChannel) or ch.guild.id!=GUILD:
            return None
        try:
            live=await ch.guild.fetch_channel(ch.id)
        except discord.HTTPException:
            return None
        if not isinstance(live,discord.TextChannel) or live.id!=ch.id or live.guild.id!=GUILD:
            return None
        native=native_diary_marker(live.topic)
        if native and os.environ.get("NATIVE_DIARY_PUBLIC_GRANTS_ENABLED")!="true":
            return None
        return await self.ticket_applicant(live,require_public=native)

    async def ticket_applicant(self,ch,*,require_public=False):
        if not isinstance(ch,discord.TextChannel) or ch.guild.id!=GUILD or ch.category_id!=CATEGORY:
            return None
        guild=ch.guild
        native=native_diary_marker(ch.topic)
        if require_public and not native:
            return None
        if native:
            try:
                ch=await guild.fetch_channel(ch.id)
            except discord.HTTPException:
                return None
            if not isinstance(ch,discord.TextChannel) or ch.category_id!=CATEGORY or not guild.chunked or not guild.me:
                return None
            if not native_diary_marker(ch.topic) or ch.overwrites_for(guild.default_role).view_channel is not False:
                return None
        if ch.permissions_for(guild.default_role).view_channel:
            return None
        # Fail closed on broadly readable tickets.
        for role in guild.roles:
            if role.id not in STAFF and not role.is_bot_managed() and not role.permissions.administrator and ch.permissions_for(role).view_channel:
                return None
        ids=[]
        for target,overwrite in ch.overwrites.items():
            if overwrite.view_channel is not True or isinstance(target,discord.Role) or guild.get_role(target.id):
                continue
            try:
                m=target if isinstance(target,discord.Member) else await guild.fetch_member(target.id)
            except discord.HTTPException:
                return None
            if not m.bot:
                ids.append(m)
        if native_diary_marker(ch.topic):
            expected=native_diary_owner(ch.topic)
            pilot=os.environ.get("NATIVE_DIARY_PILOT_USER_ID","")
            public=os.environ.get("NATIVE_DIARY_PUBLIC_ENABLED")=="true"
            if not expected or len(ids)!=1 or ids[0].id!=expected or (not public and (require_public or pilot!=str(expected))):
                return None
            try:
                candidate=await guild.fetch_member(expected)
            except discord.HTTPException:
                return None
            if candidate.bot:
                return None
            allowed=set(STAFF)|{expected,SYNC,guild.me.id}
            for target,overwrite in ch.overwrites.items():
                if overwrite.view_channel is True and target.id not in allowed:
                    return None
            for bot_id in (SYNC,guild.me.id):
                member=guild.get_member(bot_id)
                if not member or not member.bot or ch.overwrites_for(member).view_channel is not True:
                    return None
                perms=ch.permissions_for(member)
                if not (perms.view_channel and perms.send_messages and perms.read_message_history):
                    return None
            for member in guild.members:
                if member.id==guild.owner_id or member.guild_permissions.administrator:
                    continue
                permitted=member.id in {expected,SYNC,guild.me.id} or bool({role.id for role in member.roles}&set(STAFF))
                if ch.permissions_for(member).view_channel!=permitted:
                    return None
            if not member_role(candidate) or not ch.permissions_for(candidate).view_channel or not ch.permissions_for(candidate).send_messages:
                return None
            saved=await self.store.one("SELECT member FROM diary_ticket_previews WHERE channel=?",(ch.id,))
            if saved and saved["member"]!=expected:
                return None
            async for message in ch.history(limit=30,oldest_first=True):
                elapsed=(message.created_at-ch.created_at).total_seconds()
                if elapsed>600:
                    break
                if elapsed<0:
                    continue
                if public and native_diary_receipt(message,ch.id,expected,public=True):
                    return expected
                if not require_public and pilot==str(expected) and native_diary_receipt(message,ch.id,expected):
                    return expected
            return None
        opener=diary_topic_owner(ch.topic)
        saved=await self.store.one("SELECT member FROM diary_ticket_previews WHERE channel=?",(ch.id,))
        # Prefer the verified existing applicant, not the number of invited people.
        if saved:
            expected=saved["member"]
            if opener is not None and opener!=expected:
                return None
        else:
            expected=opener
            if expected is None and len(ids)==1:
                expected=ids[0].id
        if expected is None:
            return None
        candidates=[m for m in ids if m.id==expected and member_role(m)
                    and ch.permissions_for(m).view_channel and ch.permissions_for(m).send_messages]
        if len(candidates)!=1:
            return None
        # Require the original open ticket controls. For a new ambiguous
        # multi-person ticket, trust only the configured MEE6 author.
        async for message in ch.history(limit=30,oldest_first=True):
            elapsed=(message.created_at-ch.created_at).total_seconds()
            if elapsed>600:
                break
            if elapsed<0 or not diary_opening(message):
                continue
            if not saved and len(ids)>1 and message.author.id!=MEE6_ID:
                continue
            return expected
        return None

    async def notify_native_review(self,ch,member_id,tier):
        # Only an eligible applicant selecting a rank in a real production
        # ticket triggers a single staff notification. Never ping on refresh,
        # pilot interactions, staff inspections or a repeated selection.
        try:
            if not native_diary_marker(ch.topic) or await self.ticket_applicant(ch,require_public=True)!=member_id:
                return
            roles=[ch.guild.get_role(rid) for rid in sorted(DIARY_REVIEW_NOTIFY_ROLES)]
            perms=ch.permissions_for(ch.guild.me)
            if not DIARY_REVIEW_NOTIFY_ROLES.issubset(set(STAFF)) or not perms.send_messages or any(role is None or not ch.permissions_for(role).view_channel or (not role.mentionable and not perms.mention_everyone) for role in roles):
                logger.warning("Diary staff notice withheld; role access or mention permission unavailable")
                return
            async with self.store.lock:
                cur=await self.store.conn.execute("INSERT OR IGNORE INTO native_diary_review_notices VALUES (?,?,?,NULL)",(ch.id,member_id,tier))
                await self.store.conn.commit()
                if cur.rowcount!=1:
                    return
            msg=await ch.send(" ".join(role.mention for role in roles)+f" {check()} **{RANKS[tier]} ready for review**",
                allowed_mentions=discord.AllowedMentions(roles=roles,users=False,everyone=False,replied_user=False))
            async with self.store.lock:
                await self.store.conn.execute("UPDATE native_diary_review_notices SET message=? WHERE channel=?",(msg.id,ch.id))
                await self.store.conn.commit()
            logger.info("Native diary review notification sent channel=%s message=%s",ch.id,msg.id)
        except Exception:
            # Preserve any uncertain reservation rather than risk repeated pings.
            logger.exception("Native diary notification withheld or pending reconciliation")

    async def save_ticket(self,channel,member,message,tier):
        async with self.store.lock:
            await self.store.conn.execute("INSERT OR REPLACE INTO diary_ticket_previews VALUES (?,?,?,?)",(channel,member,message,tier))
            await self.store.conn.commit()

    def is_diary_message(self,msg,member):
        if msg.author.id!=self.bot.user.id:
            return False
        return any(
            e.footer.text==f"Novus Apex • Diary preview • {member}"
            or ((e.footer.text in ("Novus Apex","Novus Apex • Diary Preview","Novus Apex • PvM Diary","Novus Apex - PvM Diary") or (not e.footer.text and e.title=="✦ Novus PvM Diary")) and (e.description or "").split("\n",1)[0]==f"**Applicant:** <@{member}>")
            for e in msg.embeds
        )

    async def publish(self,ch):
        if not isinstance(ch,discord.TextChannel) or ch.guild.id!=GUILD or ch.category_id!=CATEGORY:
            return
        if self.started is None or ch.created_at<self.started:
            return
        async with self.locks.setdefault(ch.id,asyncio.Lock()):
            if await self.store.one("SELECT 1 FROM diary_ticket_previews WHERE channel=?",(ch.id,)):
                return
            member=await self.ticket_applicant(ch)
            if member is None:
                return
            async for msg in ch.history(limit=100):
                if self.is_diary_message(msg,member):
                    await self.save_ticket(ch.id,member,msg.id,0)
                    return
            best=await self.best(member)
            if await self.ticket_applicant(ch)!=member:
                return
            msg=await ch.send(embed=self.embed(ch.guild,member,best,0,ticket=True),view=DiaryView(self,member,best,ticket=True),allowed_mentions=discord.AllowedMentions.none())
            await self.save_ticket(ch.id,member,msg.id,0)
            logger.info("Diary application posted ticket=%s message=%s",ch.id,msg.id)

    @commands.Cog.listener()
    async def on_guild_channel_create(self,ch):
        if isinstance(ch,discord.TextChannel) and ch.guild.id==GUILD and ch.category_id==CATEGORY:
            try:
                # MEE6 may finish applying overwrites shortly after creation.
                for delay in (2,5,15,30):
                    await asyncio.sleep(delay)
                    await self.publish(ch.guild.get_channel(ch.id) or ch)
                    if await self.store.one("SELECT 1 FROM diary_ticket_previews WHERE channel=?",(ch.id,)):
                        break
            except Exception:
                logger.exception("Diary ticket preview failed")

    @commands.Cog.listener()
    async def on_guild_channel_update(self,before,after):
        try:
            await self.publish(after)
        except Exception:
            logger.exception("Diary ticket update failed")

    @commands.Cog.listener()
    async def on_ready(self):
        if self.recovered:
            return
        self.recovered=True
        guild=self.bot.get_guild(GUILD)
        category=guild.get_channel(CATEGORY) if guild else None
        if isinstance(category,discord.CategoryChannel):
            for ch in category.text_channels:
                try:
                    await self.publish(ch)
                except Exception:
                    logger.exception("Diary ticket recovery failed")
        await self.membership_snapshot()
        self.retry_wom_bridge.start()
        self.refresh_ticket_cards.start()
        if self.skill_recovery is not None:
            self.reconcile_skill_grants.start()
        logger.info("Novus Apex diary ready; WOM bridge and staff review controls enabled")

    @tasks.loop(minutes=1)
    async def retry_wom_bridge(self):
        # Start order between independent services must not strand the diary.
        # A successful first read refreshes the existing private ticket cards.
        previously_ready=self.bridge_logged
        snapshot=await self.membership_snapshot()
        if snapshot is not None and not previously_ready:
            await self.refresh_ticket_cards()

    @tasks.loop(minutes=10)
    async def reconcile_skill_grants(self):
        if self.skill_recovery is None:
            return
        try:
            await self.skill_recovery.cycle(self.bot.get_guild(GUILD))
        except Exception:
            logger.exception("Skill grant recovery scan failed; no role requests sent")

    @tasks.loop(hours=2)
    async def refresh_ticket_cards(self):
        # Re-render only saved private tickets. Never create a new message here.
        guild=self.bot.get_guild(GUILD)
        if not guild:
            return
        for row in await self.store.all("SELECT * FROM diary_ticket_previews"):
            ch=guild.get_channel(row["channel"])
            if ch is None:
                continue
            try:
                async with self.locks.setdefault(ch.id,asyncio.Lock()):
                    current=await self.store.one("SELECT * FROM diary_ticket_previews WHERE channel=?",(ch.id,))
                    if not current or await self.ticket_applicant(ch)!=current["member"]:
                        continue
                    msg=await ch.fetch_message(current["message"])
                    if not self.is_diary_message(msg,current["member"]):
                        continue
                    best=await self.best(current["member"])
                    if await self.ticket_applicant(ch)!=current["member"]:
                        continue
                    await msg.edit(embed=self.embed(guild,current["member"],best,current["tier"],ticket=True),view=DiaryView(self,current["member"],best,current["tier"],ticket=True),allowed_mentions=discord.AllowedMentions.none())
                await asyncio.sleep(1)
            except discord.NotFound:
                continue
            except Exception:
                logger.exception("Diary ticket card refresh failed channel=%s",row["channel"])

async def install(bot,store,fmt,show_proof,proof_link,refresh_proofs):
    cog=DiaryCog(bot,store,fmt,show_proof,proof_link,refresh_proofs)
    await cog.initialize()
    await bot.add_cog(cog)
    if cog.skill_authority is not None:
        from contributions_ca_review_discord import install_ca_review
        cog.ca_review_command=install_ca_review(bot,cog.skill_authority)
