"""Private draft preview and separately configured approved-policy skill review."""
import asyncio
import logging
import os
import re
from pathlib import Path

import discord

from contributions_membership import fetch_apex_rank_https
from contributions_reports import ContributionReports
from contributions_skill_review import SkillReviewPreflight, REVIEW_TTL
from contributions_trial_projection import ReadOnlyLedger
from novus_brand_palette import CHAMPAGNE

log=logging.getLogger(__name__)


def _configured_reader(diary_cog,env):
    host=env.get("CP_APEX_EVIDENCE_HTTPS_HOST","")
    url=env.get("CP_APEX_RANK_HTTPS_URL","")
    token=env.get("CP_APEX_EVIDENCE_HTTPS_TOKEN","")
    if (not re.fullmatch(r"[a-z0-9-]+\.up\.railway\.app",host)
            or url!="https://"+host+"/contributions/rank-evidence"
            or not re.fullmatch(r"[0-9a-f]{64}",token)
            or token in (env.get("CP_MEMBERSHIP_HTTPS_TOKEN"),env.get("RANKING_REGISTRY_TOKEN"),
                         env.get("CP_TRIAL_PROJECTION_TOKEN"))):
        raise ValueError("Dedicated rank-evidence transport required")
    root=Path("/data")
    directory=root/"clan_points"
    if not os.path.ismount(root) or directory.is_symlink():
        raise ValueError("Persistent NP ledger required")
    reports=ContributionReports(ReadOnlyLedger(directory/"review.sqlite3"))
    async def load():
        return await asyncio.to_thread(fetch_apex_rank_https,url,token,expected_host=host)
    return SkillReviewPreflight(reports,load,diary_cog)


def configured_skill_review(diary_cog,environ=None):
    env=os.environ if environ is None else environ
    if env.get("CP_SKILL_REVIEW_PREVIEW_ENABLED")!="true":
        return None
    return _configured_reader(diary_cog,env)


def configured_approved_skill_authority(diary_cog,environ=None):
    """Open only a mounted, explicitly pinned approved artifact; never use the repo draft."""
    env=os.environ if environ is None else environ
    if (env.get("CP_MEMBERSHIP_APPROVAL_ENABLED")!="true"
            or env.get("CP_SKILL_GRANTS_ENABLED")!="true"):
        return None
    import json
    from contributions_trial_projection import unique_fields
    from contributions_approved_skill_authority import ApprovedSkillAuthority
    from contributions_skill_grant_journal import SkillGrantJournal
    pin=env.get("CP_SKILL_APPROVED_POLICY_SHA256","")
    if not re.fullmatch(r"[0-9a-f]{64}",pin):
        raise ValueError("Exact approved skill policy digest required")
    reader=_configured_reader(diary_cog,env)
    directory=Path("/data")/"clan_points"
    path=directory/"approved-skill-policy.json"
    if not path.is_file() or path.is_symlink() or not 0<path.stat().st_size<=65536:
        raise ValueError("Separate approved skill policy artifact required")
    document=json.loads(path.read_text(encoding="utf-8"),object_pairs_hook=unique_fields)
    if not isinstance(document,dict) or not isinstance(document.get("version"),str):
        raise ValueError("Invalid approved skill policy document")
    version=document["version"]
    journal=SkillGrantJournal(directory/"skill-grants.sqlite3",
        approved_policy_digests={version:pin},approved_policy_documents={version:document})
    return ApprovedSkillAuthority(reader,journal,version,environ=env)


def review_embed(review,*,approved=False):
    status={"review_required":"Eligible for staff approval" if approved else "Eligible for draft review","already_held":"Rank or higher already held",
            "not_eligible":"Requirements outstanding"}.get(review.status,"Evidence pending")
    if review.confirmed:
        status="Draft review confirmed"
    role=review.rank.title()
    embed=discord.Embed(title=f"✦ Novus | {role} Review",color=CHAMPAGNE,
        description=f"**Member:** <@{review.member_id}>\n**Status:** {status}")
    embed.add_field(name="Novus Points",value=f"{review.reviewed_cp:,} / {review.required_cp:,} NP")
    embed.add_field(name="Tenure",value=f"{review.completed_months} / {review.required_months} months")
    embed.add_field(name="Verified evidence",value="Met" if review.achievement_verified else "Pending",inline=False)
    embed.set_footer(text="Approved policy • Rechecked on confirmation" if approved else "Draft only • No rank or NP changes")
    return embed


