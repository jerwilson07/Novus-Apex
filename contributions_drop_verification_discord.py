"""Opt-in, guild-scoped /dropreview command for staff evidence inspection.

No automatic registration, approval, or scoring. Optional explicit public
publication requires the shared publisher and approved policy. All
receipt inspection, staff forms and results are ephemeral.
"""
import asyncio
import io
import logging
import time
from datetime import datetime

import discord
from discord import app_commands

from contributions_drop_intake import item_choices
from contributions_drop_verification import DropVerification, transport
from contributions_drop_publication import DropCardPublisher, drop_card_plan, cards
from contributions_policy import GUILD_ID, DROPS_CHANNEL_ID, positive_int, utc
from contributions_valuation import WikiPriceCache
from novus_roles import STAFF_IDS
from novus_brand_palette import CHAMPAGNE

log=logging.getLogger(__name__)
EXT={"image/png":"png","image/jpeg":"jpg","image/webp":"webp"}


def clean(value,limit=300):
    return discord.utils.escape_markdown(str(value)[:limit],as_needed=False)


def item_name(item_id):
    matches=[r.name for r in item_choices(str(item_id)) if r.item_id==item_id]
    return matches[0] if len(matches)==1 else "Uncatalogued item"


class DropAttestationModal(discord.ui.Modal):
    def __init__(self,service,actor_id,key,item_id):
        super().__init__(title=("Verify | "+item_name(item_id))[:45],timeout=300)
        self.service,self.actor_id,self.key,self.item_id=service,actor_id,key,item_id
        self.event=discord.ui.TextInput(max_length=120,placeholder="source:stable-event-id")
        self.date=discord.ui.TextInput(max_length=40,placeholder="2026-12-17T14:30:00Z")
        self.party=discord.ui.TextInput(max_length=1500,style=discord.TextStyle.paragraph,
            placeholder="Full RSNs, use guest: RSN for a confirmed guest")
        self.reference=discord.ui.TextInput(max_length=500,style=discord.TextStyle.paragraph,
            placeholder="Independent event record and verification context")
        self.confirmation=discord.ui.TextInput(max_length=8,placeholder="VERIFIED")
        self.add_item(discord.ui.Label(text="Canonical event ID",description="Use the same independently established ID for Dink and manual copies.",component=self.event))
        self.add_item(discord.ui.Label(text="Drop date and time",description="ISO timestamp with timezone or UTC Z.",component=self.date))
        self.add_item(discord.ui.Label(text="Verified full party",description="Include the recipient and every actual guest.",component=self.party))
        self.add_item(discord.ui.Label(text="Independent reference",description="Identify the actual event evidence, not a receipt, KC or claim hash.",component=self.reference))
        self.add_item(discord.ui.Label(text="Type VERIFIED to attest",description="You checked the encounter, claimed item, quantity, party, historical membership and event identity.",component=self.confirmation))

    async def on_submit(self,interaction):
        await self.service.submit(interaction,actor_id=self.actor_id,key=self.key,item_id=self.item_id,
            event=self.event.value,occurred=self.date.value,party=self.party.value,
            source_ref=self.reference.value,confirmed=self.confirmation.value=="VERIFIED")


class DropAttestationView(discord.ui.View):
    def __init__(self,service,actor_id,key,item_id):
        super().__init__(timeout=300)
        self.service,self.actor_id,self.key,self.item_id=service,actor_id,key,item_id

    @discord.ui.button(label="Verify drop",style=discord.ButtonStyle.secondary)
    async def verify(self,interaction,button):
        try:
            await self.service.staff(interaction,self.actor_id)
        except Exception:
            await interaction.response.send_message("Current staff authorization required.",ephemeral=True)
            return
        await interaction.response.send_modal(DropAttestationModal(
            self.service,self.actor_id,self.key,self.item_id))


class DropCardPreviewView(discord.ui.View):
    def __init__(self,service,actor_id,event_key):
        super().__init__(timeout=300)
        self.service,self.actor_id,self.event_key=service,actor_id,event_key

    @discord.ui.button(label="Preview drop card",style=discord.ButtonStyle.secondary)
    async def preview(self,interaction,button):
        await self.service.preview_card(interaction,self.actor_id,self.event_key)


class DropPublishView(discord.ui.View):
    def __init__(self,service,actor_id,event_key):
        super().__init__(timeout=300)
        self.service,self.actor_id,self.event_key=service,actor_id,event_key

    @discord.ui.button(label="Publish card",style=discord.ButtonStyle.primary)
    async def publish(self,interaction,button):
        await self.service.publish_card(interaction,self.actor_id,self.event_key,include_proof=False)

    @discord.ui.button(label="Publish with proof",style=discord.ButtonStyle.secondary)
    async def publish_proof(self,interaction,button):
        await self.service.publish_card(interaction,self.actor_id,self.event_key,include_proof=True)


