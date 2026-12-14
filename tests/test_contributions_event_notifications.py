import unittest
import tempfile
from pathlib import Path
from datetime import datetime,timezone
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock,Mock
from contributions_review_ledger import ReviewLedger
from contributions_event_notifications import EventNotificationWorker

class EventNotificationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger=ReviewLedger(Path(tmp.name)/"ledger.sqlite3")
        self.user=Obj(id=10,bot=False,send=AsyncMock())
        self.bot=Obj(is_ready=Mock(return_value=True),fetch_user=AsyncMock(return_value=self.user))
        self.worker=EventNotificationWorker(self.bot,self.ledger)

    def decision(self,key="community:attendance:discord-event:42:10",action="deny",action_id="review:1"):
        self.ledger.submit(key,10,"events",datetime.now(timezone.utc),{10:20},
                           "fixture-policy","event-attestation:fixture",attestor_id=99)
        self.ledger.decide(key,action_id,98,action,1,staff_ids={98},active_recipient_ids={10},
                           approved_policy_versions={"fixture-policy"},reason="Private staff notes")
        return action_id

    async def test_private_notification_is_committed_and_not_repeated(self):
        aid=self.decision()
        self.assertEqual(self.ledger.event_notification(aid)["state"],"pending")
        self.assertEqual(await self.worker.deliver(aid),"sent")
        self.user.send.assert_awaited_once()
        self.assertNotIn("Private staff notes",self.user.send.call_args.args[0])
        restarted=EventNotificationWorker(self.bot,ReviewLedger(self.ledger.path))
        self.assertEqual(await restarted.deliver(aid),"sent")
        self.user.send.assert_awaited_once()

    async def test_ambiguous_delivery_not_retried(self):
        aid=self.decision()
        self.ledger.record_event_notification(aid,"pending","sending")
        self.assertEqual(await self.worker.deliver(aid),"unknown")
        self.assertEqual(await self.worker.deliver(aid),"unknown")
        self.user.send.assert_not_awaited()
        self.assertEqual((await self.worker.recover_page())["results"],[(aid,"unknown")])

    async def test_superseded_correction_and_offline_hold(self):
        key="community:attendance:discord-event:42:10"
        aid=self.decision(key,action="correction")
        self.bot.is_ready.return_value=False
        self.assertEqual(await self.worker.deliver(aid),"pending")
        self.bot.is_ready.return_value=True
        self.ledger.correct_attested_event(key,99,1,staff_ids={99},
            expected_evidence_ref="event-attestation:fixture",new_evidence_ref="event-attestation:replacement")
        self.assertEqual(await self.worker.deliver(aid),"unknown")
        self.user.send.assert_not_awaited()
