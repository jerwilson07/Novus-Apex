"""Draft-only final review interface using the existing durable review ledger."""
import asyncio
from datetime import datetime
import discord
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID,positive_int
from contributions_review_ledger import ReviewLedger
from contributions_membership import MembershipSnapshot,MAX_AGE_SECONDS
import time
from contributions_public_card import pending_card
from novus_emojis import emoji_parts
from novus_roles import STAFF_IDS

def render_pending(item_name,card,**appearance):
    return pending_card(item_name,card,**appearance)

def render_approved(delivery):
    if delivery["kind"]!="approve" or delivery["state"]!="approved":
        raise ValueError("Committed approval required")
    embed=discord.Embed.from_dict(delivery["original_embed"])
    for index in reversed(range(len(embed.fields))):
        if embed.fields[index].name=="Status":
            embed.remove_field(index)
    # Discord embed footers do not render clickable mentions. Use the actual
    # recorded username with an @ prefix and native localized timestamp.
    username=delivery["reviewer_name"].lstrip("@")
    embed.set_footer(text=f"Approved by @{username}",
                     icon_url=f"https://cdn.discordapp.com/emojis/{emoji_parts('neoncheck')[1]}.gif")
    embed.timestamp=datetime.fromisoformat(delivery["occurred_at"])
    return embed

def identity(message):
    if getattr(message,"webhook_id",None) is not None:
        raise ValueError("Webhook messages are not bot-owned review cards")
    return (message.channel.id,message.id,message.author.id)

def missing_message(exc):
    """Only Discord Unknown Message confirms a deleted review card."""
    return isinstance(exc,discord.NotFound) and exc.code==10008

class DenyModal(discord.ui.Modal,title="Deny Submission"):
    reason=discord.ui.TextInput(label="Reason",style=discord.TextStyle.paragraph,max_length=500)
    def __init__(self,parent,message):
        super().__init__(timeout=300)
        self.parent_view=parent
        self.message=message
    async def on_submit(self,interaction):
        await self.parent_view.act(interaction,"deny",self.message,str(self.reason.value))

class FinalReviewView(discord.ui.View):
    def __init__(self,ledger,card,snapshot_provider,policy_provider):
        if not isinstance(ledger,ReviewLedger) or card["channel_id"]!=DROPS_CHANNEL_ID:
            raise ValueError("Bound review required")
        super().__init__(timeout=None)
        self.ledger=ledger
        self.event_key=card["event_key"]
        self.revision=card["revision"]
        self.binding=(card["channel_id"],card["message_id"],card["bot_id"])
        self.snapshot_provider=snapshot_provider
        self.policy_provider=policy_provider
        self.closed=False
        self.lock=asyncio.Lock()
        for label,style,decision in (("Approve",discord.ButtonStyle.success,"approve"),("Deny",discord.ButtonStyle.danger,"deny")):
            button=discord.ui.Button(label=label,style=style,custom_id=f"novus:cp-final:{card['message_id']}:{self.revision}:{decision}")
            async def callback(interaction,decision=decision):
                if decision=="approve":
                    await self.act(interaction,decision,interaction.message)
                elif self.matches(interaction,interaction.message) and {r.id for r in getattr(interaction.user,"roles",())}&STAFF_IDS:
                    await interaction.response.send_modal(DenyModal(self,interaction.message))
                else:
                    await interaction.response.send_message("Staff review unavailable.",ephemeral=True)
            button.callback=callback
            self.add_item(button)

    def matches(self,interaction,message):
        return (not self.closed and not self.is_finished() and message is not None
                and interaction.guild_id==GUILD_ID and interaction.channel_id==DROPS_CHANNEL_ID
                and getattr(message,"webhook_id",None) is None
                and identity(message)==self.binding)

    async def act(self,interaction,decision,message,reason=""):
        if not self.matches(interaction,message):
            await interaction.response.send_message("This review is no longer available.",ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True,thinking=True)
        async with self.lock:
            try:
                if not self.matches(interaction,message):
                    raise ValueError("Review closed")
                member=await interaction.guild.fetch_member(interaction.user.id)
                if member.id!=interaction.user.id or getattr(member,"bot",False) or not ({r.id for r in member.roles}&STAFF_IDS):
                    raise PermissionError("Current staff membership required")
                card=await asyncio.to_thread(self.ledger.pending_card,self.binding[1])
                if not card or card["event_key"]!=self.event_key or card["revision"]!=self.revision:
                    raise ValueError("Stale review")
                recipients=set()
                policies=()
                if decision=="approve":
                    snapshot=await asyncio.wait_for(self.snapshot_provider(),timeout=10)
                    if not isinstance(snapshot,MembershipSnapshot):
                        raise ValueError("Current membership required")
                    for did in card["allocation"]:
                        wid=snapshot.primary_wom_ids.get(did)
                        if wid is not None:
                            member_identity=snapshot.identity(wid)
                            if member_identity and member_identity.discord_id==did and member_identity.eligible_for_cp():
                                recipients.add(did)
                    policies=await asyncio.wait_for(self.policy_provider(),timeout=10)
                    # A slow policy lookup must not turn expired eligibility into approval.
                    if not 0<=int(time.time())-snapshot.generated_at<=MAX_AGE_SECONDS:
                        raise ValueError("Membership expired during review")
                    member=await interaction.guild.fetch_member(interaction.user.id)
                    if (member.id!=interaction.user.id or getattr(member,"bot",False)
                            or not ({r.id for r in member.roles}&STAFF_IDS)
                            or not 0<=int(time.time())-snapshot.generated_at<=MAX_AGE_SECONDS):
                        raise PermissionError("Fresh staff and recipient eligibility required")
                action_id=f"discord:{interaction.id}"
                state=await asyncio.to_thread(self.ledger.decide,self.event_key,action_id,member.id,decision,
                    self.revision,staff_ids={member.id},active_recipient_ids=recipients,reason=reason,
                    approved_policy_versions=policies,bound_message=self.binding,reviewer_name=member.name)
            except Exception:
                await interaction.followup.send("Review not recorded. Check staff authorization, eligibility and approved policy.",ephemeral=True)
                return
            self.closed=True
            self.stop()
            try:
                done=await deliver_decision(self.ledger,interaction.client,action_id,message=message)
            except Exception:
                done=False
            await interaction.followup.send(("CP approval recorded." if decision=="approve" else "Denial recorded.")+
                ("" if done else " Card or private delivery requires reconciliation."),ephemeral=True)

