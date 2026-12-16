"""Private staff form for verified proof awaiting canonical proposal staging."""
import asyncio
from datetime import datetime
import discord
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID,utc
from novus_roles import STAFF_IDS

def parse_details(kind,acquisition,recipient="",guests="",correlation="",proof_kind=""):
    raw=acquisition.strip()
    historical=raw.casefold()=="historical"
    acquired=None if historical else utc(datetime.fromisoformat(raw.replace("Z","+00:00")))
    if historical and kind in ("drop","pet"):
        raise ValueError("Only permanent unlocks can receive historical credit")
    result={"acquired_at":acquired,"historical":historical}
    if kind=="drop":
        result.update(recipient=recipient.strip(),guests=tuple(s.strip() for s in guests.split(",") if s.strip()))
    if kind in ("drop","pet"):
        choice=correlation.strip()
        if not choice:
            raise ValueError("Confirm distinct acquisition or enter existing event key")
        result.update(distinct_reviewed=choice.casefold()=="distinct",
                      same_event_key=None if choice.casefold()=="distinct" else choice)
    if kind=="pet":
        result["proof_kind"]="new_acquisition"
    elif kind=="radiant":
        if proof_kind not in ("radiant_armour","all_five_sigils"):
            raise ValueError("Select the verified radiant proof type")
        result["proof_kind"]=proof_kind
    elif kind=="achievement":
        result["proof_kind"]="verified_unlock"
    return result

class StageModal(discord.ui.Modal):
    def __init__(self,parent,claim):
        super().__init__(title="NOVUS | Verify Acquisition",timeout=300)
        self.parent_view=parent
        key=claim["item_key"]
        self.kind="drop" if key.startswith("item:") else "pet" if key.startswith("pet:") else "radiant" if key=="reward:radiant oathplate" else "achievement"
        self.date=discord.ui.TextInput(placeholder="2026-12-16T15:00:00Z",max_length=40)
        self.add_item(discord.ui.Label(text="Verified acquisition time (UTC)",description="ISO date/time from proof." if self.kind in ("drop","pet") else "ISO date/time or historical ownership.",component=self.date))
        self.recipient=self.guests=self.correlation=self.proof=None
        if self.kind=="drop":
            self.recipient=discord.ui.TextInput(default=claim["participants"][0]["rsn"],max_length=12)
            self.add_item(discord.ui.Label(text="Actual recipient RSN",component=self.recipient))
            if claim["guest_count"]:
                self.guests=discord.ui.TextInput(style=discord.TextStyle.paragraph,max_length=1500)
                self.add_item(discord.ui.Label(text=f"Verified guest RSNs ({claim['guest_count']})",description="Comma-separated; private scoring evidence only.",component=self.guests))
        if self.kind in ("drop","pet"):
            self.correlation=discord.ui.TextInput(placeholder="distinct or existing canonical event key",max_length=100)
            self.add_item(discord.ui.Label(text="Duplicate review",description="Enter distinct only after checking possible duplicates.",component=self.correlation))
        if self.kind=="radiant":
            self.proof=discord.ui.Select(options=[discord.SelectOption(label="Radiant armour",value="radiant_armour"),
                discord.SelectOption(label="All five sigils",value="all_five_sigils")])
            self.add_item(discord.ui.Label(text="Verified evidence",component=self.proof))
    async def on_submit(self,interaction):
        try:
            details=parse_details(self.kind,str(self.date.value),
                str(self.recipient.value) if self.recipient else "",
                str(self.guests.value) if self.guests else "",
                str(self.correlation.value) if self.correlation else "",
                self.proof.values[0] if self.proof and self.proof.values else "")
        except (ValueError,TypeError,IndexError):
            await interaction.response.send_message("Check acquisition time, guest names and duplicate classification.",ephemeral=True)
            return
        await self.parent_view.submit(interaction,details)

class StaffStageView(discord.ui.View):
    def __init__(self,service,intake_id,revision,*,bot_id,message_id):
        super().__init__(timeout=None)
        self.service=service
        self.intake_id=intake_id
        self.revision=revision
        self.binding=(DROPS_CHANNEL_ID,message_id,bot_id)
        self.lock=asyncio.Lock()
        button=discord.ui.Button(label="Prepare CP Review",style=discord.ButtonStyle.primary,
            custom_id=f"novus:stage:{intake_id}:{revision}")
        button.callback=self.open
        self.add_item(button)
    def authorized(self,interaction):
        message=interaction.message
        return (not self.is_finished() and interaction.guild_id==GUILD_ID and interaction.channel_id==DROPS_CHANNEL_ID
            and message is not None and (message.channel.id,message.id,message.author.id)==self.binding
            and bool({r.id for r in getattr(interaction.user,"roles",())}&STAFF_IDS))
    async def open(self,interaction):
        if not self.authorized(interaction):
            await interaction.response.send_message("Staff review unavailable.",ephemeral=True)
            return
        # Read the durable proof claim, not user-supplied card text.
        try:
            evidence=await asyncio.to_thread(self.service.runtime.review.evidence_revision,self.intake_id)
            if not evidence or evidence["state"]!="ready_for_ledger" or evidence["revision"]!=self.revision:
                raise ValueError("Stale verification")
            await interaction.response.send_modal(StageModal(self,evidence["claim"]))
        except Exception:
            if not interaction.response.is_done():
                await interaction.response.send_message("Verified proof unavailable.",ephemeral=True)
    async def submit(self,interaction,details):
        if not self.authorized(interaction):
            await interaction.response.send_message("Staff review unavailable.",ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True,thinking=True)
        async with self.lock:
            if self.is_finished():
                await interaction.followup.send("Review already prepared.",ephemeral=True)
                return
            try:
                result=await self.service.stage(interaction.channel,self.intake_id,self.revision,interaction.user.id,**details)
            except Exception:
                await interaction.followup.send("Unable to stage CP. Check evidence, original verifier, valuation and duplicate classification. You can retry.",ephemeral=True)
                return
            if result.get("handoff")=="ready_for_final_review":
                self.stop()
                await interaction.followup.send("CP proposal prepared for final review. No CP awarded.",ephemeral=True)
            else:
                await interaction.followup.send("No new award was created. Existing or ineligible evidence requires reconciliation.",ephemeral=True)
