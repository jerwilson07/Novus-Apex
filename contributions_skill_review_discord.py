"""Optional private CP skill-review preview, never a grant or point award."""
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


def configured_skill_review(diary_cog,environ=None):
    env=os.environ if environ is None else environ
    if env.get("CP_SKILL_REVIEW_PREVIEW_ENABLED")!="true":
        return None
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
        raise ValueError("Persistent CP ledger required")
    reports=ContributionReports(ReadOnlyLedger(directory/"review.sqlite3"))
    async def load():
        return await asyncio.to_thread(fetch_apex_rank_https,url,token,expected_host=host)
    return SkillReviewPreflight(reports,load,diary_cog)


def review_embed(review):
    status={"review_required":"Eligible for draft review","already_held":"Rank or higher already held",
            "not_eligible":"Requirements outstanding"}.get(review.status,"Evidence pending")
    if review.confirmed:
        status="Draft review confirmed"
    role=review.rank.title()
    embed=discord.Embed(title=f"✦ Novus | {role} Review",color=CHAMPAGNE,
        description=f"**Member:** <@{review.member_id}>\n**Status:** {status}")
    embed.add_field(name="Clan Points",value=f"{review.reviewed_cp:,} / {review.required_cp:,} CP")
    embed.add_field(name="Tenure",value=f"{review.completed_months} / {review.required_months} months")
    embed.add_field(name="Verified evidence",value="Met" if review.achievement_verified else "Pending",inline=False)
    embed.set_footer(text="Draft only • No rank or CP changes")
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
        await interaction.response.defer(ephemeral=True,thinking=True)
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
                # Disable the original ephemeral prompt; no role writer exists here.
                if interaction.message:
                    await interaction.message.edit(view=None)
                await interaction.followup.send(embed=review_embed(fresh),ephemeral=True,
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
        await interaction.followup.send("Verified CP eligibility is unavailable. No ranks were assigned.",ephemeral=True)
