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

IMAGE_TYPES={".png":"image/png",".jpg":"image/jpeg",".jpeg":"image/jpeg",".webp":"image/webp"}

def valid_attachment(attachment):
    """Validate metadata at entry. Actual bytes must be archived/validated later."""
    key=discord_attachment_key(attachment.url)
    suffix=PurePosixPath(attachment.filename).suffix.lower()
    return bool(key and positive_int(attachment.id) and str(attachment.id)==key[2]
                and key[-1]==attachment.filename and suffix in IMAGE_TYPES
                and attachment.content_type==IMAGE_TYPES[suffix]
                and positive_int(attachment.size) and attachment.size<=MAX_PROOF_BYTES)

def build_command(*,catalogue_provider,snapshot_provider,pinned_message_id=None,valuation_provider=None):
    """Construct an unregistered guild-scoped command for later explicit activation.

    catalogue_provider is a synchronous cached reader, never a network call.
    snapshot_provider is an asynchronous authenticated Sync reader.
    """
    @app_commands.checks.cooldown(2,30.0,key=lambda i:i.user.id)
    async def drop(interaction:discord.Interaction,item:str,proof:discord.Attachment):
        if interaction.guild_id!=GUILD_ID:
            await interaction.response.send_message("This command is only available in Novus.",ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            catalogue=catalogue_provider()
            if not isinstance(catalogue,ItemCatalogue):
                raise ValueError("Catalogue unavailable")
            selected=catalogue.resolve(item)
            if selected is None:
                await interaction.followup.send("Select an item from autocomplete.",ephemeral=True)
                return
            if not valid_attachment(proof):
                await interaction.followup.send("Attach a PNG, JPEG or WebP screenshot (up to 20 MiB).",ephemeral=True)
                return
            snapshot=await asyncio.wait_for(snapshot_provider(),timeout=10)
            owner=RosterSelection(interaction.user.id)
            people=owner.resolve(snapshot)
            draft=DropDraft(interaction.user.id,selected,proof.id)
            allocation=None if selected.reward is not None else await estimate_selection(draft,owner,people,valuation_provider)
            embed=preview_embed(draft,team_size=1,member_count=1,allocation=allocation)
            embed.add_field(name="Verified RSN",value=people[0].rsn,inline=False)
            embed.add_field(name="Proof",value="Screenshot attached; staff verification pending.",inline=False)
            if selected.reward is not None:
                view=ManualDraftView(draft,pinned_message_id=pinned_message_id)
            else:
                view=InteractiveRosterView(draft,snapshot_provider,pinned_message_id=pinned_message_id,valuation_provider=valuation_provider)
            await interaction.followup.send(embed=embed,view=view,ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
        except Exception:
            await interaction.followup.send("Unable to verify your item, proof or membership. No submission was created.",ephemeral=True)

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
