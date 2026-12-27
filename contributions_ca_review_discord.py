"""Private CA review from a complete, authenticated Sync daily audit.

The audit is only a navigation surface, never evidence or grant authority.
Every review and confirmation rechecks channel privacy and staff membership.
"""
import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import discord

from contributions_skill_review import REVIEW_TTL, live_role_ids
from contributions_skill_review_discord import ApprovedSkillConfirmation, review_embed
from novus_channels import GUILD_ID, MOD_CHAT_ID, SYNC_BOT_ID
from novus_roles import STAFF_IDS

log = logging.getLogger(__name__)
CA_RANKS = ("master", "grandmaster")


def complete_ca_audit(message, *, now=None):
    """Reject historical, incomplete, webhook and non-ranking-mode audits."""
    now = now or datetime.now(timezone.utc)
    if (getattr(getattr(message, "guild", None), "id", None) != GUILD_ID
            or getattr(getattr(message, "channel", None), "id", None) != MOD_CHAT_ID
            or getattr(getattr(message, "author", None), "id", None) != SYNC_BOT_ID
            or not getattr(message.author, "bot", False)
            or getattr(message, "webhook_id", None) is not None):
        return False
    created = message.created_at
    if not timedelta(0) <= now - created <= timedelta(hours=48):
        return False
    day = created.astimezone(ZoneInfo("America/New_York")).date()
    days = (day, day - timedelta(days=1))
    footers = {value for d in days for value in
               (d.isoformat(), f"{d.strftime('%B')} {d.day}, {d.year}")}
    return any(
        e.title in ("Daily Audit", "NOVUS | Daily Audit")
        and e.footer.text in footers
        and any(f.name == "Combat Achievement Audit"
                and any(marker in (f.value or "") for marker in ("new rank grants require NP eligibility","new rank grants require CP eligibility"))
                for f in e.fields)
        for e in message.embeds
    )


def private_staff_channel(channel, guild):
    """Conservative: no ordinary roles or non-staff humans may read the channel."""
    if (not isinstance(channel, discord.TextChannel) or channel.id != MOD_CHAT_ID
            or channel.guild.id != GUILD_ID or guild.id != GUILD_ID
            or not guild.chunked or not guild.me
            or channel.overwrites_for(guild.default_role).view_channel is not False
            or channel.permissions_for(guild.default_role).view_channel):
        return False
    for role in guild.roles:
        if (role.id not in STAFF_IDS and not role.is_bot_managed()
                and not role.permissions.administrator
                and channel.permissions_for(role).view_channel):
            return False
    for member in guild.members:
        if (not member.bot and not member.guild_permissions.administrator
                and not any(r.id in STAFF_IDS for r in member.roles)
                and channel.permissions_for(member).view_channel):
            return False
    # Explicit member overwrites must also resolve against the populated cache,
    # so an unknown or stale non-staff overwrite cannot pass.
    for target, overwrite in channel.overwrites.items():
        if overwrite.view_channel is True and not isinstance(target, discord.Role):
            member = guild.get_member(target.id)
            if member is None:
                return False
            if (not member.bot and not member.guild_permissions.administrator
                    and not any(r.id in STAFF_IDS for r in member.roles)):
                return False
    return True


class CAAuditContext:
    def __init__(self, interaction, message_id, *, environ=None):
        self.guild_id = interaction.guild_id
        self.reviewer_id = interaction.user.id
        self.message_id = message_id
        self.env = os.environ if environ is None else environ

    async def check(self, interaction, review=None):
        if (self.env.get("CP_CA_STAFF_REVIEW_ENABLED") != "true"
                or self.guild_id != GUILD_ID or interaction.guild_id != GUILD_ID
                or interaction.channel_id != MOD_CHAT_ID
                or interaction.user.id != self.reviewer_id
                or (review is not None and
                    (review.guild_id != GUILD_ID or review.reviewer_id != self.reviewer_id
                     or review.rank not in CA_RANKS))):
            return False
        guild = interaction.guild
        try:
            channel = await guild.fetch_channel(MOD_CHAT_ID)
            reviewer = await guild.fetch_member(self.reviewer_id)
            if (not live_role_ids(reviewer, GUILD_ID, self.reviewer_id) & STAFF_IDS
                    or not private_staff_channel(channel, guild)
                    or not channel.permissions_for(reviewer).view_channel):
                return False
            message = await channel.fetch_message(self.message_id)
            return message.id == self.message_id and complete_ca_audit(message)
        except Exception as exc:
            log.info("CA audit context withheld: %s", type(exc).__name__)
            return False


