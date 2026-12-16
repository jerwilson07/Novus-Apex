"""Secondary Discord archive of approved CP evidence only.
The persistent database remains authoritative. Never trust an expired CDN URL,
publish denied proof, or retry an ambiguous archive upload blindly.
"""
import asyncio
import hashlib
import re
from contextlib import closing
import sqlite3
import discord
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID,positive_int
from contributions_drop_intake import image_digest
from contributions_drop_publisher import screenshot_file

def check_thread(thread,thread_id):
    if (not positive_int(thread_id) or thread.id!=thread_id or
        thread.guild.id!=GUILD_ID or thread.parent_id!=DROPS_CHANNEL_ID or
        thread.type!=discord.ChannelType.private_thread):
        raise ValueError("Configured private proof archive thread under drops required")

async def check_access(thread,bot,thread_id):
    """Refuse evidence delivery unless explicit private-thread membership is staff-only.

    Discord administrators and users with Manage Threads may still have platform
    access; their parent-channel permissions require a separate live audit.
    """
    from novus_roles import STAFF_IDS
    check_thread(thread,thread_id)
    if bot.user is None or thread.locked or thread.invitable is not False:
        raise ValueError("Proof archive must be non-invitable and unlocked")
    members=await thread.fetch_members()
    # Reject potentially truncated lists rather than guessing who has access.
    if len(members)>=100:
        raise ValueError("Archive thread membership requires reconciliation")
    for entry in members:
        did=entry.id
        if not positive_int(did):
            raise ValueError("Unverified archive member")
        if did==bot.user.id:
            continue
        member=await thread.guild.fetch_member(did)
        if member.id!=did or member.bot or not any(r.id in STAFF_IDS for r in member.roles):
            raise ValueError("Non-staff archive member")

