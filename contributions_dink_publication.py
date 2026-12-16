"""Draft-only publisher of independently verified Dink proposals.

The trusted worker supplies the canonical catalogue; no client prices or
client-controlled images URLs are used. Never retry an ambiguous Discord send.
"""
import asyncio
import json
import discord
from contributions_policy import DROPS_CHANNEL_ID,positive_int
from contributions_review_ledger import ReviewLedger
from contributions_drop_catalogue import ItemCatalogue
from contributions_drop_publisher import check_channel,screenshot_file
from contributions_public_card import member_appearance
from contributions_final_review import FinalReviewView,render_pending,identity

class DinkPublication:
    def __init__(self,ledger):
        if not isinstance(ledger,ReviewLedger):
            raise TypeError("Review ledger required")
        self.ledger=ledger
        with ledger.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS dink_final_publication (
                event_key TEXT NOT NULL,revision INTEGER NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('sending','bound','published')),
                PRIMARY KEY(event_key,revision))""")
            db.execute("""CREATE TABLE IF NOT EXISTS dink_review_archive (
                record_id INTEGER PRIMARY KEY,digest TEXT NOT NULL UNIQUE,
                metadata TEXT NOT NULL,received TEXT NOT NULL,screenshot BLOB NOT NULL)""")
    def pending(self,limit=25):
        if not positive_int(limit) or limit>100:
            raise ValueError("Invalid batch size")
        with self.ledger.transaction() as db:
            rows=db.execute("""SELECT s.event_key,s.revision FROM reviewed_submissions s
                JOIN reviewed_proposals p ON p.event_key=s.event_key AND p.revision=s.revision
                WHERE s.state='pending' AND p.evidence_ref LIKE 'dink-drop:%'
                AND NOT EXISTS(SELECT 1 FROM reviewed_message_bindings b WHERE b.event_key=s.event_key AND b.revision=s.revision)
                AND NOT EXISTS(SELECT 1 FROM dink_final_publication q WHERE q.event_key=s.event_key AND q.revision=s.revision)
                ORDER BY s.event_key LIMIT ?""",(limit,)).fetchall()
            return [tuple(r) for r in rows]
    def proposal(self,event_key,revision):
        with self.ledger.transaction() as db:
            row=db.execute("""SELECT s.submitter,s.state,s.category,p.allocation,p.evidence_ref
                FROM reviewed_submissions s JOIN reviewed_proposals p
                ON p.event_key=s.event_key AND p.revision=s.revision
                WHERE s.event_key=? AND s.revision=?""",(event_key,revision)).fetchone()
            if not row or row["state"]!="pending" or row["category"]!="drops":
                return None
            parts=row["evidence_ref"].split(":")
            if len(parts)!=3 or parts[0]!="dink-drop" or not parts[1].isdigit():
                raise ValueError("Canonical Dink evidence required")
            archive=db.execute("SELECT digest,metadata,received,screenshot FROM dink_review_archive WHERE record_id=?",(int(parts[1]),)).fetchone()
            if not archive:
                raise ValueError("Durable Dink evidence missing")
            result=dict(row)
            result["allocation"]=dict(json.loads(result["allocation"]))
            from contributions_dink_bridge import verify_archived_observation
            result["screenshot"]=verify_archived_observation(archive,parts[2])
        value=self.ledger.drop_valuation(event_key)
        if not value or value["evidence_ref"]!=result["evidence_ref"]:
            raise ValueError("Retained canonical valuation required")
        result["drop_value_gp"]=value["effective_gp"]
        result["item_id"]=value["item_id"]
        return result
    def reserve(self,event_key,revision):
        with self.ledger.transaction() as db:
            row=db.execute("SELECT state,revision FROM reviewed_submissions WHERE event_key=?",(event_key,)).fetchone()
            if not row or tuple(row)!=("pending",revision):
                return False
            if db.execute("SELECT 1 FROM reviewed_message_bindings WHERE event_key=? AND revision=?",(event_key,revision)).fetchone():
                return False
            return db.execute("INSERT OR IGNORE INTO dink_final_publication VALUES (?,?,'sending')",(event_key,revision)).rowcount==1
    def advance(self,event_key,revision,old,new):
        if (old,new) not in (("sending","bound"),("bound","published")):
            raise ValueError("Invalid publication transition")
        with self.ledger.transaction() as db:
            return db.execute("UPDATE dink_final_publication SET state=? WHERE event_key=? AND revision=? AND state=?",
                              (new,event_key,revision,old)).rowcount==1

async def publish_one(queue,channel,bot,catalogue,event_key,revision,*,snapshot_provider,policy_provider):
    check_channel(channel)
    if not isinstance(queue,DinkPublication) or not isinstance(catalogue,ItemCatalogue) or bot.user is None:
        raise ValueError("Trusted publication adapters required")
    proposal=await asyncio.to_thread(queue.proposal,event_key,revision)
    if proposal is None:
        return "stale"
    item=catalogue.resolve(f"item:{proposal['item_id']}")
    if item is None:
        raise ValueError("Canonical item unavailable")
    appearance=await member_appearance(channel.guild,proposal["submitter"],item_name=item.name,item_key=item.key)
    embed=render_pending(item.name,proposal,**appearance)
    file=screenshot_file(proposal["screenshot"],"proof")
    embed.set_image(url="attachment://"+file.filename)
    if not await asyncio.to_thread(queue.reserve,event_key,revision):
        file.close()
        return "reserved"
    try:
        message=await channel.send(embed=embed,file=file,allowed_mentions=discord.AllowedMentions.none())
    finally:
        file.close()
    if identity(message)!=(DROPS_CHANNEL_ID,message.id,bot.user.id):
        raise ValueError("Unexpected publication identity")
    await asyncio.to_thread(queue.ledger.bind_message,event_key,revision,
        channel_id=DROPS_CHANNEL_ID,message_id=message.id,bot_id=bot.user.id,
        original_embed=embed.to_dict(),archive_ref=proposal["evidence_ref"],drop_value_gp=proposal["drop_value_gp"])
    if not await asyncio.to_thread(queue.advance,event_key,revision,"sending","bound"):
        raise ValueError("Publication state changed")
    card=await asyncio.to_thread(queue.ledger.pending_card,message.id)
    if not card:
        return "terminal"
    await message.edit(view=FinalReviewView(queue.ledger,card,snapshot_provider,policy_provider))
    await asyncio.to_thread(queue.advance,event_key,revision,"bound","published")
    return "published"

async def publish_pending(queue,channel,bot,catalogue,*,snapshot_provider,policy_provider,limit=25):
    check_channel(channel)
    results=[]
    for event_key,revision in await asyncio.to_thread(queue.pending,limit):
        try:
            state=await publish_one(queue,channel,bot,catalogue,event_key,revision,
                                    snapshot_provider=snapshot_provider,policy_provider=policy_provider)
        except Exception:
            state="reconciliation_required"
        results.append((event_key,revision,state))
    return results
