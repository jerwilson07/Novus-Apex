"""Explicit staff event intake; all results are draft review proposals, never awards."""
import asyncio
import hashlib
import json
from datetime import datetime,timezone
import discord
from discord import app_commands
from contributions_event_source import StaffEventAttestation,queue_scheduled_event
from contributions_evidence_archive import EvidenceArchive,Screenshot,MAX_IMAGE_BYTES
from contributions_review_ledger import ReviewLedger
from contributions_policy import GUILD_ID,positive_int,stamp
from contributions_membership import MembershipSnapshot
from novus_roles import STAFF_IDS

class EventAttestationArchive:
    def __init__(self,archive):
        if not isinstance(archive,EvidenceArchive):
            raise TypeError("Durable archive required")
        self.archive=archive
        with archive.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS event_attestations (
                attestation_key TEXT PRIMARY KEY, metadata TEXT NOT NULL,
                archive_ref TEXT NOT NULL)""")

    def retain(self,event,attestation,screenshot):
        from contributions_evidence_archive import image_digest
        metadata={"guild_id":GUILD_ID,"event_id":event.id,"reviewer_id":attestation.reviewer_id,
                  "event_start":stamp(event.start_time),"event_end":stamp(event.end_time),
                  "attended_wom_ids":sorted(attestation.attended_wom_ids),
                  "actual_host_wom_id":attestation.actual_host_wom_id,
                  "membership_at_event_verified":attestation.membership_at_event_verified,
                  "proof_digest":image_digest(screenshot)}
        raw=json.dumps(metadata,sort_keys=True,separators=(",",":"))
        key="event-attestation:"+hashlib.sha256(raw.encode()).hexdigest()
        ref=self.archive.retain(key,1,[screenshot])
        with self.archive.transaction() as db:
            old=db.execute("SELECT metadata,archive_ref FROM event_attestations WHERE attestation_key=?",(key,)).fetchone()
            if old is None:
                db.execute("INSERT INTO event_attestations VALUES (?,?,?)",(key,raw,ref))
            elif old!=(raw,ref):
                raise ValueError("Conflicting archived attestation")
        return key

    def read(self,key):
        with self.archive.transaction() as db:
            row=db.execute("SELECT metadata,archive_ref FROM event_attestations WHERE attestation_key=?",(key,)).fetchone()
        if row is None or key!="event-attestation:"+hashlib.sha256(row[0].encode()).hexdigest():
            raise ValueError("Missing or changed attestation")
        metadata=json.loads(row[0])
        images=self.archive.read(key,1,row[1])
        from contributions_evidence_archive import image_digest
        if len(images)!=1 or image_digest(images[0])!=metadata["proof_digest"]:
            raise ValueError("Attestation proof mismatch")
        return metadata,images[0]

def parse_ids(value):
    import re
    if not isinstance(value,str) or len(value)>2000:
        raise ValueError("Invalid attendee list")
    parts=[v for v in re.split(r"[\s,]+",value.strip()) if v]
    if not 1<=len(parts)<=50 or any(not re.fullmatch(r"[0-9]{1,19}",v) for v in parts):
        raise ValueError("Enter up to 50 Discord user IDs")
    ids=tuple(int(v) for v in parts)
    if any(not positive_int(v) for v in ids) or len(set(ids))!=len(ids):
        raise ValueError("Duplicate or invalid attendee")
    return ids

class EventCreditCommands:
    def __init__(self,ledger,archive,load_membership,*,launch_at,raider_bot_id):
        if not isinstance(ledger,ReviewLedger) or not callable(load_membership) or not positive_int(raider_bot_id):
            raise TypeError("Trusted event services required")
        self.ledger=ledger
        self.archive=EventAttestationArchive(archive)
        self.load_membership=load_membership
        self.launch_at=launch_at
        self.raider_bot_id=raider_bot_id

    async def submit(self,interaction,event_id,attendees,proof,confirmed,host_id=""):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            if interaction.guild_id!=GUILD_ID or confirmed is not True or interaction.user.bot:
                raise PermissionError("Staff-confirmed actual attendance required")
            staff=await interaction.guild.fetch_member(interaction.user.id)
            if staff.id!=interaction.user.id or staff.bot or not any(r.id in STAFF_IDS for r in staff.roles):
                raise PermissionError("Current staff required")
            event_ids=parse_ids(event_id)
            if len(event_ids)!=1:
                raise ValueError("One completed event ID required")
            ids=parse_ids(attendees)
            hosts=parse_ids(host_id) if host_id.strip() else ()
            if len(hosts)>1:
                raise ValueError("One actual host required")
            if (not isinstance(proof,discord.Attachment) or not 1<=proof.size<=MAX_IMAGE_BYTES
                    or proof.content_type not in ("image/png","image/jpeg","image/webp")):
                raise ValueError("Supported screenshot required")
            data=await proof.read()
            screenshot=Screenshot(proof.content_type,data)
            from contributions_evidence_archive import image_digest
            image_digest(screenshot)
            snapshot=await self.load_membership()
            if not isinstance(snapshot,MembershipSnapshot):
                raise ValueError("Verified roster required")
            primary=snapshot.primary_wom_ids
            if any(did not in primary for did in ids+hosts):
                raise ValueError("Unresolved eligible primary")
            attestation=StaffEventAttestation(event_ids[0],staff.id,tuple(primary[did] for did in ids),
                primary[hosts[0]] if hosts else None,"staff:pending-archive",True)
            async def retain(event,attestation):
                return await asyncio.to_thread(self.archive.retain,event,attestation,screenshot)
            result=await queue_scheduled_event(interaction.guild,self.ledger,snapshot,attestation,
                launch_at=self.launch_at,raider_bot_id=self.raider_bot_id,retain_attestation=retain)
        except Exception:
            await interaction.followup.send("Event credit could not be confirmed. Check the archived record and pending proposals before retrying. No CP was awarded.",ephemeral=True)
            return
        await interaction.followup.send(
            f"Event review: {result['status']}. {len(result['queued'])} proposal results; {len(result['held'])} held. No CP awarded.",
            ephemeral=True,allowed_mentions=discord.AllowedMentions.none())

def install_event_credit(tree,service):
    """Explicit future registration only; no automatic tree sync."""
    if not isinstance(service,EventCreditCommands):
        raise TypeError("Trusted event intake required")
    guild=discord.Object(id=GUILD_ID)
    if tree.get_command("eventcredit",guild=guild) or tree.get_command("eventcredit"):
        raise ValueError("Event credit command already exists")
    @app_commands.describe(event_id="Completed Discord scheduled event ID",
        attendees="Actual attendees' Discord IDs, separated by spaces or commas",
        proof="Screenshot supporting the attestation",
        confirmed="Confirm actual attendance and eligible membership at the time",
        host_id="Actual host's Discord ID, if verified")
    async def eventcredit(interaction:discord.Interaction,event_id:str,attendees:str,
                          proof:discord.Attachment,confirmed:bool,host_id:str=""):
        await service.submit(interaction,event_id,attendees,proof,confirmed,host_id)
    command=app_commands.Command(name="eventcredit",description="Stage verified event contribution proposals",callback=eventcredit)
    tree.add_command(command,guild=guild)
