"""Draft roster controls; no public posts, command registration or CP awards."""
from dataclasses import dataclass
import asyncio
import discord
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID, positive_int
from contributions_ranking_preview import Participant, split_allocation
from contributions_valuation import CatalogueEntry, value_entry
from contributions_manual_drop import preview_embed
from contributions_drop_guidance import attach_submission_guidance

@dataclass(frozen=True)
class RosterSelection:
    owner_id: int
    member_ids: tuple[int,...]=()
    guest_count: int=0
    def __post_init__(self):
        if (not positive_int(self.owner_id) or not isinstance(self.member_ids,tuple)
                or len(self.member_ids)>24 or any(not positive_int(x) for x in self.member_ids)
                or self.owner_id in self.member_ids or len(set(self.member_ids))!=len(self.member_ids)
                or type(self.guest_count) is not int or not 0<=self.guest_count<=99-len(self.member_ids)):
            raise ValueError("Invalid party selection")
    @property
    def ids(self):
        return (self.owner_id,*self.member_ids)
    @property
    def size(self):
        return len(self.ids)+self.guest_count
    @property
    def eligible_size(self):
        return self.size==1 or len(self.ids)>=2
    def resolve(self,snapshot,*,now=None):
        if not isinstance(snapshot,MembershipSnapshot):
            raise ValueError("Authoritative membership unavailable")
        people=[]
        for did in self.ids:
            wid=snapshot.primary_wom_ids.get(did)
            if wid is None:
                raise ValueError("A selected member is not currently verified")
            identity=snapshot.identity(wid,now=now)
            if identity is None or identity.discord_id!=did or not identity.eligible_for_cp():
                raise ValueError("A selected member is not currently eligible")
            people.append(Participant(snapshot.account_names[wid],identity))
        return tuple(people)

async def estimate_selection(draft,selection,people,valuation_provider,*,distribution="split"):
    """A hypothetical CP estimate; selected names/counts are not drop proof."""
    if not selection.eligible_size:
        return {"status":"insufficient_clan_participants","awards":{}}
    if distribution=="ffa":
        return {"status":"ffa_review_required","awards":{}}
    if valuation_provider is None:
        return None
    try:
        entry,quote=await asyncio.wait_for(valuation_provider(draft.item),timeout=8)
        if not isinstance(entry,CatalogueEntry) or entry.item_id!=draft.item.item_id or entry.fixed_points is not None:
            return None
        gp=value_entry(entry,quote)
        if gp is None:
            return None
        ids=tuple(p.identity.discord_id for p in people)
        if ids!=selection.ids:
            return None
        return split_allocation(gp,selection.size,ids,draft.owner_id)
    except Exception:
        return None

class GuestModal(discord.ui.Modal,title="Additional guests"):
    count=discord.ui.TextInput(label="Number of non-Novus participants",placeholder="0",max_length=2)
    def __init__(self,view):
        super().__init__(timeout=180)
        self.parent_view=view
        self.count.default=str(view.selection.guest_count)
    async def on_submit(self,interaction):
        value=str(self.count.value).strip()
        if not value.isascii() or not value.isdecimal():
            await interaction.response.send_message("Enter a whole number from 0 to 99.",ephemeral=True)
            return
        await self.parent_view.change(interaction,guest_count=int(value))

class InteractiveRosterView(discord.ui.View):
    """Injected snapshot provider must return a fresh authenticated membership snapshot.

    This view is deliberately preview-only. It never treats selected participants
    or guest count as independently verified drop evidence.
    """
    def __init__(self,draft,snapshot_provider,*,kind="drop",pinned_message_id=None,valuation_provider=None):
        if draft.item.reward is not None:
            raise ValueError("Personal rewards do not use team controls")
        super().__init__(timeout=300)
        self.draft=draft
        self.snapshot_provider=snapshot_provider
        self.valuation_provider=valuation_provider
        self.distribution="split"
        self.selection=RosterSelection(draft.owner_id)
        self.lock=asyncio.Lock()
        attach_submission_guidance(self,owner_id=draft.owner_id,kind=kind,pinned_message_id=pinned_message_id)
    def authorized(self,interaction):
        return interaction.guild_id==GUILD_ID and interaction.user.id==self.draft.owner_id and not self.is_finished()
    async def interaction_check(self,interaction):
        if self.authorized(interaction):
            return True
        await interaction.response.send_message("This submission is not available to you.",ephemeral=True)
        return False
    async def change(self,interaction,*,member_ids=None,guest_count=None,distribution=None):
        if not await self.interaction_check(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        async with self.lock:
            if not self.authorized(interaction):
                await interaction.followup.send("This submission has expired.",ephemeral=True)
                return
            try:
                candidate=RosterSelection(self.draft.owner_id,
                    self.selection.member_ids if member_ids is None else tuple(member_ids),
                    self.selection.guest_count if guest_count is None else guest_count)
                snapshot=await asyncio.wait_for(self.snapshot_provider(),timeout=10)
                people=candidate.resolve(snapshot)
                mode=self.distribution if distribution is None else distribution
                if mode not in ("split","ffa"):
                    raise ValueError("Invalid distribution")
                if candidate.size==1:
                    mode="split"
                allocation=await estimate_selection(self.draft,candidate,people,self.valuation_provider,distribution=mode)
            except Exception:
                await interaction.followup.send("Unable to verify this party. Select eligible Novus members and check the guest count.",ephemeral=True)
                return
            self.selection=candidate
            self.distribution=mode
            self.distribution_button.label="Distribution: "+mode.upper()
            embed=preview_embed(self.draft,team_size=candidate.size,member_count=len(people),allocation=allocation)
            embed.add_field(name="Distribution",value="Split" if mode=="split" else "FFA • unanimous agreement proof required; CP pending review",inline=False)
            embed.add_field(name="Selected Novus participants",value=", ".join(p.rsn for p in people),inline=False)
            embed.add_field(name="Additional guests",value=str(candidate.guest_count),inline=False)
            embed.add_field(name="Proof",value="Staff must verify the actual roster and drop recipient.",inline=False)
            await interaction.edit_original_response(embed=embed,view=self,allowed_mentions=discord.AllowedMentions.none())
    @discord.ui.select(cls=discord.ui.UserSelect,placeholder="Select other Novus participants",min_values=0,max_values=24,custom_id="novus:drop:roster")
    async def members(self,interaction,select):
        await self.change(interaction,member_ids=tuple(u.id for u in select.values if u.id!=self.draft.owner_id))
    @discord.ui.button(label="Guests",style=discord.ButtonStyle.secondary,custom_id="novus:drop:guests")
    async def guests(self,interaction,button):
        await interaction.response.send_modal(GuestModal(self))
    @discord.ui.button(label="Distribution: SPLIT",style=discord.ButtonStyle.secondary,custom_id="novus:drop:distribution")
    async def distribution_button(self,interaction,button):
        await self.change(interaction,distribution="ffa" if self.distribution=="split" else "split")
    @discord.ui.button(label="Cancel",style=discord.ButtonStyle.secondary,custom_id="novus:drop:cancel")
    async def cancel(self,interaction,button):
        await interaction.response.defer(ephemeral=True)
        async with self.lock:
            self.stop()
            await interaction.edit_original_response(content="Submission cancelled.",embed=None,view=None)
