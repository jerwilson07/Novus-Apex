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
from novus_brand_palette import BLUE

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

def pending_event_proposals(ledger, *, after="", limit=10, event_key=None):
    """Staff-only caller; list unbound pending event proposals without mutation."""
    from contributions_review_ledger import identifier
    if not isinstance(ledger,ReviewLedger) or type(limit) is not int or not 1<=limit<=25:
        raise ValueError("Invalid event review page")
    if after:
        identifier(after,160,"cursor")
    if event_key is not None:
        identifier(event_key,160,"event key")
    with ledger.transaction() as db:
        rows=db.execute("""SELECT s.event_key,s.revision,s.occurred_at,s.submitter,
            p.allocation,p.evidence_ref,p.policy_version,a.attestor_id
            FROM reviewed_submissions s JOIN reviewed_proposals p
                ON s.event_key=p.event_key AND s.revision=p.revision
            JOIN reviewed_source_attestors a ON a.event_key=s.event_key
            LEFT JOIN reviewed_message_bindings b
                ON b.event_key=s.event_key AND b.revision=s.revision
            WHERE s.state='pending' AND s.category='events' AND b.message_id IS NULL
                AND p.evidence_ref LIKE 'event-attestation:%'
                AND s.event_key>? AND (? IS NULL OR s.event_key=?)
            ORDER BY s.event_key LIMIT ?""",(after,event_key,event_key,limit)).fetchall()
        result=[]
        for row in rows:
            record=dict(row)
            record["allocation"]=dict(json.loads(record["allocation"]))
            result.append(record)
        return result