class SkillReviewConfirmation(discord.ui.View):
    def __init__(self,service,review,channel_id,ticket_owner):
        super().__init__(timeout=REVIEW_TTL)
        self.service,self.review,self.channel_id,self.ticket_owner=service,review,channel_id,ticket_owner
        self.lock=asyncio.Lock()

    async def interaction_check(self,interaction):
        if (interaction.guild_id!=self.review.guild_id or interaction.channel_id!=self.channel_id
                or interaction.user.id!=self.review.reviewer_id):
            await interaction.response.send_message("This draft review belongs to its original reviewer.",ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Confirm Draft Review",style=discord.ButtonStyle.secondary)
    async def confirm(self,interaction:discord.Interaction,button:discord.ui.Button):
        await interaction.response.defer()
        async with self.lock:
            if self.review.confirmed:
                return await interaction.followup.send("This draft review was already confirmed.",ephemeral=True)
            try:
                if os.environ.get("CP_SKILL_REVIEW_PREVIEW_ENABLED")!="true" or await self.ticket_owner(interaction.channel)!=self.review.member_id:
                    raise PermissionError("Original preview ticket no longer authorized")
                fresh=await self.service.confirm(interaction.guild,interaction.user.id,self.review)
                if await self.ticket_owner(interaction.channel)!=fresh.member_id:
                    raise PermissionError("Ticket ownership changed")
                self.review=fresh
                # Update the originating ephemeral review through its interaction token.
                await interaction.edit_original_response(embed=review_embed(fresh),view=None,
                    allowed_mentions=discord.AllowedMentions.none())
            except Exception as exc:
                log.info("Draft skill review withheld: %s",type(exc).__name__)
                await interaction.followup.send("Review unavailable or evidence changed. Refresh the ticket and review again. No ranks were assigned.",ephemeral=True)


async def show_ticket_review(interaction,service,member_id,rank,ticket_owner):
    await interaction.response.defer(ephemeral=True,thinking=True)
    try:
        if os.environ.get("CP_SKILL_REVIEW_PREVIEW_ENABLED")!="true" or await ticket_owner(interaction.channel)!=member_id:
            raise PermissionError("Verified review ticket required")
        review=await service.preview(interaction.guild,interaction.user.id,member_id,rank)
        if await ticket_owner(interaction.channel)!=member_id:
            raise PermissionError("Ticket owner changed")
        view=SkillReviewConfirmation(service,review,interaction.channel_id,ticket_owner) if review.status=="review_required" else None
        kwargs={"embed":review_embed(review),"ephemeral":True,"allowed_mentions":discord.AllowedMentions.none()}
        if view is not None:
            kwargs["view"]=view
        await interaction.followup.send(**kwargs)
    except Exception as exc:
        log.info("Draft skill preview withheld: %s",type(exc).__name__)
        await interaction.followup.send("Verified NP eligibility is unavailable. No ranks were assigned.",ephemeral=True)


class ApprovedSkillConfirmation(discord.ui.View):
    """Restricted to the original reviewer and a revalidated private context."""
    def __init__(self,authority,review,channel_id,ticket_owner=None,*,context_check=None):
        super().__init__(timeout=REVIEW_TTL)
        if (ticket_owner is None)==(context_check is None) or not callable(ticket_owner if ticket_owner is not None else context_check):
            raise ValueError("Exactly one trusted private review context required")
        self.authority,self.review,self.channel_id,self.ticket_owner=authority,review,channel_id,ticket_owner
        self.context_check=context_check
        self.lock=asyncio.Lock()
        self.finished=False

    async def interaction_check(self,interaction):
        if (interaction.guild_id!=self.review.guild_id or interaction.channel_id!=self.channel_id
                or interaction.user.id!=self.review.reviewer_id):
            await interaction.response.send_message("This review belongs to its original reviewer.",ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Confirm Rank Grant",style=discord.ButtonStyle.success)
    async def confirm(self,interaction:discord.Interaction,button:discord.ui.Button):
        await interaction.response.defer()
        async with self.lock:
            if self.finished:
                return await interaction.followup.send("This review has already been processed.",ephemeral=True)
            async def context_guard():
                if (interaction.guild_id!=self.review.guild_id or interaction.channel_id!=self.channel_id
                        or interaction.user.id!=self.review.reviewer_id):
                    return False
                if self.context_check is not None:
                    return await self.context_check(interaction,self.review) is True
                return await self.ticket_owner(interaction.channel)==self.review.member_id
            try:
                record=await self.authority.confirm_and_grant(interaction.guild,interaction.user.id,self.review,
                    action_id=interaction.id,context_guard=context_guard)
                self.finished=True
                same=record.intent.action_id==interaction.id
                statuses={"confirmed_present":"Rank confirmed present","already_present":"Rank was already present",
                    "cancelled":"Grant cancelled before a role request","uncertain":"Grant requires reconciliation",
                    "dispatching":"Grant requires reconciliation","reserved":"Grant reserved; review required"}
                status=statuses.get(record.state,"Review required")
                if not same:
                    status=f"Existing {record.intent.rank.title()} decision: {status}. No new role request."
                result=discord.Embed(title=f"✦ Novus | {self.review.rank.title()} Review",color=CHAMPAGNE,
                    description=f"**Member:** <@{self.review.member_id}>\n**Status:** {status}")
                result.set_footer(text=f"Promotion record {record.intent.action_id}")
                await interaction.edit_original_response(embed=result,view=None,
                    allowed_mentions=discord.AllowedMentions.none())
            except Exception as exc:
                # A role request may already have been claimed. Never report
                # failure or encourage a blind retry when the outcome is unknown.
                log.info("Approved skill review not confirmed: %s",type(exc).__name__)
                self.finished=True
                await interaction.followup.send("Grant not confirmed. Check the promotion record before retrying.",ephemeral=True)


async def show_approved_ticket_review(interaction,authority,member_id,rank,ticket_owner):
    await interaction.response.defer(ephemeral=True,thinking=True)
    try:
        if await ticket_owner(interaction.channel)!=member_id:
            raise PermissionError("Verified private review ticket required")
        review=await authority.preview(interaction.guild,interaction.user.id,member_id,rank)
        if await ticket_owner(interaction.channel)!=member_id:
            raise PermissionError("Ticket owner changed")
        kwargs={"embed":review_embed(review,approved=True),"ephemeral":True,
                "allowed_mentions":discord.AllowedMentions.none()}
        if review.status=="review_required":
            kwargs["view"]=ApprovedSkillConfirmation(authority,review,interaction.channel_id,ticket_owner)
        await interaction.followup.send(**kwargs)
    except Exception as exc:
        log.info("Approved skill review withheld: %s",type(exc).__name__)
        await interaction.followup.send("Approved policy or verified eligibility is unavailable.",ephemeral=True)