class ThreadArchive:
    def __init__(self,ledger,review):
        self.ledger=ledger
        self.review=review
        with ledger.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS cp_thread_archive (
                event_key TEXT NOT NULL,revision INTEGER NOT NULL,proof_digest TEXT NOT NULL,
                thread_id INTEGER NOT NULL,state TEXT NOT NULL CHECK(state IN ('sending','archived')),
                message_id INTEGER,attachment_id INTEGER,
                PRIMARY KEY(event_key,revision,proof_digest))""")

    def approved(self,after="",limit=50):
        if not positive_int(limit) or limit>100:
            raise ValueError("Invalid archive batch")
        with self.ledger.transaction() as db:
            return [dict(r) for r in db.execute("""SELECT s.event_key,s.revision,b.message_id,b.archive_ref
                FROM reviewed_submissions s JOIN reviewed_message_bindings b
                ON s.event_key=b.event_key AND s.revision=b.revision
                WHERE s.state='approved' AND s.event_key>? ORDER BY s.event_key LIMIT ?""",
                (after,limit)).fetchall()]

    def evidence(self,row):
        ref=row["archive_ref"]
        match=re.fullmatch(r"(?:manual-drop:|pet-proof:manual:|achievement-proof:manual:)([1-9][0-9]*):([1-9][0-9]*):([a-f0-9]{64})",ref)
        if match:
            ident,rev=map(int,match.groups()[:2])
            from contributions_drop_ledger_bridge import verified_intake
            with closing(sqlite3.connect(self.review.intake.path,timeout=15)) as db:
                actor=db.execute("""SELECT actor_id FROM manual_intake_review_actions
                    WHERE intake_id=? AND evidence_revision=? AND decision='approve'""",(ident,rev)).fetchone()
            if not actor:
                raise ValueError("Verified intake required")
            proof,_,_,digest=verified_intake(self.review,ident,actor[0],{actor[0]},rev)
            if digest!=match[3]:
                raise ValueError("Evidence revision digest changed")
            return [("proof",proof["screenshot"])]+[
                ("additional-proof-"+str(p["revision"]),p["screenshot"]) for p in proof["additional_proof"]]
        match=re.fullmatch(r"dink-drop:([1-9][0-9]*):([a-f0-9]{64})",ref)
        if match:
            with self.ledger.transaction() as db:
                stored=db.execute("SELECT digest,metadata,received,screenshot FROM dink_review_archive WHERE record_id=?",(int(match[1]),)).fetchone()
            if not stored:
                raise ValueError("Dink archive identity changed")
            from contributions_dink_bridge import verify_archived_observation
            return [("proof",verify_archived_observation(stored,match[2]))]
        raise ValueError("Unsupported evidence archive")

    def reserve(self,row,digest,thread_id):
        with self.ledger.transaction() as db:
            current=db.execute("SELECT state,revision FROM reviewed_submissions WHERE event_key=?",(row["event_key"],)).fetchone()
            if not current or tuple(current)!=("approved",row["revision"]):
                raise ValueError("Only approved current proof may be archived")
            existing=db.execute("""SELECT thread_id,state FROM cp_thread_archive
                WHERE event_key=? AND revision=? AND proof_digest=?""",(row["event_key"],row["revision"],digest)).fetchone()
            if existing:
                if existing[0]!=thread_id:
                    raise ValueError("Archive destination changed")
                return existing[1]
            db.execute("INSERT INTO cp_thread_archive VALUES (?,?,?,?,'sending',NULL,NULL)",
                       (row["event_key"],row["revision"],digest,thread_id))
            return "reserved"

    def bind(self,row,digest,thread_id,message_id,attachment_id):
        if not all(positive_int(i) for i in (thread_id,message_id,attachment_id)):
            raise ValueError("Exact archive message and attachment required")
        with self.ledger.transaction() as db:
            return db.execute("""UPDATE cp_thread_archive SET state='archived',message_id=?,attachment_id=?
                WHERE event_key=? AND revision=? AND proof_digest=? AND thread_id=? AND state='sending'""",
                (message_id,attachment_id,row["event_key"],row["revision"],digest,thread_id)).rowcount==1

    def references(self,event_key):
        with self.ledger.transaction() as db:
            return [dict(r) for r in db.execute("""SELECT revision,proof_digest,thread_id,message_id,attachment_id,state
                FROM cp_thread_archive WHERE event_key=? ORDER BY revision,message_id""",(event_key,)).fetchall()]

    async def archive_one(self,thread,bot,row,thread_id):
        check_thread(thread,thread_id)
        if bot.user is None or thread.locked:
            raise ValueError("Archive thread must be available and unlocked")
        proofs=await asyncio.to_thread(self.evidence,row)
        statuses=[]
        for label,data in proofs:
            digest=image_digest(data)
            status=await asyncio.to_thread(self.reserve,row,digest,thread_id)
            if status!="reserved":
                statuses.append(status)
                continue
            if thread.archived:
                await thread.edit(archived=False)
            file=screenshot_file(data,label)
            try:
                message=await thread.send(
                    content=f"Approved proof • [Original submission](https://discord.com/channels/{GUILD_ID}/{DROPS_CHANNEL_ID}/{row['message_id']})",
                    file=file,allowed_mentions=discord.AllowedMentions.none())
            finally:
                file.close()
            if message.channel.id!=thread_id or message.author.id!=bot.user.id or len(message.attachments)!=1:
                raise ValueError("Unexpected archive upload")
            attachment=message.attachments[0]
            if attachment.size!=len(data) or hashlib.sha256(await attachment.read()).hexdigest()!=digest:
                raise ValueError("Archive attachment verification failed")
            if not await asyncio.to_thread(self.bind,row,digest,thread_id,message.id,attachment.id):
                raise ValueError("Archive receipt changed")
            statuses.append("archived")
        return statuses

    async def run(self,thread,bot,thread_id,limit=50):
        await check_access(thread,bot,thread_id)
        after=""
        results=[]
        while True:
            page=await asyncio.to_thread(self.approved,after,limit)
            if not page:
                break
            for row in page:
                after=row["event_key"]
                try:
                    statuses=await self.archive_one(thread,bot,row,thread_id)
                except Exception:
                    statuses=["reconciliation_required"]
                results.append((after,statuses))
        return results
