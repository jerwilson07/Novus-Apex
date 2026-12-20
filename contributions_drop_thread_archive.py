"""Optional private Discord thread mirror for durable manual-drop proof.

Requires an explicitly configured, existing Apex-owned private thread under
#drops. Never creates/deletes channels, changes permissions, posts to public
news/drop channels, or awards CP. The local archive remains authoritative.
"""
import asyncio
import io
import logging
import discord

from contributions_evidence_archive import image_digest
from contributions_manual_drop import ManualDropArchive
from contributions_manual_drop_discord import read_screenshots
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID,positive_int

log=logging.getLogger(__name__)
EXTENSIONS={"image/png":"png","image/jpeg":"jpg","image/webp":"webp"}


async def durable_write(fn,*args):
    """Do not detach an archive journal mutation when its callback is canceled."""
    pending=asyncio.create_task(asyncio.to_thread(fn,*args))
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError:
        await asyncio.gather(pending,return_exceptions=True)
        raise


class DropThreadArchive:
    def __init__(self,bot,archive,*,thread_id):
        if not isinstance(archive,ManualDropArchive) or not positive_int(thread_id) or thread_id==DROPS_CHANNEL_ID:
            raise ValueError("Explicit private archive thread and durable proof required")
        self.bot=bot
        self.archive=archive
        self.thread_id=thread_id
        with archive.archive.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS manual_drop_thread_copies (
                receipt_key TEXT NOT NULL REFERENCES manual_drop_receipts(receipt_key),
                image_index INTEGER NOT NULL, digest TEXT NOT NULL, thread_id INTEGER NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('sending','unknown','verified')),
                message_id INTEGER UNIQUE, PRIMARY KEY(receipt_key,image_index))""")

    async def _thread(self):
        if not self.bot.is_ready() or not positive_int(getattr(getattr(self.bot,"user",None),"id",None)):
            raise ValueError("Apex is not ready")
        thread=await self.bot.fetch_channel(self.thread_id)
        if (not isinstance(thread,discord.Thread) or thread.id!=self.thread_id
                or getattr(thread.guild,"id",None)!=GUILD_ID or thread.parent_id!=DROPS_CHANNEL_ID
                or thread.owner_id!=self.bot.user.id or thread.type!=discord.ChannelType.private_thread
                or thread.archived or thread.locked):
            raise ValueError("Expected an active Apex-owned private drops archive thread")
        return thread

    def _reserve(self,receipt,index,digest):
        with self.archive.archive.transaction() as db:
            row=db.execute("SELECT digest,thread_id,state,message_id FROM manual_drop_thread_copies "
                           "WHERE receipt_key=? AND image_index=?",(receipt.receipt_key,index)).fetchone()
            if row is None:
                db.execute("INSERT INTO manual_drop_thread_copies VALUES (?,?,?,?,'sending',NULL)",
                           (receipt.receipt_key,index,digest,self.thread_id))
                return "send",None
            if row[:2]!=(digest,self.thread_id):
                raise ValueError("Conflicting proof thread identity")
            # An ambiguous send is never retried automatically. A known
            # message can always be read back without generating another post.
            return "read" if row[3] is not None else "hold",row[3]

    def _bind_message(self,receipt,index,message_id):
        if not positive_int(message_id):
            raise ValueError("Expected a Discord message ID")
        with self.archive.archive.transaction() as db:
            cur=db.execute("UPDATE manual_drop_thread_copies SET message_id=? WHERE "
                           "receipt_key=? AND image_index=? AND state='sending' AND message_id IS NULL",
                           (message_id,receipt.receipt_key,index))
            if cur.rowcount!=1:
                raise ValueError("Unexpected proof mirror receipt")

    def _outcome(self,receipt,index,state):
        if state not in ("unknown","verified"):
            raise ValueError("Invalid proof copy outcome")
        with self.archive.archive.transaction() as db:
            row=db.execute("SELECT message_id FROM manual_drop_thread_copies WHERE receipt_key=? AND image_index=?",
                           (receipt.receipt_key,index)).fetchone()
            if row is None or (state=="verified" and row[0] is None):
                raise ValueError("Proof mirror message not bound")
            db.execute("UPDATE manual_drop_thread_copies SET state=? WHERE receipt_key=? AND image_index=?",
                       (state,receipt.receipt_key,index))

    def _message_matches(self,message,message_id):
        return (message.id==message_id and getattr(message.author,"id",None)==self.bot.user.id
                and getattr(getattr(message,"guild",None),"id",None)==GUILD_ID
                and getattr(getattr(message,"channel",None),"id",None)==self.thread_id
                and getattr(message,"webhook_id",None) is None)

    async def _verify(self,thread,message_id,digest,filename,content):
        message=await thread.fetch_message(message_id)
        if (not self._message_matches(message,message_id) or message.content!=content
                or len(message.attachments)!=1):
            raise ValueError("Archive message ownership mismatch")
        attachment=message.attachments[0]
        if attachment.filename!=filename:
            raise ValueError("Archive attachment identity mismatch")
        images=await read_screenshots(message.attachments)
        if image_digest(images[0])!=digest:
            raise ValueError("Archive attachment bytes differ from local proof")

    async def mirror(self,receipt_key):
        """Copy at most four exact originals with durable per-image delivery receipts.

        The caller must be an explicitly enabled private archive worker. A
        failure does not remove or replace the original proof or imply success.
        """
        receipt,images=await asyncio.to_thread(self.archive.read,receipt_key)
        thread=await self._thread()
        results=[]
        for index,image in enumerate(images,1):
            digest=receipt.proof_digests[index-1]
            filename=f"drop-{receipt.receipt_key.removeprefix('manual-drop:')}-{index}.{EXTENSIONS[image.media_type]}"
            content=f"Proof | {receipt.receipt_key} | {index}"
            action,message_id=await durable_write(self._reserve,receipt,index,digest)
            if action=="hold":
                results.append({"index":index,"status":"needs_reconciliation","message_id":None})
                continue
            try:
                if action=="send":
                    file=discord.File(io.BytesIO(image.data),filename=filename)
                    try:
                        message=await thread.send(content=content,
                            file=file,allowed_mentions=discord.AllowedMentions.none())
                    finally:
                        file.close()
                    if not self._message_matches(message,message.id):
                        raise ValueError("Unexpected archive message")
                    message_id=message.id
                    await durable_write(self._bind_message,receipt,index,message_id)
                await self._verify(thread,message_id,digest,filename,content)
                await durable_write(self._outcome,receipt,index,"verified")
            except Exception as exc:
                log.warning("Manual proof thread copy withheld reason=%s",type(exc).__name__)
                await durable_write(self._outcome,receipt,index,"unknown")
                results.append({"index":index,"status":"needs_reconciliation","message_id":message_id})
                continue
            results.append({"index":index,"status":"verified","message_id":message_id})
        return {"status":"verified" if all(row["status"]=="verified" for row in results)
                else "needs_reconciliation","copies":results}