class CAReviewPicker(discord.ui.View):
    def __init__(self, authority, context):
        super().__init__(timeout=REVIEW_TTL)
        self.authority, self.context = authority, context
        self.member_id = None
        self.rank = None
        self.lock = asyncio.Lock()

    async def interaction_check(self, interaction):
        if (interaction.guild_id != self.context.guild_id
                or interaction.channel_id != MOD_CHAT_ID
                or interaction.user.id != self.context.reviewer_id):
            await interaction.response.send_message("Only the original staff reviewer can use this.",
                                                    ephemeral=True)
            return False
        return True

    def enable_review(self):
        self.review_button.disabled = self.member_id is None or self.rank not in CA_RANKS

    @discord.ui.select(cls=discord.ui.UserSelect, placeholder="Select member", row=0,
                       min_values=1, max_values=1)
    async def member_select(self, interaction, select):
        selected = select.values[0]
        self.member_id = selected.id if selected.id != self.context.reviewer_id and not selected.bot else None
        self.enable_review()
        await interaction.response.edit_message(view=self)

    @discord.ui.select(placeholder="Select CA rank", row=1, min_values=1, max_values=1,
                       options=[discord.SelectOption(label="Master", value="master"),
                                discord.SelectOption(label="Grandmaster", value="grandmaster")])
    async def rank_select(self, interaction, select):
        self.rank = select.values[0]
        self.enable_review()
        await interaction.response.edit_message(view=self)

    @discord.ui.button(label="Review Eligibility", style=discord.ButtonStyle.primary,
                       disabled=True, row=2)
    async def review_button(self, interaction, button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        async with self.lock:
            try:
                if self.member_id is None or self.rank not in CA_RANKS or not await self.context.check(interaction):
                    raise PermissionError("Private CA audit required")
                member_id, rank = self.member_id, self.rank
                review = await self.authority.preview(interaction.guild, interaction.user.id,
                                                      member_id, rank)
                if not await self.context.check(interaction, review):
                    raise PermissionError("Private CA audit no longer authorized")
                embed=review_embed(review, approved=True)
                records=await asyncio.to_thread(self.authority.journal.member_records,GUILD_ID,member_id)
                if not await self.context.check(interaction,review):
                    raise PermissionError("Private CA audit no longer authorized")
                open_records=[r for r in records if r.state in ("reserved","dispatching","uncertain")]
                if open_records:
                    record=open_records[0]
                    embed.add_field(name="Existing Promotion Record",
                        value=f"{record.intent.rank.title()} • {record.state}\nRecord {record.intent.action_id}\nStaff reconciliation required.",inline=False)
                kwargs = {"embed": embed, "ephemeral": True,
                          "allowed_mentions": discord.AllowedMentions.none()}
                if review.status == "review_required" and not open_records:
                    kwargs["view"] = ApprovedSkillConfirmation(self.authority, review,
                        MOD_CHAT_ID, context_check=self.context.check)
                await interaction.followup.send(**kwargs)
            except Exception as exc:
                log.info("CA review withheld: %s", type(exc).__name__)
                await interaction.followup.send("Private audit or verified eligibility unavailable. No rank assigned.",
                                                ephemeral=True)


def install_ca_review(bot, authority, *, environ=None):
    env = os.environ if environ is None else environ
    if env.get("CP_CA_STAFF_REVIEW_ENABLED") != "true" or authority is None:
        return None

    async def review_ca(interaction: discord.Interaction, message: discord.Message):
        await interaction.response.defer(ephemeral=True, thinking=True)
        context = CAAuditContext(interaction, message.id, environ=env)
        if not await context.check(interaction):
            return await interaction.followup.send("Use a recent complete Novus Sync ranking-mode daily audit in mod-chat.",
                                                   ephemeral=True)
        try:
            summary=await asyncio.to_thread(authority.journal.open_summary)
            if not await context.check(interaction):
                raise PermissionError("Private CA audit no longer authorized")
        except Exception:
            return await interaction.followup.send("Promotion journal or private context unavailable.",ephemeral=True)
        description="Select the member and CA rank to review."
        if any(summary.values()):
            description+=f"\n-# Open promotion records: {summary['reserved']} reserved · {summary['dispatching']} dispatching · {summary['uncertain']} uncertain"
        await interaction.followup.send(description, view=CAReviewPicker(authority, context),
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    command = discord.app_commands.ContextMenu(name="Review CA Rank", callback=review_ca)
    bot.tree.add_command(command, guild=discord.Object(id=GUILD_ID))
    return command
