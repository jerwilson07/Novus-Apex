import asyncio
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock
from contributions_policy import DROPS_CHANNEL_ID
from contributions_review_ledger import ReviewLedger
from contributions_review_delivery import ReviewDeliveryWorker
from contributions_evidence_archive import EvidenceArchive, Screenshot

class WorkerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "review.sqlite3"
        self.ledger = ReviewLedger(self.path)
        self.archive = EvidenceArchive(Path(tmp.name) / "proof.sqlite3")
        self.approve = AsyncMock(return_value=True)
        self.dm = AsyncMock(return_value="dm_sent")
        self.remove = AsyncMock(return_value=True)

    def worker(self):
        return ReviewDeliveryWorker(self.ledger, archive=self.archive, approve_card=self.approve,
                                    deny_dm=self.dm, remove_denied_card=self.remove)

    def commit(self, kind, suffix="1"):
        key = "drop:" + suffix
        action = "action:" + suffix
        self.ledger.submit(key, 10, "drops", datetime(2026,12,14,tzinfo=timezone.utc),
                           {10:50,20:50}, "test-policy", "fixture:proof")
        ref = self.archive.retain(key,1,[Screenshot("image/png",b"\x89PNG\r\n\x1a\nproof")])
        self.ledger.bind_message(key,1,channel_id=DROPS_CHANNEL_ID,
                                 message_id=100+int(suffix),bot_id=456,
                                 original_embed={"description":"proof"},
                                 archive_ref=ref)
        self.ledger.decide(key,action,99,kind,1,staff_ids={99},
                           active_recipient_ids={10,20},approved_policy_versions={"test-policy"},
                           bound_message=(DROPS_CHANNEL_ID,100+int(suffix),456),
                           reviewer_name="Reviewer",reason="Missing proof" if kind=="deny" else "")
        return action

    async def test_approval_recovers_card_without_new_award(self):
        action = self.commit("approve")
        self.approve.side_effect = [RuntimeError("temporary"),True]
        self.assertEqual(await self.worker().deliver(action),"card_retry")
        self.ledger = ReviewLedger(self.path)
        worker = self.worker()
        self.assertEqual(await worker.deliver(action),"done")
        self.assertEqual(await worker.deliver(action),"done")
        self.assertEqual(self.approve.await_count,2)
        self.assertEqual(self.ledger.totals(10)["points"],50)
        self.dm.assert_not_awaited()
        self.remove.assert_not_awaited()

    async def test_denial_dm_is_durable_before_card_removal(self):
        action = self.commit("deny")
        async def check_dm(job):
            self.assertEqual(self.ledger.delivery(action)["dm_state"],"sending")
            self.assertEqual(job["submitter"],10)
            self.assertEqual(job["reason"],"Missing proof")
            return "dm_sent"
        async def check_remove(job):
            self.assertEqual(job["dm_state"],"sent")
            self.assertTrue(self.archive.verify(job["event_key"],job["revision"],job["archive_ref"]))
            return True
        self.dm.side_effect = check_dm
        self.remove.side_effect = check_remove
        worker = self.worker()
        self.assertEqual(await worker.deliver(action),"done")
        self.assertEqual(await worker.deliver(action),"done")
        self.dm.assert_awaited_once()
        self.remove.assert_awaited_once()
        self.assertEqual(self.ledger.totals(10)["points"],0)

    async def test_uncertain_dm_after_restart_not_resent(self):
        action = self.commit("deny")
        self.ledger.record_delivery(action,"dm_state","pending","sending")
        self.ledger = ReviewLedger(self.path)
        self.assertEqual(await self.worker().deliver(action),"private_followup")
        self.dm.assert_not_awaited()
        self.remove.assert_awaited_once()
        self.assertEqual(self.ledger.delivery(action)["dm_state"],"unknown")

    async def test_failed_dm_kept_private_and_card_retry(self):
        action = self.commit("deny")
        self.dm.return_value = "dm_failed"
        self.remove.side_effect = [False,True]
        worker = self.worker()
        self.assertEqual(await worker.deliver(action),"card_retry")
        self.assertEqual(await worker.deliver(action),"private_followup")
        self.dm.assert_awaited_once()
        self.assertEqual(self.ledger.unfinished_deliveries()[0]["dm_state"],"failed")
        self.approve.assert_not_awaited()

    async def test_serialized_concurrent_delivery_and_page_cursor(self):
        a = self.commit("approve","1")
        b = self.commit("deny","2")
        worker = self.worker()
        page = await worker.recover_page(limit=1)
        self.assertEqual(page,{"results":[(a,"done")],"next_after":a})
        self.assertEqual(await asyncio.gather(worker.deliver(b),worker.deliver(b)),["done","done"])
        self.dm.assert_awaited_once()
        self.remove.assert_awaited_once()
        self.assertEqual(await worker.recover_page(after=a),{"results":[],"next_after":None})

    async def test_reversed_approval_not_rendered(self):
        action = self.commit("approve")
        self.ledger.decide("drop:1","reverse:1",98,"reverse",1,
                           staff_ids={98},active_recipient_ids={10,20},reason="Audit correction")
        self.assertEqual(await self.worker().deliver(action),"hold_state_changed")
        self.approve.assert_not_awaited()
        self.assertEqual(self.ledger.totals(10)["points"],0)

    async def test_missing_evidence_blocks_public_removal_and_dm(self):
        import sqlite3
        action = self.commit("deny")
        with sqlite3.connect(self.archive.path) as db:
            db.execute("DELETE FROM evidence_blobs")
        self.assertEqual(await self.worker().deliver(action),"hold_evidence")
        self.dm.assert_not_awaited()
        self.remove.assert_not_awaited()
        self.assertEqual(self.ledger.delivery(action)["card_state"],"pending")
