"""Draft drop guidance UI. No command registration, posting or live awards.

The future /drop adapter attaches the owner-bound checklist to the private
confirmation BEFORE submission. A pinned panel can use the same rule text.
"""
import discord
from contributions_policy import GUILD_ID, DROPS_CHANNEL_ID
from novus_brand_palette import CHAMPAGNE
from contributions_ranking_preview import load_draft

BASE = (
    "1. Select the correct item and verified RSN.\n"
    "2. Attach a full-client screenshot showing your RSN, the drop in chat and the date.\n"
    "3. List all active participants, including guests. Team drops require at least 2 verified Novus members (duo: both; trio: at most 1 guest).\n"
    "4. Guests count toward the CP split but receive no CP. Only Novus participants are displayed on public cards. CP allocation is independent of loot distribution; if FFA, include proof of unanimous agreement.\n"
    "5. Review your submission before sending."
)
RAIDS = {
    "cox": "CoX: show party size in chat, raid overlay or party tab. For scaled raids, show all active participants and total points; exclude scaling accounts.",
    "tob": "ToB: show the open chest or raid scoreboard inside the raid.",
    "toa": "ToA: show the end-of-raid scoreboard inside the raid.",
    "tfa": "TFA: show the end-of-raid scoreboard inside the raid.",
}
PERSONAL = (
    "1. Select the unlock and verified RSN.\n"
    "2. Attach full-client proof of ownership or acquisition.\n"
    "3. Include the acquisition date for newly earned credit. Eligible historical ownership may count toward lifetime CP only.\n"
    "4. Submit as an individual; no team split."
)
RADIANT = "Radiant Oathplate: show radiant armour or all five sigils. One reward per member."
PETS = ("1. Select the named pet and verified RSN.\n"
        "2. Show the new pet acquisition in chat with full-client screenshot and date.\n"
        "3. Repeat acquisitions after CP launch count in full. Historical ownership, reclaims and metamorphoses do not count.\n"
        "4. Each acquisition may be credited only once; no team split.")

def checklist(kind="all"):
    if kind not in ("all","drop","personal","radiant","pet",*RAIDS):
        raise ValueError("Unknown submission guidance")
    if kind=="pet":
        return PETS
    if kind in ("personal","radiant"):
        return PERSONAL + ("\n\n"+RADIANT if kind=="radiant" else "")
    if kind in RAIDS:
        return BASE+"\n\n**Raid proof**\n"+RAIDS[kind]
    if kind=="drop":
        return BASE+"\n\nFor raids, capture the drop inside the raid with proof of team size."
    return ("**Drops**\n"+BASE+"\n\n**Raid proof**\n"+
            "\n".join(RAIDS.values())+"\n\n**Personal unlocks**\n"+PERSONAL+"\n"+RADIANT+"\n\n**Pets**\n"+PETS)

class DropRulesModal(discord.ui.Modal,title="Submission Rules"):
    def __init__(self,kind="all"):
        super().__init__(timeout=300)
        self.add_item(discord.ui.TextDisplay(checklist(kind)))

    async def on_submit(self,interaction):
        await interaction.response.defer(ephemeral=True)

class DropRulesButton(discord.ui.Button):
    def __init__(self,*,kind="all",owner_id=None):
        checklist(kind)
        super().__init__(label="Submission Rules",style=discord.ButtonStyle.secondary,
                         custom_id="novus:drop-rules:"+kind)
        self.kind=kind
        self.owner_id=owner_id

    async def callback(self,interaction):
        if interaction.guild_id!=GUILD_ID or (self.owner_id is not None and interaction.user.id!=self.owner_id):
            await interaction.response.send_message("This submission is not available to you.",ephemeral=True)
            return
        await interaction.response.send_modal(DropRulesModal(self.kind))

def rules_panel():
    """Reusable panel; caller must explicitly publish/pin in the configured channel."""
    policy=load_draft()["drop"]
    embed=discord.Embed(title="NOVUS | Drop Submissions",colour=discord.Colour(CHAMPAGNE),
        description="Submit eligible drops, pets and unlocks through Dink or manually using `/drop`.\n\n"
        f"**1 CP per {policy['gp_per_point']//1000000}M GP**\n"
        f"**{policy['maximum_points_per_person_per_drop']} CP maximum per person, per drop**\n\n"
        "Guests count toward the CP split but receive no CP. Only Novus participants are displayed on public cards.\n\n"
        "Check the proof requirements before submitting.")
    view=discord.ui.View(timeout=None)
    view.add_item(DropRulesButton())
    return embed,view

def attach_submission_guidance(view,*,owner_id,kind,pinned_message_id=None):
    """Add the checklist to an existing private pre-submit confirmation."""
    if type(owner_id) is not int or owner_id<=0:
        raise ValueError("Authenticated submitter required")
    view.add_item(DropRulesButton(kind=kind,owner_id=owner_id))
    if pinned_message_id is not None:
        if type(pinned_message_id) is not int or pinned_message_id<=0:
            raise ValueError("Invalid pinned rules message")
        view.add_item(discord.ui.Button(label="Full Guidance",style=discord.ButtonStyle.link,
            url=f"https://discord.com/channels/{GUILD_ID}/{DROPS_CHANNEL_ID}/{pinned_message_id}"))
    return view