async def deliver_decision(ledger,bot,action_id,*,message=None):
    """Retry idempotent card edits; never blindly retry a possibly accepted DM."""
    row=await asyncio.to_thread(ledger.delivery,action_id)
    if not row or row["state"]!=("approved" if row["kind"]=="approve" else "denied"):
        return False
    if row["kind"]=="deny" and row["dm_state"]=="pending":
        if await asyncio.to_thread(ledger.record_delivery,action_id,"dm_state","pending","sending"):
            try:
                user=await bot.fetch_user(row["submitter"])
                await user.send(f"**NOVUS | Submission Denied**\n\n{row['reason']}",allowed_mentions=discord.AllowedMentions.none())
                status="sent"
            except (discord.Forbidden,discord.NotFound):
                status="failed"
            except Exception:
                status="unknown"
            await asyncio.to_thread(ledger.record_delivery,action_id,"dm_state","sending",status)
        row=await asyncio.to_thread(ledger.delivery,action_id)
    if row["kind"]=="deny" and row["dm_state"] not in ("sent","failed","unknown"):
        return False
    if row["card_state"]=="done":
        return row["dm_state"] in ("not_required","sent")
    expected=(row["channel_id"],row["message_id"],row["bot_id"])
    if bot.user is None or bot.user.id!=row["bot_id"]:
        return False
    try:
        if message is None:
            channel=await bot.fetch_channel(row["channel_id"])
            message=await channel.fetch_message(row["message_id"])
        if identity(message)!=expected:
            raise ValueError("Unexpected card")
        if row["kind"]=="approve":
            await message.edit(embed=render_approved(row),view=None,allowed_mentions=discord.AllowedMentions.none())
        else:
            await message.delete()
    except discord.NotFound as exc:
        if row["kind"]!="deny" or not missing_message(exc):
            if row["card_state"]=="pending":
                await asyncio.to_thread(ledger.record_delivery,action_id,"card_state","pending","failed")
            return False
    except Exception:
        if row["card_state"]=="pending":
            await asyncio.to_thread(ledger.record_delivery,action_id,"card_state","pending","failed")
        return False
    await asyncio.to_thread(ledger.record_delivery,action_id,"card_state",row["card_state"],"done")
    return row["dm_state"] in ("not_required","sent")
