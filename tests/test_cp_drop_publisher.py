import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from test_cp_drop_intake import screenshot,snapshot
from contributions_drop_catalogue import ItemCatalogue
from contributions_drop_intake import ManualIntake
from contributions_drop_intake_review import IntakeReview
from contributions_drop_publisher import PublicationQueue,publish_pending,restore_bound
from contributions_manual_drop import DropDraft
from contributions_drop_roster import RosterSelection
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID

class PublisherTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.intake=ManualIntake(Path(tmp.name)/"intake.sqlite")
        item=ItemCatalogue([{"id":20997,"name":"Twisted bow"}]).resolve("item:20997")
        self.id=self.intake.stage(DropDraft(1,item,99),RosterSelection(1,(2,),1),snapshot(),screenshot("red"))["id"]
        self.review=IntakeReview(self.intake)
        self.queue=PublicationQueue(self.review)
        self.message=NS(id=44,channel=NS(id=DROPS_CHANNEL_ID),author=NS(id=55),edit=AsyncMock())
        self.channel=NS(id=DROPS_CHANNEL_ID,guild=NS(id=GUILD_ID),
                        send=AsyncMock(return_value=self.message),fetch_message=AsyncMock(return_value=self.message))
        self.bot=NS(user=NS(id=55))

    async def test_publication_and_restore(self):
        self.assertEqual(self.queue.pending(),[(self.id,1)])
        self.assertEqual(await publish_pending(self.queue,self.channel,55),[(self.id,1,"published")])
        self.assertEqual(self.queue.state(self.id,1),"published")
        self.assertEqual(self.queue.binding(self.id,1),(DROPS_CHANNEL_ID,44,55))
        self.assertNotIn("view",self.channel.send.await_args.kwargs)
        self.assertEqual(len(self.channel.send.await_args.kwargs["files"]),1)
        self.assertEqual(await publish_pending(self.queue,self.channel,55),[])
        self.channel.send.assert_awaited_once()
        self.assertEqual(await restore_bound(PublicationQueue(self.review),self.channel,self.bot),[44])
        self.channel.fetch_message.assert_awaited_once_with(44)

    async def test_uncertain_send_never_reposts(self):
        self.channel.send.side_effect=TimeoutError()
        self.assertEqual(await publish_pending(self.queue,self.channel,55),[(self.id,1,"reconciliation_required")])
        self.assertEqual(self.queue.state(self.id,1),"sending")
        self.assertEqual(await publish_pending(PublicationQueue(self.review),self.channel,55),[])
        self.channel.send.assert_awaited_once()

    async def test_wrong_channel_never_posts(self):
        self.channel.id=123
        with self.assertRaises(ValueError):
            await publish_pending(self.queue,self.channel,55)
        self.channel.send.assert_not_awaited()
