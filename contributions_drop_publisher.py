"""Draft-only review publisher; no runtime startup or command registration.

A single worker calls publish_pending explicitly. Ambiguous Discord sends
require reconciliation, never a blind retry. Proof bytes stay private in
intake storage and are exposed on the intended drops review card only.
"""
import asyncio
from contextlib import closing
from io import BytesIO
import sqlite3
import discord
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID,positive_int
from contributions_drop_intake_review import IntakeReview
from contributions_drop_review_card import IntakeReviewView,render_card,card_identity
from contributions_public_card import member_appearance

class PublicationQueue:
    def __init__(self,review):
        if not isinstance(review,IntakeReview):
            raise TypeError("Durable review required")
        self.review=review
        self.path=review.intake.path
        with closing(sqlite3.connect(self.path,timeout=15)) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS manual_review_publication (
                intake_id INTEGER NOT NULL REFERENCES manual_intake(id),
                revision INTEGER NOT NULL,state TEXT NOT NULL
                CHECK(state IN ('sending','bound','published')),
                PRIMARY KEY(intake_id,revision))""")
    def pending(self,limit=25):
        if not positive_int(limit) or limit>100:
            raise ValueError("Invalid batch size")
        with closing(sqlite3.connect(self.path,timeout=15)) as db:
            return db.execute("""SELECT x.id,x.rev FROM (SELECT i.id,
                (SELECT COALESCE(MAX(p.revision),1) FROM manual_intake_additional_proof p WHERE p.intake_id=i.id) AS rev
                FROM manual_intake i WHERE i.state='pending_attestation') x
                WHERE NOT EXISTS(SELECT 1 FROM manual_review_publication q WHERE q.intake_id=x.id AND q.revision=x.rev)
                ORDER BY x.id LIMIT ?""",(limit,)).fetchall()
    def reserve(self,intake_id,revision):
        with closing(sqlite3.connect(self.path,timeout=15)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT state FROM manual_intake WHERE id=?",(intake_id,)).fetchone()
            rev=db.execute("SELECT COALESCE(MAX(revision),1) FROM manual_intake_additional_proof WHERE intake_id=?",(intake_id,)).fetchone()[0]
            if row!=("pending_attestation",) or rev!=revision:
                return False
            cur=db.execute("INSERT OR IGNORE INTO manual_review_publication VALUES (?,?,'sending')",(intake_id,revision))
            return cur.rowcount==1
    def state(self,intake_id,revision):
        with closing(sqlite3.connect(self.path,timeout=15)) as db:
            row=db.execute("SELECT state FROM manual_review_publication WHERE intake_id=? AND revision=?",(intake_id,revision)).fetchone()
            return row[0] if row else None
    def advance(self,intake_id,revision,old,new):
        if (old,new) not in (("sending","bound"),("bound","published")):
            raise ValueError("Invalid publication transition")
        with closing(sqlite3.connect(self.path,timeout=15)) as db,db:
            cur=db.execute("UPDATE manual_review_publication SET state=? WHERE intake_id=? AND revision=? AND state=?",(new,intake_id,revision,old))
            return cur.rowcount==1
    def binding(self,intake_id,revision):
        with closing(sqlite3.connect(self.path,timeout=15)) as db:
            return db.execute("SELECT channel_id,message_id,bot_id FROM manual_intake_cards WHERE intake_id=? AND revision=?",(intake_id,revision)).fetchone()
    def active_bound(self,after=0,limit=100):
        if type(after) is not int or after<0 or not positive_int(limit) or limit>100:
            raise ValueError("Invalid cursor")
        with closing(sqlite3.connect(self.path,timeout=15)) as db:
            return db.execute("""SELECT c.intake_id,c.revision,c.channel_id,c.message_id,c.bot_id
                FROM manual_intake_cards c JOIN manual_intake i ON i.id=c.intake_id
                WHERE i.state='pending_attestation' AND c.message_id>?
                AND c.revision=(SELECT COALESCE(MAX(p.revision),1)
                FROM manual_intake_additional_proof p WHERE p.intake_id=i.id)
                ORDER BY c.message_id LIMIT ?""",(after,limit)).fetchall()

def check_channel(channel):
    if channel.id!=DROPS_CHANNEL_ID or channel.guild.id!=GUILD_ID:
        raise ValueError("Unexpected review channel")

def screenshot_file(data,name):
    from PIL import Image
    with Image.open(BytesIO(data)) as im:
        ext={"PNG":"png","JPEG":"jpg","WEBP":"webp"}[im.format]
    return discord.File(BytesIO(data),filename=f"{name}.{ext}")

async def publish_one(queue,channel,bot_id,intake_id,revision,*,staging=None):
    check_channel(channel)
    if not positive_int(bot_id):
        raise ValueError("Bot identity required")
    evidence=await asyncio.to_thread(queue.review.evidence_revision,intake_id)
    if not evidence or evidence["revision"]!=revision or evidence["state"]!="pending_attestation":
        return "stale"
    if not await asyncio.to_thread(queue.reserve,intake_id,revision):
        return "reserved"
    claim=evidence["claim"]
    appearance=await member_appearance(channel.guild,claim["participants"][0]["discord_id"],item_name=claim["item_name"],item_key=claim["item_key"])
    embed=render_card(intake_id,evidence,**appearance)
    file=screenshot_file(evidence["screenshot"],"proof")
    files=[file]
    if evidence["additional_proof"]:
        latest=evidence["additional_proof"][-1]
        files.append(screenshot_file(latest["screenshot"],"additional-proof"))
        embed.add_field(name="Additional proof",value="Latest requested screenshot attached; all revisions retained.",inline=False)
    embed.set_image(url="attachment://"+file.filename)
    # The send may succeed even if the HTTP response is lost. Preserve the
    # reservation for human reconciliation; never send another blindly.
    message=await channel.send(embed=embed,files=files,allowed_mentions=discord.AllowedMentions.none())
    if message.author.id!=bot_id or message.channel.id!=DROPS_CHANNEL_ID:
        raise ValueError("Unexpected review message identity")
    await asyncio.to_thread(queue.review.bind_card,intake_id,revision,
                            channel_id=DROPS_CHANNEL_ID,message_id=message.id,bot_id=bot_id)
    if not await asyncio.to_thread(queue.advance,intake_id,revision,"sending","bound"):
        raise ValueError("Publication state changed")
    view=IntakeReviewView(queue.review,intake_id,revision,bot_id=bot_id,message_id=message.id,staging=staging)
    await message.edit(view=view)
    await asyncio.to_thread(queue.advance,intake_id,revision,"bound","published")
    return "published"

async def publish_pending(queue,channel,bot_id,limit=25,*,staging=None):
    check_channel(channel)
    results=[]
    for intake_id,revision in await asyncio.to_thread(queue.pending,limit):
        try:
            state=await publish_one(queue,channel,bot_id,intake_id,revision,staging=staging)
        except Exception:
            state="reconciliation_required"
        results.append((intake_id,revision,state))
    return results

async def restore_bound(queue,channel,bot,*,after=0,limit=100,staging=None):
    """Reattach controls to exact surviving cards; never recreate missing cards."""
    check_channel(channel)
    restored=[]
    for intake_id,rev,cid,mid,bid in await asyncio.to_thread(queue.active_bound,after,limit):
        if bid!=bot.user.id:
            continue
        try:
            message=await channel.fetch_message(mid)
            if card_identity(message)!=(cid,mid,bid):
                continue
            view=IntakeReviewView(queue.review,intake_id,rev,bot_id=bid,message_id=mid,staging=staging)
            await message.edit(view=view)
            state=await asyncio.to_thread(queue.state,intake_id,rev)
            if state=="sending":
                await asyncio.to_thread(queue.advance,intake_id,rev,"sending","bound")
            if state in ("sending","bound"):
                await asyncio.to_thread(queue.advance,intake_id,rev,"bound","published")
            restored.append(mid)
        except Exception:
            continue
    return restored
