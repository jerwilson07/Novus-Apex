"""Staged NP review UI. No registration, posting or awarding on import.

The runtime adapter must bind bot-owned messages to durable ledger records and
revalidate staff, evidence, membership, policy and revision at decision time.
"""
import discord
from urllib.parse import urlsplit
from contributions_policy import GUILD_ID, DROPS_CHANNEL_ID, ET, positive_int, utc
from contributions_review_ledger import allocation, text
from novus_brand_palette import BLUE
from novus_emojis import NOVUS_CHECK
from novus_roles import STAFF_IDS

POINTS_FIELD = "Novus Points"

def embed_signature(embed):
    # Discord may add proxy URLs, type or flags to returned embed objects.
    # We author no external media or URLs, and require exactly our visible content.
    return (embed.title,embed.description,embed.colour.value if embed.colour else None,
            embed.author.name,embed.footer.text,embed.timestamp,
            embed.url,embed.author.url,embed.author.icon_url,embed.footer.icon_url,
            tuple((f.name,f.value,f.inline) for f in embed.fields),
            embed.image.url,embed.thumbnail.url)



def review_card(original, awards, *, reviewer_name=None, reviewed_at=None,
                reviewer_avatar_url=None, drop_value_gp=None, fixed_reward=False):
    """Preserve drop evidence and use the shared cyan palette in both states."""
    if not isinstance(original, discord.Embed):
        raise TypeError("Original drop embed required")
    allocation(awards)
    card = original.copy()
    card.colour = discord.Colour(BLUE)
    for i in range(len(card.fields)-1, -1, -1):
        if card.fields[i].name in (POINTS_FIELD,"Clan Points"):
            card.remove_field(i)
    if type(fixed_reward) is not bool or (drop_value_gp is not None
            and (type(drop_value_gp) is not int or drop_value_gp < 0 or fixed_reward)):
        raise ValueError("Use either a verified GP value or a fixed reward")
    total = sum(awards.values())
    drop_value = "Fixed reward" if fixed_reward else (
        f"{drop_value_gp:,} gp" if drop_value_gp is not None else "Not provided")
    lines = [f"**Drop value:** {drop_value} ({total:,} NP)"]
    if len(set(awards.values())) == 1:
        points = next(iter(awards.values()))
        lines.append(f"**Split points:** {points:,} NP" + (" each" if len(awards) > 1 else ""))
        recipients = " ".join(f"<@{did}>" for did in sorted(awards))
    else:
        lines.append("**Split points:** " + " / ".join(f"{p:,}" for p in sorted(set(awards.values()), reverse=True)) + " NP")
        recipients = "\n".join(f"<@{did}> · {points:,} NP" for did, points in sorted(awards.items()))
    # Start from the stored original drop embed on every render, not an
    # already-decorated review card. Keep the original author, thumbnail,
    # evidence image and body; no redundant Novus Points field or heading.
    summary = "\n".join(lines) + "\n\n" + recipients
    card.description = (card.description + "\n\n" if card.description else "") + summary
    if len(card.description) > 4096:
        raise ValueError("Allocation requires a separate review layout")
    if reviewer_name is None:
        card.set_footer(text="Pending Review")
    else:
        name = text(reviewer_name, 100, "reviewer display name").lstrip("@")
        if not name or reviewed_at is None:
            raise ValueError("Verified reviewer and timestamp required")
        stamp = utc(reviewed_at).astimezone(ET)
        footer = f"Approved by @{name} | {stamp:%b %d, %Y at %I:%M %p} ET"
        if reviewer_avatar_url is not None:
            if not isinstance(reviewer_avatar_url, str):
                raise ValueError("Invalid reviewer avatar URL")
            parts = urlsplit(reviewer_avatar_url)
            if (parts.scheme != "https" or parts.hostname not in
                    {"cdn.discordapp.com", "media.discordapp.net"}
                    or parts.username or parts.password or parts.port not in (None, 443)):
                raise ValueError("Expected a Discord avatar URL")
            card.set_footer(text=footer, icon_url=reviewer_avatar_url)
        else:
            card.set_footer(text=footer)
        title = card.title or "Drop"
        if not title.startswith(NOVUS_CHECK):
            card.title = f"{NOVUS_CHECK} {title}"
    if len(card) > 6000 or len(card.title or "") > 256:
        raise ValueError("Review embed exceeds Discord limits")
    return card

