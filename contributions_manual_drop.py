"""Draft manual drop interaction primitives, no command registration or writes."""
from dataclasses import dataclass
import discord
from contributions_policy import GUILD_ID, VerifiedIdentity, normalize_rsn, positive_int
from contributions_ranking_preview import Participant, preview_drop, load_draft
from contributions_drop_catalogue import SearchItem
from contributions_valuation import CatalogueEntry
from contributions_drop_guidance import attach_submission_guidance
from novus_brand_palette import CHAMPAGNE

@dataclass(frozen=True)
class DropDraft:
    owner_id: int
    item: SearchItem
    proof_id: int
    def __post_init__(self):
        if not positive_int(self.owner_id) or not positive_int(self.proof_id) or not isinstance(self.item,SearchItem):
            raise ValueError("Verified interaction, item and attachment required")

def verified_roster(clan,guests):
    """Adapter supplies trusted Participant records, not raw selected Discord IDs."""
    clan,guests=tuple(clan),tuple(guests)
    if not clan or len(clan)+len(guests)>100:
        raise ValueError("Invalid roster")
    for person in clan:
        if (not isinstance(person,Participant) or not isinstance(person.identity,VerifiedIdentity)
                or not person.identity.eligible_for_cp() or person.confirmed_guest):
            raise ValueError("Unverified clan participant")
    for person in guests:
        if not isinstance(person,Participant) or person.identity is not None or person.confirmed_guest is not True:
            raise ValueError("Unverified guest")
    names=[normalize_rsn(p.rsn) for p in clan+guests]
    ids=[p.identity.discord_id for p in clan]
    if len(set(names))!=len(names) or len(set(ids))!=len(ids):
        raise ValueError("Duplicate participant")
    return clan+guests

def preview_manual(draft,entry,quote,*,recipient,clan,guests=(),distribution="split",
                   party_evidence_verified=False,ffa_evidence_verified=False):
    """Hypothetical allocation only. User claims alone never authorize review."""
    if draft.item.reward is not None:
        raise ValueError("Personal rewards require the achievement review path")
    if not isinstance(entry,CatalogueEntry) or entry.item_id!=draft.item.item_id or entry.fixed_points is not None:
        raise ValueError("Catalogue eligibility must be independently resolved")
    party=verified_roster(clan,guests)
    if draft.owner_id not in {p.identity.discord_id for p in party if p.identity is not None}:
        raise PermissionError("Submitter must be an eligible participant")
    if distribution not in ("split","ffa"):
        raise ValueError("Unknown distribution")
    # Loot ownership never changes CP allocation. FFA evidence remains a
    # separate clan-rule review requirement, not a scoring input.
    result=preview_drop(entry,quote,1,recipient,party,verified_party=party_evidence_verified)
    if distribution=="ffa" and not ffa_evidence_verified:
        result["ffa_proof_required"]=True
    return result

def preview_embed(draft,*,team_size,member_count,allocation=None):
    if not positive_int(team_size) or not positive_int(member_count) or member_count>team_size:
        raise ValueError("Invalid participant counts")
    embed=discord.Embed(title="NOVUS | Manual Drop Submission",colour=discord.Colour(CHAMPAGNE))
    embed.add_field(name="Item",value=draft.item.name,inline=False)
    if draft.item.reward is not None:
        points=load_draft()["fixed_points"][draft.item.reward]
        embed.add_field(name="Potential CP",value=f"{points} CP (subject to evidence and duplicate review)",inline=False)
    else:
        embed.add_field(name="Party",value=f"{team_size} active • {member_count} Novus",inline=False)
        if team_size>1 and member_count<2:
            embed.add_field(name="Eligibility",value="At least two Novus members are required for team drops.",inline=False)
        elif allocation and allocation.get("status")=="preview":
            embed.add_field(name="Estimated drop value",value=f"{allocation['effective_gp']:,} GP" if "effective_gp" in allocation else "Unavailable",inline=False)
            awards=allocation["awards"]
            embed.add_field(name="Estimated CP",value="\n".join(f"<@{did}>: {points} CP" for did,points in awards.items()) or "No qualifying CP",inline=False)
        else:
            embed.add_field(name="Estimated CP",value="Pending roster, item and valuation verification",inline=False)
    embed.set_footer(text="Private draft • Estimates assume submitter received the drop • No CP awarded")
    return embed

class ManualDraftView(discord.ui.View):
    """Owner-bound, private controls; submit is deliberately not enabled yet."""
    def __init__(self,draft,*,kind="drop",pinned_message_id=None):
        super().__init__(timeout=300)
        self.draft=draft
        if draft.item.reward is not None:
            kind="pet" if draft.item.key.startswith("pet:") else "radiant" if draft.item.reward=="radiant oathplate" else "personal"
        else:
            self.add_item(discord.ui.UserSelect(placeholder="Select other Novus participants",
                           min_values=0,max_values=24,custom_id="novus:manual-drop:members",disabled=True))
        attach_submission_guidance(self,owner_id=draft.owner_id,kind=kind,pinned_message_id=pinned_message_id)
    async def interaction_check(self,interaction):
        if interaction.guild_id==GUILD_ID and interaction.user.id==self.draft.owner_id:
            return True
        await interaction.response.send_message("This submission is not available to you.",ephemeral=True)
        return False
