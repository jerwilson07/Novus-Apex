"""Explicit recovery operations for the shared draft CP review ledger.
No background task is started here. Caller owns the single worker lifecycle.
"""
import asyncio
import discord
from contributions_drop_publisher import check_channel
from contributions_final_review import FinalReviewView,identity,deliver_decision

async def restore_final_cards(ledger,channel,bot,*,snapshot_provider,policy_provider,limit=100):
    check_channel(channel)
    if bot.user is None:
        raise ValueError("Bot identity required")
    restored=[]
    unresolved=[]
    after=0
    while True:
        page=await asyncio.to_thread(ledger.pending_cards,after=after,limit=limit)
        if not page:
            break
        for binding in page:
            after=binding["message_id"]
            if binding["channel_id"]!=channel.id or binding["bot_id"]!=bot.user.id:
                unresolved.append(after)
                continue
            try:
                message=await channel.fetch_message(after)
                if identity(message)!=(channel.id,after,bot.user.id):
                    raise ValueError("Unexpected review card")
                card=await asyncio.to_thread(ledger.pending_card,after)
                if card is None or card["event_key"]!=binding["event_key"] or card["revision"]!=binding["revision"]:
                    continue
                # Register a persistent view rather than editing a visible
                # pending card at startup; this avoids racing terminal edits.
                bot.add_view(FinalReviewView(ledger,card,snapshot_provider,policy_provider),message_id=after)
                restored.append(after)
            except Exception:
                unresolved.append(after)
    return {"restored":restored,"unresolved":unresolved}

async def recover_decisions(ledger,bot,*,limit=100):
    """Retry idempotent card work only, never an uncertain private DM."""
    after=None
    done=[]
    unresolved=[]
    while True:
        rows=await asyncio.to_thread(ledger.unfinished_deliveries,after=after,limit=limit)
        if not rows:
            break
        for row in rows:
            after=row["action_id"]
            if row["dm_state"]=="sending":
                # The process may have stopped after Discord accepted the DM.
                # No blind replay and no public denial explanation.
                unresolved.append(after)
                continue
            try:
                if await deliver_decision(ledger,bot,after):
                    done.append(after)
                else:
                    unresolved.append(after)
            except Exception:
                unresolved.append(after)
    return {"done":done,"unresolved":unresolved}