class DropVerificationCommands:
    def __init__(self,verification,load_membership,price_cache,*,launch_at,staff_pilot_ids,clock=time.time,publisher=None):
        if (not isinstance(verification,DropVerification) or not callable(load_membership)
                or not isinstance(price_cache,WikiPriceCache)):
            raise TypeError("Trusted verification, membership and Wiki cache required")
        if (not isinstance(staff_pilot_ids,(tuple,list,set,frozenset))
                or not 1<=len(staff_pilot_ids)<=25 or any(not positive_int(v) for v in staff_pilot_ids)):
            raise ValueError("Explicit bounded staff pilot required")
        self.verification,self.load_membership,self.price_cache=verification,load_membership,price_cache
        self.launch_at=utc(launch_at)
        self.staff_pilot_ids=frozenset(staff_pilot_ids)
        self.clock=clock
        if publisher is not None and (not isinstance(publisher,DropCardPublisher)
                or publisher.verification is not verification):
            raise TypeError("Shared drop publication service required")
        self.publisher=publisher
        self.lock=asyncio.Lock()

    async def staff(self,interaction,actor_id=None):
        user=getattr(interaction,"user",None)
        did=getattr(user,"id",None)
        guild=getattr(interaction,"guild",None)
        if (getattr(interaction,"guild_id",None)!=GUILD_ID or getattr(guild,"id",None)!=GUILD_ID
                or did not in self.staff_pilot_ids or (actor_id is not None and did!=actor_id)
                or getattr(user,"bot",True)):
            raise PermissionError("Current Novus staff pilot required")
        current=await asyncio.wait_for(guild.fetch_member(did),timeout=10)
        if current.id!=did or current.bot or not any(r.id in STAFF_IDS for r in current.roles):
            raise PermissionError("Current Novus staff required")
        return current

    async def inspect(self,interaction,kind="manual",receipt="",item=0,after=""):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            staff=await self.staff(interaction)
            if receipt and after:
                raise ValueError("Use a receipt or page cursor")
            if not receipt:
                if item:
                    raise ValueError("Choose receipt before item")
                keys=await asyncio.to_thread(self.verification.page,kind,after=after,limit=10)
                await self.staff(interaction,staff.id)
                body="**Drop evidence receipts**\n"+"\n".join(f"`{k}`" for k in keys) if keys else "No retained receipts on this page."
                if len(keys)==10:
                    body+="\nNext page: `"+keys[-1]+"`"
                await interaction.followup.send(body,ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
                return
            detail,images=await asyncio.to_thread(self.verification.inspect,receipt)
            if transport(receipt)!=kind:
                raise ValueError("Incorrect receipt source")
            items=detail.items
            if item and item not in {i for i,_ in items}:
                raise ValueError("Item is not present in receipt")
            selected=item or (items[0][0] if len(items)==1 else 0)
            # A Dink receipt may contain many items; display a bounded summary.
            lines=[f"{clean(item_name(i),80)} × {q:,} (`{i}`)" for i,q in items[:12]]
            if len(items)>12:
                lines.append(f"{len(items)-12} more items; select exact item ID.")
            party=", ".join(detail.reported_party or ()) or "Not reported"
            embed=discord.Embed(title="Drop evidence",description=(
                f"**{clean(detail.rsn)}** · {clean(detail.source)}\n"
                f"Received <t:{detail.received_at}:f>\n"
                f"Receipt: `{detail.key}`\n\n"+"\n".join(lines)+
                f"\n\nReported party: {clean(party,800)}"
                +(f" ({detail.reported_team_size} reported)" if detail.reported_team_size else "")),
                colour=discord.Colour(CHAMPAGNE))
            state=None
            if selected:
                qty=next(q for i,q in items if i==selected)
                embed.add_field(name="Selected item",value=f"{clean(item_name(selected),80)} × {qty:,} (`{selected}`)",inline=False)
                state=await asyncio.to_thread(self.verification.item_state,receipt,selected)
                if state is not None:
                    embed.add_field(name="Review status",value=f"{state['state']} · <@{state['attestor_id']}>",inline=False)
            if not images or detail.invalid:
                embed.set_footer(text="Missing or inconsistent evidence. Verification is unavailable.")
            elif not selected:
                embed.set_footer(text="Select the observed item ID to verify one item.")
            else:
                embed.set_footer(text="Unverified receipt · independent staff attestation required")
            if selected and images and not detail.invalid:
                # Exact ID must occur and be in the current catalogue; do not
                # invite a staff attestation for an unknown item identity.
                can_verify=any(r.item_id==selected for r in item_choices(str(selected)))
            else:
                can_verify=False
            if state is not None:
                can_verify=can_verify and state["state"]=="prepared" and state["attestor_id"]==staff.id
                if state["state"]!="prepared":
                    embed.set_footer(text="Verification already recorded")
                else:
                    embed.set_footer(text="Prepared verification · original attestor may resume")
            files=[discord.File(io.BytesIO(x.data),filename=f"proof-{n+1}.{EXT[x.media_type]}")
                   for n,x in enumerate(images)]
            kwargs={"embed":embed,"files":files,"ephemeral":True,"allowed_mentions":discord.AllowedMentions.none()}
            if can_verify:
                kwargs["view"]=DropAttestationView(self,staff.id,receipt,selected)
            elif self.publisher is not None and state is not None and state["state"]=="pending":
                kwargs["view"]=DropCardPreviewView(self,staff.id,state["event_key"])
            await self.staff(interaction,staff.id)
            await interaction.followup.send(**kwargs)
        except Exception as exc:
            log.info("Drop private inspection withheld reason=%s",type(exc).__name__)
            await interaction.followup.send("Receipt unavailable or current staff authorization could not be confirmed.",ephemeral=True)

    async def preview_card(self,interaction,actor_id,event_key):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            await self.staff(interaction,actor_id)
            if self.publisher is None:
                raise ValueError("Publication not configured")
            plan,_=await asyncio.to_thread(drop_card_plan,self.verification,event_key,
                    bot_id=self.publisher.controller._bot_id(),include_proof=False)
            embed=cards(plan)
            await self.staff(interaction,actor_id)
            try:
                self.publisher._approved(plan)
            except ValueError:
                embed.set_footer(text="Draft preview · no CP awarded")
                await interaction.followup.send(embed=embed,ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
                return
            await interaction.followup.send(
                "Publish to #drops. Screenshots stay private unless you select Publish with proof.",
                embed=embed,view=DropPublishView(self,actor_id,event_key),ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none())
        except Exception as exc:
            log.info("Drop card preview withheld reason=%s",type(exc).__name__)
            await interaction.followup.send("Drop card preview unavailable.",ephemeral=True)

    async def publish_card(self,interaction,actor_id,event_key,*,include_proof):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            if self.publisher is None:
                raise ValueError("Publication not configured")
            async def authorize():
                await self.staff(interaction,actor_id)
            result=await self.publisher.publish(event_key,include_proof=include_proof,authorize=authorize)
        except Exception as exc:
            log.info("Drop card publication withheld reason=%s",type(exc).__name__)
            await interaction.followup.send("Publication not confirmed. Check #drops and retry the same option to reconcile the existing delivery. No new post is attempted after an ambiguous send.",ephemeral=True)
            return
        await interaction.followup.send(
            f"Drop card available: https://discord.com/channels/{GUILD_ID}/{DROPS_CHANNEL_ID}/{result['message_id']}",
            ephemeral=True,allowed_mentions=discord.AllowedMentions.none())

    async def submit(self,interaction,*,actor_id,key,item_id,event,occurred,party,source_ref,confirmed):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            await self.staff(interaction,actor_id)
            if confirmed is not True:
                raise ValueError("Explicit independent attestation required")
            occurred=utc(datetime.fromisoformat(occurred))
            async with self.lock:
                prices=await asyncio.wait_for(self.price_cache.latest(),timeout=15)
                snapshot=await asyncio.wait_for(self.load_membership(),timeout=12)
                actor=await self.staff(interaction,actor_id)
                pending=asyncio.create_task(asyncio.to_thread(self.verification.attest,key,item_id,
                    canonical_event=event,occurred_at=occurred,party=party,source_reference=source_ref,
                    confirmed=True,attestor_id=actor.id,staff_ids={actor.id},snapshot=snapshot,
                    latest_prices=prices,now=int(self.clock()),launch_at=self.launch_at))
                try:
                    result=await asyncio.shield(pending)
                except asyncio.CancelledError:
                    await asyncio.gather(pending,return_exceptions=True)
                    raise
        except Exception as exc:
            log.info("Drop staff verification withheld reason=%s",type(exc).__name__)
            await interaction.followup.send("Verification not confirmed. Check the canonical event, party, source record, prior attestation and staff authorization before retrying. No CP awarded.",ephemeral=True)
            return
        if result["status"] in ("pending","already_recorded"):
            message=f"Verification retained. Review: {result.get('state',result['status'])}.\n`{result['event_key']}`\nNo CP awarded by verification."
        else:
            message=f"Verification held: {clean(result.get('reason',result['status']),200)}. No CP awarded."
        kwargs={"ephemeral":True,"allowed_mentions":discord.AllowedMentions.none()}
        if self.publisher is not None and result.get("state",result["status"])=="pending":
            kwargs["view"]=DropCardPreviewView(self,actor_id,result["event_key"])
        await interaction.followup.send(message,**kwargs)


def install_drop_verification(tree,service):
    """Explicit opt-in command install; caller owns guild sync and lifecycle."""
    if not isinstance(service,DropVerificationCommands):
        raise TypeError("Explicit staff verification pilot required")

    @app_commands.command(name="dropreview",description="Privately inspect and verify retained drop evidence")
    @app_commands.choices(source=[app_commands.Choice(name="Manual",value="manual"),
                                  app_commands.Choice(name="Dink",value="dink")])
    @app_commands.describe(source="Receipt source",receipt="Exact receipt key",item="Exact item ID for multi-item receipts",
                           after="Page cursor")
    async def dropreview(interaction:discord.Interaction,source:str="manual",receipt:str="",item:int=0,after:str=""):
        await service.inspect(interaction,kind=source,receipt=receipt,item=item,after=after)

    tree.add_command(dropreview,guild=discord.Object(id=GUILD_ID),override=False)
    return dropreview
