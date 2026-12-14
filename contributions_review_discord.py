"""Explicit Discord delivery adapter for committed CP review jobs.

Not a cog or listener; construction does not start tasks or change Discord.
Only the exact bound Apex-owned drop message may be edited or removed.
"""
from datetime import datetime
import discord
from contributions_policy import GUILD_ID, DROPS_CHANNEL_ID, positive_int
from contributions_review_ui import render_approved, notify_denial

class DiscordReviewAdapter:
    def __init__(self, bot):
        self.bot = bot

    def _guard(self, job, kind):
        state = {"approve":"approved","deny":"denied"}[kind]
        bot_id = getattr(getattr(self.bot,"user",None),"id",None)
        if (not self.bot.is_ready() or job.get("kind") != kind
                or job.get("state") != state or job.get("channel_id") != DROPS_CHANNEL_ID
                or not positive_int(bot_id) or job.get("bot_id") != bot_id
                or not positive_int(job.get("message_id"))):
            raise ValueError("Invalid committed Novus review delivery")

    async def _channel(self):
        channel = self.bot.get_channel(DROPS_CHANNEL_ID)
        if channel is None:
            channel = await self.bot.fetch_channel(DROPS_CHANNEL_ID)
        if (getattr(channel,"id",None) != DROPS_CHANNEL_ID
                or getattr(getattr(channel,"guild",None),"id",None) != GUILD_ID):
            raise ValueError("Unexpected review channel")
        return channel

    async def _message(self, job, channel):
        message = await channel.fetch_message(job["message_id"])
        if (message.id != job["message_id"] or message.author.id != job["bot_id"]
                or getattr(message.channel,"id",None) != DROPS_CHANNEL_ID
                or getattr(getattr(message,"guild",None),"id",None) != GUILD_ID
                or getattr(message,"webhook_id",None) is not None):
            raise ValueError("Bound message ownership mismatch")
        return message

    async def approve_card(self, job):
        self._guard(job,"approve")
        gp, fixed = job.get("drop_value_gp"), job.get("fixed_reward")
        if type(fixed) is not bool or (fixed and gp is not None) or (not fixed and not positive_int(gp)):
            raise ValueError("Immutable review valuation unavailable")
        channel = await self._channel()
        message = await self._message(job,channel)
        original = discord.Embed.from_dict(job["original_embed"])
        # Preserve existing message attachments. Never reconstruct the card
        # from already decorated content or fetch arbitrary evidence URLs.
        await render_approved(message,original,job["allocation"],
                              reviewer_name=job["reviewer_name"],
                              reviewed_at=datetime.fromisoformat(job["occurred_at"]),
                              committed_state=job["state"],
                              drop_value_gp=gp,fixed_reward=fixed)
        return True

    async def deny_dm(self, job):
        self._guard(job,"deny")
        if job.get("dm_state") not in ("pending","sending") or not positive_int(job.get("submitter")):
            raise ValueError("Invalid private delivery")
        try:
            user = await self.bot.fetch_user(job["submitter"])
        except discord.NotFound:
            return "dm_failed"
        if user.id != job["submitter"] or getattr(user,"bot",False):
            raise ValueError("Invalid submitter")
        return await notify_denial(user,job["reason"],committed_state=job["state"])

    async def remove_denied_card(self, job):
        self._guard(job,"deny")
        if job.get("dm_state") not in ("sent","failed","unknown"):
            raise ValueError("Record private DM outcome before card removal")
        channel = await self._channel()
        try:
            message = await self._message(job,channel)
            await message.delete()
        except discord.NotFound as exc:
            # Unknown Message specifically: the exact bound card is gone.
            # Unknown Channel and other missing resources are not success.
            if exc.code != 10008:
                raise
        return True
