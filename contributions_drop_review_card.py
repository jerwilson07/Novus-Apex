"""Draft Discord review card adapter; no publisher, registration or CP awards.

The future publisher must send a card without controls, bind its exact
bot-owned message identity, and only then attach IntakeReviewView.
"""
import asyncio
import discord
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID,positive_int
from contributions_drop_intake_review import IntakeReview
from novus_roles import STAFF_IDS
from novus_brand_palette import CHAMPAGNE

def render_card(intake_id,evidence,*,reviewer_id=None,state=None):
    claim=evidence["claim"]
    state=state or evidence["state"]
    labels={"pending_attestation":"Pending staff verification",
            "ready_for_ledger":"Proof verified • CP pending",
            "proof_requested":"Additional proof requested","denied":"Denied"}
    if state not in labels:
        raise ValueError("Invalid intake state")
    e=discord.Embed(title="NOVUS | Drop Submission",description=f"**{discord.utils.escape_markdown(claim['item_name'])}**",
                    colour=discord.Colour(CHAMPAGNE))
    e.add_field(name="Source",value="Manual submission",inline=True)
    e.add_field(name="Party size",value=str(claim["party_size"]),inline=True)
    e.add_field(name="Novus participants",value="\n".join(f"<@{p['discord_id']}>" for p in claim["participants"]),inline=False)
    if claim["guest_count"]:
        e.add_field(name="Guests",value=str(claim["guest_count"]),inline=True)
    e.add_field(name="Status",value=labels[state],inline=False)
    footer=f"Submission #{intake_id} • Proof revision {evidence['revision']}"
    if reviewer_id is not None:
        e.add_field(name="Reviewed by",value=f"<@{reviewer_id}>",inline=False)
    e.set_footer(text=footer)
    return e

def card_identity(message):
    return (message.channel.id,message.id,message.author.id)

class ReasonModal(discord.ui.Modal):
    reason=discord.ui.TextInput(label="Reason",style=discord.TextStyle.paragraph,max_length=500)
    def __init__(self,parent,decision,message):
        super().__init__(title="Request Proof" if decision=="request_proof" else "Deny Submission",timeout=300)
        self.parent_view=parent
        self.decision=decision
        self.message=message
    async def on_submit(self,interaction):
        await self.parent_view.act(interaction,self.decision,self.message,str(self.reason.value))

class IntakeReviewView(discord.ui.View):
    """Persistent exact-message controls; recheck current staff role at each decision."""
    def __init__(self,review,intake_id,revision,*,bot_id,message_id):
        if not isinstance(review,IntakeReview) or not all(positive_int(x) for x in (intake_id,revision,bot_id,message_id)):
            raise ValueError("Durable review and exact card binding required")
        super().__init__(timeout=None)
        self.closed=False
        self.review=review
        self.intake_id=intake_id
        self.revision=revision
        self.binding=(DROPS_CHANNEL_ID,message_id,bot_id)
        for label,style,decision in (("Verify Proof",discord.ButtonStyle.success,"approve"),
                                    ("Deny",discord.ButtonStyle.danger,"deny"),
                                    ("Request Proof",discord.ButtonStyle.secondary,"request_proof")):
            button=discord.ui.Button(label=label,style=style,custom_id=f"novus:drop-review:{intake_id}:{revision}:{decision}")
            async def callback(interaction,decision=decision):
                if decision=="approve":
                    await self.act(interaction,decision,interaction.message)
                else:
                    if not self.matches(interaction,interaction.message):
                        await interaction.response.send_message("This review is not available here.",ephemeral=True)
                        return
                    # Cached roles gate modal display; authoritative role recheck
                    # occurs on submit and before any durable review decision.
                    if not ({r.id for r in getattr(interaction.user,"roles",())}&STAFF_IDS):
                        await interaction.response.send_message("Staff only.",ephemeral=True)
                        return
                    await interaction.response.send_modal(ReasonModal(self,decision,interaction.message))
            button.callback=callback
            self.add_item(button)

    def matches(self,interaction,message):
        return (interaction.guild_id==GUILD_ID and interaction.channel_id==DROPS_CHANNEL_ID
                and message is not None and card_identity(message)==self.binding
                and not self.closed and not self.is_finished())

    async def act(self,interaction,decision,message,reason=""):
        if not self.matches(interaction,message):
            await interaction.response.send_message("This review is not available here.",ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            member=await interaction.guild.fetch_member(interaction.user.id)
            if member.id!=interaction.user.id or not ({r.id for r in member.roles}&STAFF_IDS):
                raise PermissionError("Current staff membership required")
            result=await asyncio.to_thread(self.review.review,self.intake_id,
                actor_id=member.id,staff_ids={member.id},action_id=interaction.id,decision=decision,
                reason=reason,expected_revision=self.revision,bound_card=self.binding)
        except Exception:
            await interaction.followup.send("Review could not be recorded. Check authorization and current evidence.",ephemeral=True)
            return
        self.closed=True
        self.stop()
        try:
            evidence=await asyncio.to_thread(self.review.evidence_revision,self.intake_id)
            # A newer proof revision needs its own card; never render it onto an old one.
            if evidence["revision"]==self.revision and evidence["state"]==result["state"]:
                await message.edit(embed=render_card(self.intake_id,evidence,reviewer_id=member.id),
                                   view=None,allowed_mentions=discord.AllowedMentions.none())
            else:
                await message.edit(view=None)
        except Exception:
            await interaction.followup.send("Decision saved. Card refresh requires reconciliation.",ephemeral=True)
            return
        await interaction.followup.send("Proof verified; no CP awarded yet." if decision=="approve"
            else "Decision saved. Private notification queued.",ephemeral=True)

async def deliver_private_notifications(review,bot,*,limit=50,proof_loader=None):
    """Single-worker outbox delivery; never fall back to a public reason.

    A crash after Discord accepts a DM but before the status write can cause
    a retry. The future runtime must serialize workers and reconcile delivery.
    """
    rows=await asyncio.to_thread(review.pending_notifications,limit)
    for row in rows:
        try:
            user=await bot.fetch_user(row["owner_id"])
            label="Additional proof requested" if row["decision"]=="request_proof" else "Submission denied"
            options={"allowed_mentions":discord.AllowedMentions.none()}
            if row["decision"]=="request_proof" and proof_loader is not None:
                from contributions_drop_proof_upload import ProofUploadView
                options["view"]=ProofUploadView(review,row,proof_loader)
            await user.send(f"**NOVUS | {label}**\nSubmission #{row['intake_id']}\n\n{row['reason']}",**options)
        except (discord.Forbidden,discord.NotFound):
            await asyncio.to_thread(review.record_notification,row["action_id"],"unavailable")
        except Exception:
            continue
        else:
            await asyncio.to_thread(review.record_notification,row["action_id"],"sent")
