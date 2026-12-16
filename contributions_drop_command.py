"""Explicit opt-in command factory; nothing is registered on import.

Providers must be authenticated, trusted adapters. This is a private draft
only: no submission, durable evidence claim or CP award is made.
"""
import asyncio
from pathlib import PurePosixPath
import discord
from discord import app_commands
from contributions_policy import GUILD_ID, positive_int
from contributions_drop_catalogue import ItemCatalogue
from contributions_drop_roster import RosterSelection, InteractiveRosterView, estimate_selection
from contributions_manual_drop import DropDraft, ManualDraftView, preview_embed
from proof_archive import discord_attachment_key, MAX_PROOF_BYTES
from contributions_drop_intake import DuplicateProof

IMAGE_TYPES={".png":"image/png",".jpg":"image/jpeg",".jpeg":"image/jpeg",".webp":"image/webp"}

def valid_attachment(attachment):
    """Validate metadata at entry. Actual bytes must be archived/validated later."""
    key=discord_attachment_key(attachment.url)
    suffix=PurePosixPath(attachment.filename).suffix.lower()
    return bool(key and positive_int(attachment.id) and str(attachment.id)==key[2]
                and key[-1]==attachment.filename and suffix in IMAGE_TYPES
                and attachment.content_type==IMAGE_TYPES[suffix]
                and positive_int(attachment.size) and attachment.size<=MAX_PROOF_BYTES)

