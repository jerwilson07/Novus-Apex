"""Explicit opt-in Discord /drop pilot adapter.

Installing this command is deliberately separate from bot startup and guild
sync. It accepts only explicitly allowlisted verified members/trials in #drops.
It retains private claims; it cannot publish or approve CP review cards.
"""
import asyncio
import logging
import re
import time
from urllib.parse import urlsplit

import discord
from discord import app_commands

from contributions_drop_intake import ItemChoice, item_choices, manual_claim
from contributions_evidence_archive import Screenshot, MAX_IMAGE_BYTES, MAX_IMAGES
from contributions_manual_drop import ManualDropArchive, parse_party
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID, DROPS_CHANNEL_ID, positive_int
from novus_roles import MEMBER_ROLE_ID, TRIAL_MEMBER_ROLE_ID, VERIFIED_ROLE_ID, CLAN_FRIEND_ROLE_ID

log=logging.getLogger(__name__)


def eligible_roles(member):
    roles={r.id for r in getattr(member,"roles",())}
    full=MEMBER_ROLE_ID in roles
    trial=TRIAL_MEMBER_ROLE_ID in roles
    if getattr(member,"bot",False) or VERIFIED_ROLE_ID not in roles or CLAN_FRIEND_ROLE_ID in roles or full==trial:
        return None
    return "member" if full else "trial"


def selected_item(value):
    # Discord autocomplete allows arbitrary typed text: an actual documented
    # ID must be selected or the command must not open a modal.
    if not isinstance(value,str) or not re.fullmatch(r"[1-9][0-9]{0,9}",value):
        raise ValueError("Select an item from autocomplete")
    rows=item_choices(value)
    exact=[row for row in rows if str(row.item_id)==value]
    if len(exact)!=1:
        raise ValueError("Select an item from autocomplete")
    return exact[0]


async def read_screenshots(attachments):
    if not isinstance(attachments,(list,tuple)) or not 1<=len(attachments)<=MAX_IMAGES:
        raise ValueError("Upload one to four screenshots")
    images=[]
    seen=set()
    for attachment in attachments:
        if (not isinstance(attachment,discord.Attachment) or not positive_int(attachment.id)
                or attachment.id in seen or not positive_int(attachment.size)
                or attachment.size>MAX_IMAGE_BYTES
                or attachment.content_type not in ("image/png","image/jpeg","image/webp")):
            raise ValueError("Upload PNG, JPEG or WebP screenshots up to 8 MB each")
        url=urlsplit(attachment.url)
        if (url.scheme!="https" or url.hostname not in ("cdn.discordapp.com","media.discordapp.net")
                or url.username or url.password or url.port not in (None,443)):
            raise ValueError("Invalid Discord screenshot origin")
        seen.add(attachment.id)
    for attachment in attachments:
        data=await asyncio.wait_for(attachment.read(),timeout=15)
        if type(data) is not bytes or len(data)!=attachment.size:
            raise ValueError("Incomplete screenshot download")
        images.append(Screenshot(attachment.content_type,data))
    return tuple(images)


class ManualDropModal(discord.ui.Modal):
    def __init__(self,service,actor_id,item):
        super().__init__(title=("Drop | "+item.name)[:45],timeout=300)
        self.service=service
        self.actor_id=actor_id
        self.item=item
        self.source=discord.ui.TextInput(placeholder="Boss or raid name",max_length=120)
        self.quantity=discord.ui.TextInput(default="1",max_length=10)
        self.party=discord.ui.TextInput(style=discord.TextStyle.paragraph,max_length=1500,
                                      placeholder="Your RSN (solo), or all party members")
        self.proof=discord.ui.FileUpload(required=True,min_values=1,max_values=MAX_IMAGES)
        self.add_item(discord.ui.Label(text="Encounter",component=self.source))
        self.add_item(discord.ui.Label(text="Quantity",component=self.quantity))
        self.add_item(discord.ui.Label(text="Full party",description="Include yourself and any guests. Separate RSNs with commas or new lines.",
                                       component=self.party))
        self.add_item(discord.ui.Label(text="Screenshot proof",description="Up to 4 images showing the drop and party.",
                                       component=self.proof))

    async def on_submit(self,interaction):
        await self.service.submit(interaction,actor_id=self.actor_id,item=self.item,
            source=self.source.value,quantity=self.quantity.value,party=self.party.value,
            attachments=self.proof.values)


