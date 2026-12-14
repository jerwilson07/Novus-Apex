import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone
from contributions_review_ledger import ReviewLedger
from contributions_policy import DROPS_CHANNEL_ID

class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"review.sqlite3"
        self.ledger=ReviewLedger(self.path)
        self.ledger.submit("drop:one",10,"drops",datetime(2026,12,14,tzinfo=timezone.utc),
                           {10:50,20:50},"test-policy","fixture:proof")
        self.binding=dict(channel_id=DROPS_CHANNEL_ID,message_id=123,bot_id=456,
                          original_embed={"description":"original proof"},archive_ref="fixture:retained",
                          drop_value_gp=100_000_000)
        self.ledger.bind_message("drop:one",1,**self.binding)

    def decision(self,kind="approve",**kw):
        opts=dict(staff_ids={99},active_recipient_ids={10,20},approved_policy_versions={"test-policy"},
                  bound_message=(DROPS_CHANNEL_ID,123,456),reviewer_name="Reviewer")
        opts.update(kw)
        return self.ledger.decide("drop:one","decision:1",99,kind,1,**opts)

    def test_binding_replay_and_conflict(self):
        self.ledger.bind_message("drop:one",1,**self.binding)
        with self.assertRaises(ValueError):
            self.ledger.bind_message("drop:one",1,**dict(self.binding,message_id=124))
        with self.assertRaises(ValueError):
            self.ledger.bind_message("drop:one",1,**dict(self.binding,drop_value_gp=200_000_000))
        with self.assertRaises(ValueError):
            self.decision(bound_message=(DROPS_CHANNEL_ID,124,456))
        with self.assertRaises(ValueError):
            self.decision(bound_message=None)
        self.assertEqual(self.ledger.totals(10)["points"],0)

    def test_atomic_approval_and_restart(self):
        self.assertEqual(self.decision(),"approved")
        self.ledger=ReviewLedger(self.path)
        job=self.ledger.delivery("decision:1")
        self.assertEqual(job["allocation"],{10:50,20:50})
        self.assertEqual(job["reviewer_name"],"Reviewer")
        self.assertEqual(job["drop_value_gp"],100_000_000)
        self.assertIs(job["fixed_reward"],False)
        self.assertEqual(job["dm_state"],"not_required")
        self.assertEqual(job["card_state"],"pending")
        self.assertEqual(self.decision(),"duplicate")
        self.assertEqual(self.ledger.totals(10)["points"],50)
        self.assertTrue(self.ledger.record_delivery("decision:1","card_state","pending","done"))
        self.assertFalse(self.ledger.record_delivery("decision:1","card_state","pending","done"))

    def test_private_denial_and_delivery_recovery(self):
        self.assertEqual(self.decision("deny",reason="Missing proof"),"denied")
        self.ledger=ReviewLedger(self.path)
        job=self.ledger.delivery("decision:1")
        self.assertEqual(job["reason"],"Missing proof")
        self.assertEqual(job["archive_ref"],"fixture:retained")
        self.assertEqual(self.ledger.totals(10)["points"],0)
        with self.assertRaises(ValueError):
            self.ledger.record_delivery("decision:1","card_state","pending","done")
        self.assertTrue(self.ledger.record_delivery("decision:1","dm_state","pending","sending"))
        self.assertFalse(self.ledger.record_delivery("decision:1","dm_state","pending","sending"))
        self.assertTrue(self.ledger.record_delivery("decision:1","dm_state","sending","unknown"))
        with self.assertRaises(ValueError):
            self.ledger.record_delivery("decision:1","dm_state","unknown","sending")
        self.assertTrue(self.ledger.record_delivery("decision:1","card_state","pending","done"))

    def test_recovery_queue_after_restart_and_completed_approval(self):
        self.assertEqual(self.ledger.unfinished_deliveries(),[])
        self.decision()
        self.ledger=ReviewLedger(self.path)
        page=self.ledger.unfinished_deliveries(limit=1)
        self.assertEqual([r["action_id"] for r in page],["decision:1"])
        self.assertEqual(page[0]["card_state"],"pending")
        self.assertEqual(self.ledger.unfinished_deliveries(after="decision:1"),[])
        self.ledger.record_delivery("decision:1","card_state","pending","done")
        self.assertEqual(self.ledger.unfinished_deliveries(),[])

    def test_recovery_queue_preserves_uncertain_or_failed_private_dm(self):
        self.decision("deny",reason="Missing proof")
        self.ledger.record_delivery("decision:1","dm_state","pending","sending")
        self.ledger=ReviewLedger(self.path)
        self.assertEqual(self.ledger.unfinished_deliveries()[0]["dm_state"],"sending")
        self.ledger.record_delivery("decision:1","dm_state","sending","unknown")
        self.ledger.record_delivery("decision:1","card_state","pending","done")
        self.assertEqual(self.ledger.unfinished_deliveries()[0]["dm_state"],"unknown")
        self.ledger.record_delivery("decision:1","dm_state","unknown","failed")
        self.assertEqual(self.ledger.unfinished_deliveries()[0]["dm_state"],"failed")
        self.assertEqual(self.ledger.totals(10)["points"],0)

    def test_invalid_recovery_page_arguments(self):
        for limit in (0,501,True,1.5):
            with self.assertRaises(ValueError):
                self.ledger.unfinished_deliveries(limit=limit)
        with self.assertRaises(ValueError):
            self.ledger.unfinished_deliveries(after="not a valid cursor")
