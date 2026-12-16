"""Draft-only in-place handoff from verified proof to final CP review.

Only a trusted single publication worker calls this adapter. It never creates
another message, awards CP, or attaches controls to an unrelated claim.
"""
import asyncio
from contextlib import closing
from io import BytesIO
import hashlib
import json
import sqlite3
from PIL import Image
import discord
from contributions_policy import DROPS_CHANNEL_ID
from contributions_drop_ledger_bridge import verified_intake
from contributions_drop_publisher import PublicationQueue,check_channel
from contributions_final_review import FinalReviewView,render_pending,identity
from contributions_public_card import member_appearance
from contributions_review_ledger import ReviewLedger

def proposal_for_intake(queue,ledger,intake_id,revision,event_key):
    with closing(sqlite3.connect(queue.path,timeout=15)) as db:
        actor=db.execute("""SELECT actor_id FROM manual_intake_review_actions
            WHERE intake_id=? AND evidence_revision=? AND decision='approve'""",(intake_id,revision)).fetchone()
    if not actor:
        raise ValueError("Proof has not been verified")
    evidence,owner,received,digest=verified_intake(queue.review,intake_id,actor[0],{actor[0]},revision)
    claim=evidence["claim"]
    prefix=("manual-drop:" if claim["item_key"].startswith("item:") else
            "pet-proof:manual:" if claim["item_key"].startswith("pet:") else "achievement-proof:manual:")
    expected=f"{prefix}{intake_id}:{revision}:{digest}"
    with ledger.transaction() as db:
        row=db.execute("""SELECT s.*,p.allocation,p.evidence_ref,a.attestor_id
            FROM reviewed_submissions s JOIN reviewed_proposals p
            ON p.event_key=s.event_key AND p.revision=s.revision
            JOIN reviewed_source_attestors a ON a.event_key=s.event_key
            WHERE s.event_key=?""",(event_key,)).fetchone()
        if not row or row["submitter"]!=owner or row["evidence_ref"]!=expected or row["attestor_id"]!=actor[0]:
            raise ValueError("Canonical proposal does not belong to this proof")
        result=dict(row)
    result["allocation"]=dict(json.loads(result["allocation"]))
    if not set(result["allocation"])<={p["discord_id"] for p in claim["participants"]}:
        raise ValueError("Allocation contains nonparty recipient")
    valuation=ledger.drop_valuation(event_key)
    if result["category"]=="drops":
        if valuation is None or valuation["evidence_ref"]!=expected:
            raise ValueError("Missing or mismatched retained GP valuation")
        # A manual report may be filed by a teammate. Render the actual
        # verified loot recipient, not the Discord submitter.
        recipients=[p for p in valuation["party"] if p[2]==valuation["recipient_wom_id"]]
        if len(recipients)!=1 or recipients[0][1] not in {p["discord_id"] for p in claim["participants"]}:
            raise ValueError("Verified recipient missing from original party")
        result["display_recipient"]=recipients[0][1]
    else:
        result["display_recipient"]=owner
    result["drop_value_gp"]=valuation["effective_gp"] if valuation else None
    return evidence,result

async def verify_attachment(message,data,stem):
    with Image.open(BytesIO(data)) as im:
        filename=stem+"."+{"PNG":"png","JPEG":"jpg","WEBP":"webp"}[im.format]
    candidates=[a for a in message.attachments if a.filename==filename]
    if len(candidates)!=1 or candidates[0].size!=len(data):
        raise ValueError("Original proof attachment missing or changed")
    if hashlib.sha256(await candidates[0].read()).digest()!=hashlib.sha256(data).digest():
        raise ValueError("Original proof attachment integrity mismatch")
    return filename

async def handoff(queue,ledger,channel,bot,intake_id,revision,event_key,*,snapshot_provider,policy_provider):
    if not isinstance(queue,PublicationQueue) or not isinstance(ledger,ReviewLedger):
        raise TypeError("Durable intake and review ledger required")
    check_channel(channel)
    evidence,proposal=await asyncio.to_thread(proposal_for_intake,queue,ledger,intake_id,revision,event_key)
    if proposal["state"]!="pending":
        return "terminal"
    binding=await asyncio.to_thread(queue.binding,intake_id,revision)
    if not binding or binding[0]!=DROPS_CHANNEL_ID or bot.user is None or binding[2]!=bot.user.id:
        raise ValueError("Exact original review message required")
    message=await channel.fetch_message(binding[1])
    if identity(message)!=binding:
        raise ValueError("Original message identity changed")
    proof=await verify_attachment(message,evidence["screenshot"],"proof")
    if evidence["additional_proof"]:
        await verify_attachment(message,evidence["additional_proof"][-1]["screenshot"],"additional-proof")
    # Preserve the original stored allocation and image, even after restarting.
    existing=await asyncio.to_thread(ledger.pending_card,binding[1])
    if existing:
        if existing["event_key"]!=event_key or existing["revision"]!=proposal["revision"]:
            raise ValueError("Conflicting final card")
        embed=discord.Embed.from_dict(existing["original_embed"])
    else:
        claim=evidence["claim"]
        appearance=await member_appearance(channel.guild,proposal["display_recipient"],item_name=claim["item_name"],item_key=claim["item_key"])
        embed=render_pending(claim["item_name"],proposal,**appearance)
        embed.set_image(url="attachment://"+proof)
        if evidence["additional_proof"]:
            embed.add_field(name="Additional proof",value="Latest requested screenshot attached.",inline=False)
        await asyncio.to_thread(ledger.bind_message,event_key,proposal["revision"],
            channel_id=binding[0],message_id=binding[1],bot_id=binding[2],
            original_embed=embed.to_dict(),archive_ref=proposal["evidence_ref"],
            drop_value_gp=proposal["drop_value_gp"],fixed_reward=proposal["category"]!="drops")
    card=await asyncio.to_thread(ledger.pending_card,binding[1])
    if not card or card["event_key"]!=event_key:
        return "terminal"
    view=FinalReviewView(ledger,card,snapshot_provider,policy_provider)
    # Omit attachments: Discord retains original uploads on message edit.
    await message.edit(embed=embed,view=view,allowed_mentions=discord.AllowedMentions.none())
    # If a decision raced a recovery edit, immediately reconcile the terminal
    # card rather than leaving final controls on an already decided message.
    if not await asyncio.to_thread(ledger.pending_card,binding[1]):
        from contributions_final_review import deliver_decision
        with ledger.transaction() as db:
            action=db.execute("""SELECT action_id FROM reviewed_delivery
                WHERE event_key=? AND revision=?""",(event_key,proposal["revision"])).fetchone()
        if action:
            # Existing delivery may already be marked done. Render from the
            # committed record again to repair an edit that arrived too late.
            row=await asyncio.to_thread(ledger.delivery,action[0])
            if row["kind"]=="approve" and row["state"]=="approved":
                from contributions_final_review import render_approved
                await message.edit(embed=render_approved(row),view=None,allowed_mentions=discord.AllowedMentions.none())
            elif row["kind"]=="deny":
                await deliver_decision(ledger,bot,action[0],message=message)
        return "terminal"
    return "ready_for_final_review"