def staff_interaction(interaction, *, message_id, bot_id):
    """Only existing Novus staff, on the exact bot-owned drop message."""
    guild = interaction.guild
    message = interaction.message
    user = interaction.user
    return (guild is not None and guild.id == GUILD_ID
            and interaction.channel_id == DROPS_CHANNEL_ID
            and message is not None and message.id == message_id
            and message.author.id == bot_id
            and not getattr(user, "bot", False)
            and any(role.id in STAFF_IDS for role in getattr(user, "roles", ())))

class DenialModal(discord.ui.Modal, title="Deny drop submission"):
    reason = discord.ui.TextInput(label="Reason", style=discord.TextStyle.paragraph,
                                  required=True, min_length=1, max_length=500)
    def __init__(self, view, actor_id):
        super().__init__(timeout=300)
        self.review_view = view
        self.actor_id = actor_id

    async def on_submit(self, interaction):
        if (interaction.user.id != self.actor_id
                or not self.review_view.authorized(interaction)):
            await interaction.response.send_message("You cannot review this submission.", ephemeral=True)
            return
        reason = str(self.reason.value).strip()
        if not reason:
            await interaction.response.send_message("A denial reason is required.", ephemeral=True)
            return
        await self.review_view.dispatch(interaction, "deny", reason)

class DropReviewView(discord.ui.View):
    """Persistent staff controls; injected handler is responsible for durable review."""
    def __init__(self, *, message_id, bot_id, handler):
        if not positive_int(message_id) or not positive_int(bot_id) or not callable(handler):
            raise ValueError("Bound message and review handler required")
        super().__init__(timeout=None)
        self.message_id, self.bot_id, self.handler = message_id, bot_id, handler

    def authorized(self, interaction):
        return staff_interaction(interaction, message_id=self.message_id, bot_id=self.bot_id)

    async def interaction_check(self, interaction):
        if self.authorized(interaction):
            return True
        await interaction.response.send_message("Only authorized Novus staff may review this drop.", ephemeral=True)
        return False

    async def dispatch(self, interaction, decision, reason=""):
        if not self.authorized(interaction):
            await interaction.response.send_message("You cannot review this submission.", ephemeral=True)
            return
        # Never trust a button state as proof of pending review. Handler must use
        # the bound ledger record and revision; no public interaction responses.
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.handler(interaction, decision, reason)

    @discord.ui.button(label="Approve", style=discord.ButtonStyle.success, custom_id="novus:cp:approve")
    async def approve(self, interaction, button):
        await self.dispatch(interaction, "approve")

    @discord.ui.button(label="Deny", style=discord.ButtonStyle.danger, custom_id="novus:cp:deny")
    async def deny(self, interaction, button):
        if not self.authorized(interaction):
            await interaction.response.send_message("You cannot review this submission.", ephemeral=True)
            return
        await interaction.response.send_modal(DenialModal(self, interaction.user.id))

def denial_dm(reason):
    reason = text(reason, 500, "denial reason")
    return "Your Novus drop submission was denied. No Novus Points were awarded.\n\nReason: " + reason

async def render_approved(message, original, awards, *, reviewer_name, reviewed_at, committed_state,
                          reviewer_avatar_url=None, drop_value_gp=None, fixed_reward=False):
    """Use only after a committed approval; remove both buttons in the same edit."""
    if committed_state != "approved":
        raise ValueError("Committed approval required")
    card = review_card(original, awards, reviewer_name=reviewer_name, reviewed_at=reviewed_at,
                       reviewer_avatar_url=reviewer_avatar_url, drop_value_gp=drop_value_gp,
                       fixed_reward=fixed_reward)
    await message.edit(embed=card, view=None, allowed_mentions=discord.AllowedMentions.none())

async def notify_denial(submitter, reason, *, committed_state):
    """Private delivery only. No channel fallback, even if DMs are disabled.

    Caller persists delivery status and retries as needed. The public card must
    only be removed after its denial/evidence is durably recorded.
    """
    if committed_state != "denied":
        raise ValueError("Committed denial required")
    try:
        await submitter.send(denial_dm(reason), allowed_mentions=discord.AllowedMentions.none())
    except (discord.Forbidden, discord.NotFound):
        return "dm_failed"
    except discord.HTTPException:
        # A transport/server failure may occur after Discord accepted the DM.
        # Preserve uncertainty instead of treating it as safe to resend.
        return "dm_unknown"
    return "dm_sent"

