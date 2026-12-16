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
            from contextlib import closing
            import sqlite3
            with closing(sqlite3.connect(self.service.runtime.review.intake.path,timeout=15)) as db:
                closed=db.execute("SELECT 1 FROM manual_intake_duplicate_links WHERE intake_id=? AND revision=?",(self.intake_id,self.revision)).fetchone()
            if closed or not evidence or evidence["state"]!="ready_for_ledger" or evidence["revision"]!=self.revision:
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
            elif result.get("handoff")=="linked_existing":
                self.stop()
                await interaction.followup.send("Duplicate linked to the original submission. Evidence retained; no new CP awarded.",ephemeral=True)
            else:
                await interaction.followup.send("No new award was created. Existing or ineligible evidence requires reconciliation.",ephemeral=True)

async def restore_staging_views(service,channel,bot,*,limit=100):
    """Recover verified proof cards that have not reached final review.
    Never replace a bound final card, even if its decision is terminal.
    """
    from contextlib import closing
    import sqlite3
    from contributions_drop_publisher import check_channel
    from contributions_final_review import identity
    check_channel(channel)
    if not 1<=limit<=100 or bot.user is None:
        raise ValueError("Invalid staging recovery")
    from contributions_duplicate_cleanup import DuplicateCleanup
    DuplicateCleanup(service.runtime.review,service.runtime.ledger)
    after=0
    restored=[]
    unresolved=[]
    while True:
        with closing(sqlite3.connect(service.runtime.review.intake.path,timeout=15)) as db:
            rows=db.execute("""SELECT c.intake_id,c.revision,c.channel_id,c.message_id,c.bot_id
                FROM manual_intake_cards c JOIN manual_intake i ON i.id=c.intake_id
                WHERE i.state='ready_for_ledger' AND c.message_id>?
                AND NOT EXISTS(SELECT 1 FROM manual_intake_duplicate_links d WHERE d.intake_id=c.intake_id AND d.revision=c.revision)
                AND c.revision=(SELECT COALESCE(MAX(p.revision),1) FROM manual_intake_additional_proof p WHERE p.intake_id=i.id)
                ORDER BY c.message_id LIMIT ?""",(after,limit)).fetchall()
        if not rows:
            break
        for ident,revision,cid,mid,bid in rows:
            after=mid
            if (cid,bid)!=(channel.id,bot.user.id):
                unresolved.append(mid)
                continue
            try:
                with service.runtime.ledger.transaction() as db:
                    bound=db.execute("SELECT 1 FROM reviewed_message_bindings WHERE message_id=?",(mid,)).fetchone()
                if bound:
                    continue
                message=await channel.fetch_message(mid)
                if identity(message)!=(cid,mid,bid):
                    raise ValueError("Wrong card identity")
                current=await asyncio.to_thread(service.runtime.review.evidence_revision,ident)
                if current["state"]!="ready_for_ledger" or current["revision"]!=revision:
                    continue
                view=StaffStageView(service,ident,revision,bot_id=bid,message_id=mid)
                # A crash may have occurred after verification was recorded but
                # before the button edit reached Discord.
                with service.runtime.ledger.transaction() as db:
                    if db.execute("SELECT 1 FROM reviewed_message_bindings WHERE message_id=?",(mid,)).fetchone():
                        continue
                await message.edit(view=view)
                bot.add_view(view,message_id=mid)
                restored.append(mid)
            except Exception:
                unresolved.append(mid)
    return {"restored":restored,"unresolved":unresolved}
