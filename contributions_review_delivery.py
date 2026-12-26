"""Staged delivery worker; no startup registration, awards or channel deletion.

The runtime must use one worker per ledger and serialize reversals with delivery.
Adapters must validate the bound bot-owned message, verify the durable archive,
and return success only after the requested Discord operation is confirmed.
"""
import asyncio
from contributions_volume_lease import finish_thread
from contributions_review_ledger import ReviewLedger
from contributions_evidence_archive import EvidenceArchive

class ReviewDeliveryWorker:
    def __init__(self, ledger, *, archive, approve_card, deny_dm, remove_denied_card):
        if not isinstance(ledger, ReviewLedger):
            raise TypeError("Review ledger required")
        if not all(callable(fn) for fn in (approve_card, deny_dm, remove_denied_card)):
            raise TypeError("Explicit delivery adapters required")
        if not isinstance(archive, EvidenceArchive):
            raise TypeError("Durable evidence archive required")
        self.archive = archive
        self.ledger = ledger
        self.approve_card = approve_card
        self.deny_dm = deny_dm
        self.remove_denied_card = remove_denied_card
        self.lock = asyncio.Lock()
        self.stopped = False

    async def _read(self, action_id):
        return await asyncio.to_thread(self.ledger.delivery, action_id)

    async def _record(self, action_id, step, old, new):
        return await finish_thread(self.ledger.record_delivery, action_id, step, old, new)

    async def _proof_retained(self, job):
        return await asyncio.to_thread(self.archive.verify, job["event_key"], job["revision"], job["archive_ref"])

    async def deliver(self, action_id):
        async with self.lock:
            if self.stopped:
                return "hold_runtime_stopped"
            job = await self._read(action_id)
            if job is None:
                return "missing"
            expected = {"approve": "approved", "deny": "denied"}.get(job["kind"])
            if expected is None or job["state"] != expected:
                return "hold_state_changed"
            if job["card_state"] != "done" and not await self._proof_retained(job):
                return "hold_evidence"
            if job["kind"] == "deny":
                if job["dm_state"] == "pending":
                    if not await self._record(action_id, "dm_state", "pending", "sending"):
                        return "hold_concurrent"
                    # Claim is durable before contacting Discord. A timeout,
                    # crash or unexpected result is ambiguous, not a retry.
                    try:
                        result = await self.deny_dm(job)
                    except Exception:
                        result = "unknown"
                    outcome = {"dm_sent": "sent", "dm_failed": "failed"}.get(
                        result if isinstance(result, str) else "", "unknown")
                    await self._record(action_id, "dm_state", "sending", outcome)
                elif job["dm_state"] == "sending":
                    # Only the sole worker may run recovery, never concurrently
                    # with an existing sender. Do not blindly resend a DM.
                    await self._record(action_id, "dm_state", "sending", "unknown")
                job = await self._read(action_id)
                if job["dm_state"] not in ("sent", "failed", "unknown"):
                    return "hold_dm"
            if job["card_state"] == "done":
                return "private_followup" if job["dm_state"] in ("unknown", "failed") else "done"
            if job["card_state"] not in ("pending", "failed"):
                return "hold_card"
            # Re-read committed state before external side effects. Reversal
            # commands must share this worker's lock at runtime.
            current = await self._read(action_id)
            if current is None or current["state"] != expected:
                return "hold_state_changed"
            if not await self._proof_retained(current):
                return "hold_evidence"
            adapter = self.approve_card if current["kind"] == "approve" else self.remove_denied_card
            try:
                confirmed = await adapter(current)
            except Exception:
                confirmed = False
            if confirmed is not True:
                if current["card_state"] == "pending":
                    await self._record(action_id, "card_state", "pending", "failed")
                return "card_retry"
            await self._record(action_id, "card_state", current["card_state"], "done")
            return "private_followup" if current["dm_state"] in ("unknown", "failed") else "done"

    async def recover_page(self, *, after=None, limit=100):
        """Process one bounded page; caller advances cursor, then starts a new scan."""
        rows = await asyncio.to_thread(self.ledger.unfinished_deliveries, after=after, limit=limit)
        results = []
        for row in rows:
            results.append((row["action_id"], await self.deliver(row["action_id"])))
        return {"results": results, "next_after": rows[-1]["action_id"] if len(rows) == limit else None}
