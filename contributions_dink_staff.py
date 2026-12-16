"""Private, owner-bound review of held automatic loot. No public staff queue."""
import asyncio
import discord
from discord import app_commands
from contributions_policy import GUILD_ID,normalize_rsn
from contributions_dink_bridge import read_observation
from contributions_drop_publisher import screenshot_file
from novus_brand_palette import CHAMPAGNE
from novus_roles import STAFF_IDS

async def authorize(interaction):
    if interaction.guild_id!=GUILD_ID or not {r.id for r in getattr(interaction.user,"roles",())}&STAFF_IDS:
        raise PermissionError("Staff only")
    member=await interaction.guild.fetch_member(interaction.user.id)
    if member.id!=interaction.user.id or not {r.id for r in member.roles}&STAFF_IDS:
        raise PermissionError("Current staff role required")
    return member.id

class PartyModal(discord.ui.Modal,title="NOVUS | Resolve Party"):
    members=discord.ui.TextInput(label="Verified Novus RSNs",placeholder="Recipient and other Novus participants, comma-separated",style=discord.TextStyle.paragraph,max_length=400)
    guests=discord.ui.TextInput(label="Verified guest RSNs",placeholder="Comma-separated; leave empty if none",required=False,style=discord.TextStyle.paragraph,max_length=1500)
    def __init__(self,view):
        super().__init__(timeout=300)
        self.parent=view
    async def on_submit(self,interaction):
        if interaction.user.id!=self.parent.owner:
            await interaction.response.send_message("This review is not available to you.",ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            actor=await authorize(interaction)
            runtime=self.parent.runtime
            snapshot=await runtime.snapshot_provider()
            member_names=tuple(normalize_rsn(n) for n in str(self.members.value).split(",") if n.strip())
            guests=tuple(normalize_rsn(n) for n in str(self.guests.value).split(",") if n.strip())
            by_name={name:wid for wid,name in snapshot.account_names.items()}
            ids=[]
            for name in member_names:
                identity=snapshot.identity(by_name[name])
                if identity is None or not identity.eligible_for_cp() or snapshot.primary_wom_ids.get(identity.discord_id)!=identity.wom_id:
                    raise ValueError("Unverified participant")
                ids.append(identity.discord_id)
            record,item=self.parent.record_id,self.parent.item_id
            result=await asyncio.to_thread(runtime.routing.router.resolve_held,runtime.routing.imports.queue,
                record,item,snapshot,runtime.catalogue.current,actor_id=actor,staff_ids={actor},
                member_ids=tuple(ids),guest_names=guests)
        except Exception:
            await interaction.followup.send("Unable to resolve party. Check the actual participants, guest identities and your staff authorization.",ephemeral=True)
            return
        if result["state"]=="staged":
            self.parent.stop()
            await interaction.followup.send("Party resolved. Original Dink proof queued for staff verification.",ephemeral=True)
        else:
            await interaction.followup.send("Submission still requires reconciliation. No CP awarded.",ephemeral=True)

class HeldView(discord.ui.View):
    def __init__(self,runtime,owner,row):
        super().__init__(timeout=300)
        self.runtime=runtime
        self.owner=owner
        self.record_id=row["record_id"]
        self.item_id=row["item_id"]
        if row["state"]=="held":
            button=discord.ui.Button(label="Resolve Party",style=discord.ButtonStyle.primary)
            button.callback=self.open
            self.add_item(button)
    async def open(self,interaction):
        try:
            if self.is_finished() or interaction.user.id!=self.owner or interaction.guild_id!=GUILD_ID or not {r.id for r in getattr(interaction.user,"roles",())}&STAFF_IDS:
                raise PermissionError("Staff only")
            await interaction.response.send_modal(PartyModal(self))
        except Exception:
            if not interaction.response.is_done():
                await interaction.response.send_message("Staff review unavailable.",ephemeral=True)

def build_held_command(runtime):
    async def held(interaction:discord.Interaction,record_id:str="",item_id:str=""):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            actor=await authorize(interaction)
            rows=await asyncio.to_thread(runtime.routing.held,25)
            if not record_id and not item_id:
                embed=discord.Embed(title="NOVUS | Held Dink Submissions",colour=CHAMPAGNE,
                    description="\n".join(f"**{r['record_id']} / {r['item_id']}** • {r['reason']}" for r in rows) or "No held loot submissions.")
                embed.set_footer(text="Use the record and item IDs to inspect the original evidence privately.")
                await interaction.followup.send(embed=embed,ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
                return
            row=next(r for r in rows if str(r["record_id"])==record_id and str(r["item_id"])==item_id)
            obs=await asyncio.to_thread(read_observation,runtime.routing.imports.queue,row["record_id"])
            item=runtime.catalogue.current.resolve(f"item:{row['item_id']}")
            if item is None:
                raise ValueError("Canonical item unavailable")
            embed=discord.Embed(title="NOVUS | Held Dink Submission",description=discord.utils.escape_markdown(item.name),colour=CHAMPAGNE)
            embed.add_field(name="Reason",value=row["reason"],inline=False)
            embed.add_field(name="Reported recipient",value=discord.utils.escape_markdown(obs["metadata"]["rsn"]),inline=False)
            file=screenshot_file(obs["screenshot"],"proof")
            embed.set_image(url="attachment://"+file.filename)
            try:
                await interaction.followup.send(embed=embed,file=file,view=HeldView(runtime,actor,row),ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
            finally:
                file.close()
        except Exception:
            await interaction.followup.send("Held submission unavailable or staff authorization missing.",ephemeral=True)
    return app_commands.Command(name="drop-review",description="Staff: inspect and resolve held automatic submissions",callback=held)