class ManualDropPilot:
    def __init__(self,archive,load_membership,*,pilot_user_ids,clock=time.time,mirror_receipt=None):
        if not isinstance(archive,ManualDropArchive) or not callable(load_membership):
            raise TypeError("Durable proof archive and trusted membership loader required")
        if (not isinstance(pilot_user_ids,(set,frozenset,tuple,list))
                or not 1<=len(pilot_user_ids)<=10
                or any(not positive_int(did) for did in pilot_user_ids)):
            raise ValueError("Explicit bounded pilot user scope required")
        self.archive=archive
        self.load_membership=load_membership
        self.pilot_user_ids=frozenset(pilot_user_ids)
        self.clock=clock
        if mirror_receipt is not None and not callable(mirror_receipt):
            raise TypeError("Optional explicit private archive mirror required")
        self.mirror_receipt=mirror_receipt

    def in_scope(self,interaction,actor_id=None):
        user=getattr(interaction,"user",None)
        did=getattr(user,"id",None)
        return (getattr(interaction,"guild_id",None)==GUILD_ID
                and getattr(getattr(interaction,"guild",None),"id",None)==GUILD_ID
                and getattr(interaction,"channel_id",None)==DROPS_CHANNEL_ID
                and did in self.pilot_user_ids and (actor_id is None or did==actor_id)
                and eligible_roles(user) is not None)

    async def open(self,interaction,item):
        if not self.in_scope(interaction):
            await interaction.response.send_message("Drop submissions are not available to you here.",ephemeral=True)
            return
        try:
            choice=selected_item(item)
        except ValueError:
            await interaction.response.send_message("Select an item from the autocomplete list.",ephemeral=True)
            return
        await interaction.response.send_modal(ManualDropModal(self,interaction.user.id,choice))

    async def autocomplete(self,interaction,current):
        if not self.in_scope(interaction):
            return []
        try:
            rows=item_choices(current)
        except ValueError:
            return []
        return [app_commands.Choice(name=row.name[:100],value=str(row.item_id)) for row in rows]

    async def submit(self,interaction,*,actor_id,item,source,quantity,party,attachments):
        if not self.in_scope(interaction,actor_id):
            await interaction.response.send_message("This drop form is not available to you.",ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True,thinking=True)
        async def reply(message):
            await interaction.followup.send(message,ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
        try:
            if not isinstance(item,ItemChoice) or selected_item(str(item.item_id))!=item:
                raise ValueError("Item selection changed")
            if not isinstance(quantity,str) or not re.fullmatch(r"[1-9][0-9]{0,9}",quantity) or int(quantity)>2**31-1:
                raise ValueError("Invalid quantity")
            names=parse_party(party)
            images=await read_screenshots(attachments)
        except (ValueError,TypeError,discord.HTTPException,asyncio.TimeoutError):
            await reply("Check the item, quantity, full party and screenshot files, then try again.")
            return
        try:
            # Fetch fresh authoritative membership after attachment downloads.
            snapshot=await asyncio.wait_for(self.load_membership(),timeout=12)
            member=await asyncio.wait_for(interaction.guild.fetch_member(actor_id),timeout=10)
            now=int(self.clock())
            if (not isinstance(snapshot,MembershipSnapshot) or member.id!=actor_id
                    or not self.in_scope(interaction,actor_id)):
                raise ValueError("Membership unavailable")
            state=eligible_roles(member)
            if (state is None or (state=="member" and actor_id not in snapshot.active_members)
                    or (state=="trial" and actor_id not in snapshot.active_trials)):
                raise ValueError("Current Discord and Sync membership disagree")
            claim=manual_claim(snapshot,authenticated_discord_id=actor_id,item_id=item.item_id,
                               quantity=int(quantity),source=source,party=names,now=now)
        except Exception as exc:
            log.info("Manual drop membership/claim withheld reason=%s",type(exc).__name__)
            await reply("Could not verify your membership or full party. Check your linked RSN and try again.")
            return
        try:
            pending=asyncio.create_task(asyncio.to_thread(self.archive.retain,interaction.id,claim,images,
                                            received_at=int(interaction.created_at.timestamp())))
            try:
                receipt=await asyncio.shield(pending)
            except asyncio.CancelledError:
                # A canceled Discord callback must not detach its durable write.
                await asyncio.gather(pending,return_exceptions=True)
                raise
        except Exception as exc:
            log.warning("Manual drop receipt withheld reason=%s",type(exc).__name__)
            await reply("Proof could not be saved. No submission was confirmed. Please try again or contact staff.")
            return
        mirror_pending=False
        if self.mirror_receipt is not None:
            try:
                result=await self.mirror_receipt(receipt.receipt_key)
                mirror_pending=not isinstance(result,dict) or result.get("status")!="verified"
            except Exception as exc:
                log.warning("Manual drop private mirror deferred reason=%s",type(exc).__name__)
                mirror_pending=True
        await reply(f"**{receipt.claim.item.name}** proof saved. Awaiting staff verification.\n"
                    f"Receipt: `{receipt.receipt_key}`"
                    + ("\nPrivate thread copy pending; your original proof is retained." if mirror_pending else ""))


def install_manual_drop(tree,pilot):
    """Explicitly install the guild-scoped command; do not sync or start it."""
    if not isinstance(pilot,ManualDropPilot):
        raise TypeError("Explicit scoped pilot required")

    @app_commands.command(name="drop",description="Submit screenshot proof for a clan drop")
    @app_commands.describe(item="Choose the exact drop item")
    async def drop(interaction:discord.Interaction,item:str):
        await pilot.open(interaction,item)

    @drop.autocomplete("item")
    async def item_autocomplete(interaction:discord.Interaction,current:str):
        return await pilot.autocomplete(interaction,current)

    tree.add_command(drop,guild=discord.Object(id=GUILD_ID),override=False)
    return drop