class EventReviewCommands:
    def __init__(self,ledger,archive):
        if not isinstance(ledger,ReviewLedger):
            raise TypeError("Trusted review ledger required")
        self.ledger=ledger
        self.archive=EventAttestationArchive(archive)

    async def inspect(self,interaction,event_key="",after=""):
        import io
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            if interaction.guild_id!=GUILD_ID or interaction.user.bot:
                raise PermissionError("Novus staff only")
            staff=await interaction.guild.fetch_member(interaction.user.id)
            if staff.id!=interaction.user.id or staff.bot or not any(r.id in STAFF_IDS for r in staff.roles):
                raise PermissionError("Current staff required")
            if event_key and after:
                raise ValueError("Use a proposal key or a page cursor, not both")
            rows=await asyncio.to_thread(pending_event_proposals,self.ledger,after=after,limit=10,
                                         event_key=event_key or None)
            if event_key and rows:
                row=rows[0]
                metadata,proof=await asyncio.to_thread(self.archive.read,row["evidence_ref"])
                # Require a consistent canonical event key before displaying proof.
                parts=row["event_key"].split(":")
                if (len(parts)!=5 or parts[:1]!=["community"]
                        or parts[1] not in ("attendance","event_host")
                        or parts[2]!="discord-event" or parts[3]!=str(metadata["event_id"])
                        or parts[4]!=str(row["submitter"])
                        or metadata["reviewer_id"]!=row["attestor_id"]):
                    raise ValueError("Proposal and proof disagree")
                ext={"image/png":"png","image/jpeg":"jpg","image/webp":"webp"}[proof.media_type]
                amount=sum(row["allocation"].values())
                embed=discord.Embed(title="NOVUS | Event contribution review",colour=discord.Colour(BLUE),
                    description=f"Proposal: `{row['event_key']}`\nRevision: {row['revision']}\nRecipient: <@{row['submitter']}>\nProposed CP: **{amount:,}**\nAttested by: <@{metadata['reviewer_id']}>\nEvent ID: {metadata['event_id']}")
                embed.set_footer(text="Draft policy · no points awarded")
                await interaction.followup.send(embed=embed,file=discord.File(io.BytesIO(proof.data),filename=f"event-proof.{ext}"),
                    ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
                return
            if event_key:
                message="No matching pending event proposal."
            elif rows:
                message="**Pending event contributions (draft)**\n"+"\n".join(
                    f"`{r['event_key']}` · {sum(r['allocation'].values()):,} CP" for r in rows)
                if len(rows)==10:
                    message+=f"\nNext page cursor: `{rows[-1]['event_key']}`"
            else:
                message="No pending event contributions on this page."
            await interaction.followup.send(message,ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
        except Exception:
            await interaction.followup.send("Event review unavailable or evidence could not be verified.",ephemeral=True)

class EventDecisionCommands:
    """Explicit staff-only decision adapter. No startup registration or public messages."""
    def __init__(self,ledger,archive,load_membership,*,approved_policy_versions=()):
        if not isinstance(ledger,ReviewLedger) or not callable(load_membership):
            raise TypeError("Trusted event review services required")
        self.ledger=ledger
        self.archive=EventAttestationArchive(archive)
        self.load_membership=load_membership
        self.approved=frozenset(approved_policy_versions)
        self.lock=asyncio.Lock()

    async def _staff(self,interaction):
        if interaction.guild_id!=GUILD_ID or interaction.user.bot or not positive_int(interaction.id):
            raise PermissionError("Novus staff only")
        staff=await interaction.guild.fetch_member(interaction.user.id)
        if staff.id!=interaction.user.id or staff.bot or not any(r.id in STAFF_IDS for r in staff.roles):
            raise PermissionError("Current staff required")
        return staff

    async def decide(self,interaction,event_key,revision,decision,reason=""):
        from contributions_membership import MAX_AGE_SECONDS
        import time
        if decision not in ("approve","deny","correction") or not positive_int(revision):
            raise ValueError("Invalid event decision")
        async with self.lock:
            staff=await self._staff(interaction)
            rows=await asyncio.to_thread(pending_event_proposals,self.ledger,event_key=event_key,limit=1)
            if not rows or rows[0]["revision"]!=revision:
                raise ValueError("Stale pending event")
            row=rows[0]
            metadata,_=await asyncio.to_thread(self.archive.read,row["evidence_ref"])
            parts=event_key.split(":")
            if (len(parts)!=5 or parts[0]!="community" or parts[1] not in ("attendance","event_host")
                    or parts[2]!="discord-event" or parts[3]!=str(metadata["event_id"])
                    or parts[4]!=str(row["submitter"]) or metadata["guild_id"]!=GUILD_ID
                    or metadata["reviewer_id"]!=row["attestor_id"] or metadata["event_end"]!=row["occurred_at"]
                    or metadata["membership_at_event_verified"] is not True
                    or set(row["allocation"])!={row["submitter"]}):
                raise ValueError("Event evidence mismatch")
            if staff.id in (row["submitter"],row["attestor_id"]):
                raise PermissionError("Independent staff review required")
            active=set()
            if decision=="approve":
                if row["policy_version"] not in self.approved or row["policy_version"].startswith(("draft-","council-draft-")):
                    raise ValueError("Policy is not approved")
                snapshot=await self.load_membership()
                if not isinstance(snapshot,MembershipSnapshot):
                    raise ValueError("Verified membership required")
                wid=snapshot.primary_wom_ids.get(row["submitter"])
                allowed=metadata["attended_wom_ids"] if parts[1]=="attendance" else [metadata["actual_host_wom_id"]]
                if wid is None or wid not in allowed:
                    raise ValueError("Current primary does not match event evidence")
                active=snapshot.active_members|snapshot.active_trials
            staff=await self._staff(interaction)
            if decision=="approve" and not 0<=int(time.time())-snapshot.generated_at<=MAX_AGE_SECONDS:
                raise ValueError("Membership expired during review")
            return await asyncio.to_thread(self.ledger.decide,event_key,"event-review:"+str(interaction.id),
                staff.id,decision,revision,staff_ids={staff.id},active_recipient_ids=active,reason=reason,
                approved_policy_versions=self.approved,expected_evidence_ref=row["evidence_ref"],require_unbound=True)

    async def correct_proof(self,interaction,event_key,revision,screenshot,confirmed):
        """Original staff attestor may clarify proof, never alter the allocation."""
        from types import SimpleNamespace
        from contributions_membership import MAX_AGE_SECONDS
        from contributions_evidence_archive import image_digest
        from contributions_review_ledger import identifier
        import time
        if confirmed is not True or not positive_int(revision):
            raise ValueError("Explicit correction confirmation required")
        identifier(event_key,160,"event key")
        async with self.lock:
            staff=await self._staff(interaction)
            def load():
                with self.ledger.transaction() as db:
                    row=db.execute("""SELECT s.submitter,s.occurred_at,p.evidence_ref,a.attestor_id
                        FROM reviewed_submissions s JOIN reviewed_proposals p
                        ON s.event_key=p.event_key AND s.revision=p.revision
                        JOIN reviewed_source_attestors a ON a.event_key=s.event_key
                        WHERE s.event_key=? AND s.category='events' AND s.state='correction'
                          AND s.revision=?""",(event_key,revision)).fetchone()
                    return dict(row) if row else None
            row=await asyncio.to_thread(load)
            if not row or row["attestor_id"]!=staff.id or row["submitter"]==staff.id:
                raise PermissionError("Original independent staff attestor required")
            metadata,old=await asyncio.to_thread(self.archive.read,row["evidence_ref"])
            parts=event_key.split(":")
            if (len(parts)!=5 or parts[0]!="community" or parts[1] not in ("attendance","event_host")
                    or parts[2]!="discord-event" or parts[3]!=str(metadata["event_id"])
                    or parts[4]!=str(row["submitter"]) or metadata["guild_id"]!=GUILD_ID
                    or metadata["reviewer_id"]!=staff.id or metadata["event_end"]!=row["occurred_at"]
                    or metadata["membership_at_event_verified"] is not True):
                raise ValueError("Original event evidence mismatch")
            if image_digest(screenshot)==image_digest(old):
                raise ValueError("Replacement proof must differ")
            snapshot=await self.load_membership()
            if not isinstance(snapshot,MembershipSnapshot):
                raise ValueError("Current membership required")
            wid=snapshot.primary_wom_ids.get(row["submitter"])
            eligible=metadata["attended_wom_ids"] if parts[1]=="attendance" else [metadata["actual_host_wom_id"]]
            if wid is None or wid not in eligible:
                raise ValueError("Current identity no longer matches event evidence")
            event=SimpleNamespace(id=metadata["event_id"],start_time=datetime.fromisoformat(metadata["event_start"]),
                end_time=datetime.fromisoformat(metadata["event_end"]))
            attestation=StaffEventAttestation(event.id,staff.id,tuple(metadata["attended_wom_ids"]),
                metadata["actual_host_wom_id"],row["evidence_ref"],True)
            new_ref=await asyncio.to_thread(self.archive.retain,event,attestation,screenshot)
            staff=await self._staff(interaction)
            if not 0<=int(time.time())-snapshot.generated_at<=MAX_AGE_SECONDS:
                raise ValueError("Membership expired during correction")
            return await asyncio.to_thread(self.ledger.correct_attested_event,event_key,staff.id,revision,
                staff_ids={staff.id},expected_evidence_ref=row["evidence_ref"],new_evidence_ref=new_ref)

    async def submit_correction(self,interaction,event_key,revision,proof,confirmed):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            await self._staff(interaction)
            if (confirmed is not True or not isinstance(proof,discord.Attachment)
                    or not 1<=proof.size<=MAX_IMAGE_BYTES
                    or proof.content_type not in ("image/png","image/jpeg","image/webp")):
                raise ValueError("Confirmed replacement screenshot required")
            screenshot=Screenshot(proof.content_type,await proof.read())
            result=await self.correct_proof(interaction,event_key,revision,screenshot,confirmed)
        except Exception:
            await interaction.followup.send("Correction not confirmed. Check the current revision and retained evidence before retrying.",ephemeral=True)
            return
        await interaction.followup.send(f"Replacement proof retained. Revision {result} is pending independent review. No CP awarded.",ephemeral=True)

    async def submit(self,interaction,event_key,revision,decision,reason=""):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            result=await self.decide(interaction,event_key,revision,decision,reason)
        except Exception:
            await interaction.followup.send("Decision not confirmed. Check the current proposal, authorization, proof and policy before retrying.",ephemeral=True)
            return
        await interaction.followup.send(f"Event review recorded: {result}.",ephemeral=True,
                                        allowed_mentions=discord.AllowedMentions.none())

def install_event_decision(tree,service):
    if not isinstance(service,EventDecisionCommands):
        raise TypeError("Trusted event decision service required")
    guild=discord.Object(id=GUILD_ID)
    if tree.get_command("eventdecision",guild=guild) or tree.get_command("eventdecision"):
        raise ValueError("Event decision command already exists")
    @app_commands.choices(decision=[app_commands.Choice(name="Approve",value="approve"),
        app_commands.Choice(name="Deny",value="deny"),app_commands.Choice(name="Request correction",value="correction")])
    async def eventdecision(interaction:discord.Interaction,event_key:str,revision:int,decision:str,reason:str=""):
        await service.submit(interaction,event_key,revision,decision,reason)
    tree.add_command(app_commands.Command(name="eventdecision",description="Record independent staff event decision",callback=eventdecision),guild=guild)

def install_event_correction(tree,service):
    if not isinstance(service,EventDecisionCommands):
        raise TypeError("Trusted event decision service required")
    guild=discord.Object(id=GUILD_ID)
    if tree.get_command("eventcorrect",guild=guild) or tree.get_command("eventcorrect"):
        raise ValueError("Event correction command already exists")
    async def eventcorrect(interaction:discord.Interaction,event_key:str,revision:int,proof:discord.Attachment,confirmed:bool):
        await service.submit_correction(interaction,event_key,revision,proof,confirmed)
    tree.add_command(app_commands.Command(name="eventcorrect",description="Replace proof for an event correction request",callback=eventcorrect),guild=guild)

def install_event_review(tree,service):
    if not isinstance(service,EventReviewCommands):
        raise TypeError("Trusted event review required")
    guild=discord.Object(id=GUILD_ID)
    if tree.get_command("eventreview",guild=guild) or tree.get_command("eventreview"):
        raise ValueError("Event review command already exists")
    @app_commands.describe(event_key="Exact proposal key to inspect archived proof",after="Optional next page cursor")
    async def eventreview(interaction:discord.Interaction,event_key:str="",after:str=""):
        await service.inspect(interaction,event_key,after)
    tree.add_command(app_commands.Command(name="eventreview",description="Inspect pending event contributions and proof",callback=eventreview),guild=guild)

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