class ConfirmButton(discord.ui.Button):
    """Only attached when a trusted durable intake adapter is supplied."""
    def __init__(self,draft,snapshot_provider,intake_handler,proof_url):
        super().__init__(label="Submit for Review",style=discord.ButtonStyle.success,custom_id="novus:drop:confirm",row=2)
        self.draft=draft
        self.snapshot_provider=snapshot_provider
        self.intake_handler=intake_handler
        self.proof_url=proof_url
        self.lock=asyncio.Lock()

    async def callback(self,interaction):
        view=self.view
        if interaction.guild_id!=GUILD_ID or interaction.user.id!=self.draft.owner_id or view is None or view.is_finished():
            await interaction.response.send_message("This submission is not available to you.",ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        async with getattr(view,"lock",self.lock):
            if view.is_finished():
                await interaction.followup.send("This submission is no longer active.",ephemeral=True)
                return
            selection=getattr(view,"selection",RosterSelection(self.draft.owner_id))
            if not selection.eligible_size:
                await interaction.followup.send("Team drops require at least two verified Novus members.",ephemeral=True)
                return
            try:
                snapshot=await asyncio.wait_for(self.snapshot_provider(),timeout=10)
                selection.resolve(snapshot)
                result=await self.intake_handler(self.draft,selection,snapshot,self.proof_url)
                if result.get("status") not in ("pending_attestation","already_received") or not positive_int(result.get("id")):
                    raise ValueError("Durable intake not confirmed")
            except DuplicateProof:
                await interaction.followup.send("This evidence or reward has already been submitted.",ephemeral=True)
                return
            except Exception:
                await interaction.followup.send("Unable to confirm receipt. You can retry safely.",ephemeral=True)
                return
            view.stop()
            await interaction.edit_original_response(content=f"Submission #{result['id']} received. Pending staff verification.",embed=None,view=None)

class DropSubmissionModal(discord.ui.Modal):
    """Choose an item via autocomplete, then enter proof and party in one form."""
    def __init__(self,owner_id,selected,*,snapshot_provider,pinned_message_id=None,
                 valuation_provider=None,intake_handler=None):
        super().__init__(title="NOVUS | Drop Submission",timeout=300)
        self.owner_id=owner_id
        self.selected=selected
        self.snapshot_provider=snapshot_provider
        self.pinned_message_id=pinned_message_id
        self.valuation_provider=valuation_provider
        self.intake_handler=intake_handler
        self.closed=False
        self.lock=asyncio.Lock()
        self.add_item(discord.ui.TextDisplay("**"+discord.utils.escape_markdown(selected.name)+"**"))
        self.upload=discord.ui.FileUpload(required=True,min_values=1,max_values=1)
        self.add_item(discord.ui.Label(text="Screenshot",description="Full client, drop in chat, RSN and date",component=self.upload))
        self.members=None
        self.guests=None
        if selected.reward is None:
            self.members=discord.ui.UserSelect(placeholder="Select other Novus participants",min_values=0,max_values=24,required=False)
            self.add_item(discord.ui.Label(text="Other Novus participants",description="Leave empty for a solo drop.",component=self.members))
            self.guests=discord.ui.TextInput(placeholder="0",default="0",required=False,max_length=2)
            self.add_item(discord.ui.Label(text="Number of guests",description="Included in the CP calculation only.",component=self.guests))

    async def on_submit(self,interaction):
        await self.submit(interaction,list(self.upload.values),
                          tuple(u.id for u in self.members.values) if self.members is not None else (),
                          str(self.guests.value or "0") if self.guests is not None else "0")

    async def submit(self,interaction,attachments,member_ids=(),guest_text="0"):
        if interaction.guild_id!=GUILD_ID or interaction.user.id!=self.owner_id or self.closed:
            await interaction.response.send_message("This submission is not available to you.",ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True,thinking=True)
        async with self.lock:
            if self.closed:
                await interaction.followup.send("This draft has already been opened.",ephemeral=True)
                return
            try:
                if len(attachments)!=1 or not valid_attachment(attachments[0]):
                    await interaction.followup.send("Attach one PNG, JPEG or WebP screenshot (up to 20 MiB).",ephemeral=True)
                    return
                proof=attachments[0]
                if not isinstance(guest_text,str) or not guest_text.isascii() or not guest_text.isdecimal():
                    raise ValueError("Invalid guest count")
                if self.selected.reward is not None and (member_ids or int(guest_text)):
                    raise ValueError("Personal rewards require solo submission")
                selection=RosterSelection(self.owner_id,tuple(did for did in member_ids if did!=self.owner_id),int(guest_text))
                if not selection.eligible_size:
                    await interaction.followup.send("Team drops require at least two verified Novus members.",ephemeral=True)
                    return
                snapshot=await asyncio.wait_for(self.snapshot_provider(),timeout=10)
                people=selection.resolve(snapshot)
                draft=DropDraft(self.owner_id,self.selected,proof.id)
                allocation=None if self.selected.reward is not None else await estimate_selection(draft,selection,people,self.valuation_provider)
                embed=preview_embed(draft,team_size=selection.size,member_count=len(people),allocation=allocation)
                embed.add_field(name="Verified RSN",value=people[0].rsn,inline=False)
                if self.selected.reward is None:
                    embed.add_field(name="Selected Novus participants",value=", ".join(p.rsn for p in people),inline=False)
                    embed.add_field(name="Additional guests",value=str(selection.guest_count),inline=False)
                embed.add_field(name="Proof",value="Screenshot attached; staff verification pending.",inline=False)
                if self.selected.reward is not None:
                    view=ManualDraftView(draft,pinned_message_id=self.pinned_message_id)
                else:
                    view=InteractiveRosterView(draft,self.snapshot_provider,pinned_message_id=self.pinned_message_id,valuation_provider=self.valuation_provider)
                    view.selection=selection
                if self.intake_handler is not None:
                    view.add_item(ConfirmButton(draft,self.snapshot_provider,self.intake_handler,proof.url))
                await interaction.followup.send(embed=embed,view=view,ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
                self.closed=True
            except Exception:
                await interaction.followup.send("Unable to verify your item, party, proof or membership. No submission was created.",ephemeral=True)

def build_command(*,catalogue_provider,snapshot_provider,pinned_message_id=None,valuation_provider=None,intake_handler=None):
    """Construct an unregistered guild-scoped command with a private modal."""
    @app_commands.checks.cooldown(2,30.0,key=lambda i:i.user.id)
    async def drop(interaction:discord.Interaction,item:str):
        if interaction.guild_id!=GUILD_ID:
            await interaction.response.send_message("This command is only available in Novus.",ephemeral=True)
            return
        try:
            catalogue=catalogue_provider()
            selected=catalogue.resolve(item) if isinstance(catalogue,ItemCatalogue) else None
            if selected is None:
                await interaction.response.send_message("Select an item from autocomplete.",ephemeral=True)
                return
            await interaction.response.send_modal(DropSubmissionModal(interaction.user.id,selected,
                snapshot_provider=snapshot_provider,pinned_message_id=pinned_message_id,
                valuation_provider=valuation_provider,intake_handler=intake_handler))
        except Exception:
            if not interaction.response.is_done():
                await interaction.response.send_message("Unable to open the drop form.",ephemeral=True)

    command=app_commands.Command(name="drop",description="Create a private manual drop submission draft",callback=drop)
    @command.autocomplete("item")
    async def autocomplete(interaction,current):
        if interaction.guild_id!=GUILD_ID:
            return []
        try:
            catalogue=catalogue_provider()
            return catalogue.choices(current) if isinstance(catalogue,ItemCatalogue) else []
        except Exception:
            return []
    @command.error
    async def on_error(interaction,error):
        if isinstance(error,app_commands.CommandOnCooldown):
            await interaction.response.send_message("Please wait before opening another drop draft.",ephemeral=True)
        elif not interaction.response.is_done():
            await interaction.response.send_message("Unable to open this drop draft.",ephemeral=True)
    return command
