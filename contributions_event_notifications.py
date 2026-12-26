"""Explicit private event decision delivery, with no startup registration.

Requires exclusive runtime ownership of the ledger. Ambiguous attempts are
never automatically resent. No public fallback or disclosure of staff notes.
"""
import asyncio
from contributions_volume_lease import finish_thread
import discord
from contributions_policy import positive_int
from contributions_review_ledger import ReviewLedger

class EventNotificationWorker:
    def __init__(self,bot,ledger):
        if not isinstance(ledger,ReviewLedger):
            raise TypeError("Trusted review ledger required")
        self.bot=bot
        self.ledger=ledger
        self.lock=asyncio.Lock()

    async def deliver(self,action_id):
        async with self.lock:
            job=await asyncio.to_thread(self.ledger.event_notification,action_id)
            if job is None:
                raise ValueError("Unknown event notification")
            state=job["state"]
            if state=="sending":
                await finish_thread(self.ledger.record_event_notification,action_id,"sending","unknown")
                return "unknown"
            if state!="pending":
                return state
            if not self.bot.is_ready():
                return "pending"
            # A newer correction or reversal may have superseded this notice.
            # Hold it for private staff reconciliation, not an outdated DM.
            expected={"approve":"approved","deny":"denied","correction":"correction"}
            if (job["submission_state"]!=expected[job["action"]] or job["current_revision"]!=job["revision"]):
                await finish_thread(self.ledger.record_event_notification,action_id,"pending","unknown")
                return "unknown"
            if not await finish_thread(self.ledger.record_event_notification,action_id,"pending","sending"):
                return "hold"
            try:
                if not positive_int(job["submitter"]):
                    raise ValueError("Invalid recipient")
                user=await self.bot.fetch_user(job["submitter"])
                if user.id!=job["submitter"] or user.bot:
                    raise ValueError("Invalid recipient")
                fresh=await asyncio.to_thread(self.ledger.event_notification,action_id)
                if (fresh["submission_state"]!=expected[job["action"]] or fresh["current_revision"]!=job["revision"]):
                    state="unknown"
                else:
                    messages={"approve":"Your event contribution has been approved.",
                              "deny":"Your event contribution was not approved. Contact Novus staff if you have questions.",
                              "correction":"Your event contribution needs a proof clarification. Novus staff can review updated evidence."}
                    await user.send("**NOVUS | Event contribution**\n"+messages[job["action"]],
                                    allowed_mentions=discord.AllowedMentions.none())
                    state="sent"
            except (discord.Forbidden,discord.NotFound):
                state="failed"
            except Exception:
                state="unknown"
            await finish_thread(self.ledger.record_event_notification,action_id,"sending",state)
            return state

    async def recover_page(self,*,after="",limit=100):
        ids=await asyncio.to_thread(self.ledger.event_notification_ids,after=after,limit=limit)
        results=[]
        for action_id in ids:
            results.append((action_id,await self.deliver(action_id)))
        return {"results":results,"next_after":ids[-1] if len(ids)==limit else ""}
