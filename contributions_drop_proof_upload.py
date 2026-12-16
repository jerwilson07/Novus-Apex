"""Private proof-request upload adapter; no runtime registration or CP awards."""
import asyncio
import discord
from contributions_policy import positive_int
from contributions_drop_command import valid_attachment
from contributions_drop_intake_review import IntakeReview
from proof_archive import archive_discord_proof, archive_path

async def read_upload(review,session,attachment):
    """Use the existing bounded, Discord-only archive helper before validation."""
    if not valid_attachment(attachment):
        raise ValueError("Invalid screenshot")
    ref=await archive_discord_proof(review.intake.path,session,attachment.url)
    path=archive_path(review.intake.path,ref)
    try:
        return await asyncio.to_thread(path.read_bytes)
    finally:
        await asyncio.to_thread(path.unlink,missing_ok=True)

class ProofUploadModal(discord.ui.Modal):
    def __init__(self,view):
        super().__init__(title="Upload Additional Proof",timeout=300)
        self.parent_view=view
        self.upload=discord.ui.FileUpload(required=True,min_values=1,max_values=1)
        self.add_item(discord.ui.Label(text="Screenshot",description="PNG, JPEG or WebP",component=self.upload))
    async def on_submit(self,interaction):
        await self.parent_view.submit(interaction,list(self.upload.values))

class ProofUploadView(discord.ui.View):
    def __init__(self,review,row,loader):
        if not isinstance(review,IntakeReview) or not callable(loader) or not all(positive_int(row.get(k)) for k in ("owner_id","intake_id","action_id")):
            raise ValueError("Current private proof request required")
        super().__init__(timeout=None)
        self.review=review
        self.owner_id=row["owner_id"]
        self.intake_id=row["intake_id"]
        self.action_id=row["action_id"]
        self.loader=loader
        self.closed=False
        self.lock=asyncio.Lock()
        button=discord.ui.Button(label="Upload Proof",style=discord.ButtonStyle.primary,
                                custom_id=f"novus:drop-proof:{self.action_id}")
        button.callback=self.open_upload
        self.add_item(button)
    def authorized(self,interaction):
        return interaction.guild_id is None and interaction.user.id==self.owner_id and not self.closed
    async def current(self):
        rows=await asyncio.to_thread(self.review.current_proof_requests,after=self.action_id-1,limit=1)
        return bool(rows and rows[0]=={"action_id":self.action_id,"intake_id":self.intake_id,"owner_id":self.owner_id})
    async def open_upload(self,interaction):
        if not self.authorized(interaction):
            await interaction.response.send_message("This request is not available to you.")
            return
        # Modal response must be immediate; transaction rechecks exact request
        # when the user submits the file.
        await interaction.response.send_modal(ProofUploadModal(self))
    async def submit(self,interaction,attachments):
        if not self.authorized(interaction):
            await interaction.response.send_message("This request is not available to you.")
            return
        await interaction.response.defer(thinking=True)
        async with self.lock:
            if not self.authorized(interaction) or not await self.current():
                await interaction.followup.send("This proof request is no longer active.")
                return
            if len(attachments)!=1 or not valid_attachment(attachments[0]):
                await interaction.followup.send("Attach one PNG, JPEG or WebP screenshot up to 20 MiB.")
                return
            attachment=attachments[0]
            try:
                data=await self.loader(attachment)
                result=await asyncio.to_thread(self.review.add_proof,self.intake_id,
                    owner_id=self.owner_id,attachment_id=attachment.id,data=data,
                    request_action_id=self.action_id)
            except Exception:
                await interaction.followup.send("Proof could not be saved. Please check that it is a new valid screenshot and try again.")
                return
            self.closed=True
            self.stop()
            await interaction.followup.send(f"Additional proof received for submission #{self.intake_id}. Pending staff review.")

def restore_proof_views(review,bot,loader):
    """Register owner-bound persistent DM views after restart; never send new DMs."""
    after=0
    count=0
    while True:
        rows=review.current_proof_requests(after=after)
        if not rows:
            return count
        for row in rows:
            bot.add_view(ProofUploadView(review,row,loader))
            after=row["action_id"]
            count+=1
