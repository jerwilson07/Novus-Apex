import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock,Mock
from test_cp_dink_bridge import DinkBridgeTests
from test_cp_drop_intake import screenshot
from contributions_drop_catalogue import ItemCatalogue
from contributions_dink_publication import DinkPublication,publish_pending
from contributions_review_recovery import restore_final_cards
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID

class DinkPublicationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fixture=DinkBridgeTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.ledger=self.fixture.ledger
        self.key=self.fixture.stage()["event_key"]
        self.queue=DinkPublication(self.ledger)
        self.catalogue=ItemCatalogue([{"id":20997,"name":"Twisted bow"}])
        self.message=NS(id=99,channel=NS(id=DROPS_CHANNEL_ID),author=NS(id=55),edit=AsyncMock())
        self.channel=NS(id=DROPS_CHANNEL_ID,guild=NS(id=GUILD_ID),
            send=AsyncMock(return_value=self.message),fetch_message=AsyncMock(return_value=self.message))
        self.bot=NS(user=NS(id=55),add_view=Mock())
        self.providers=dict(snapshot_provider=None,policy_provider=None)
    async def publish(self):
        return await publish_pending(self.queue,self.channel,self.bot,self.catalogue,**self.providers)
    async def test_single_public_card_and_restart(self):
        self.assertEqual(await self.publish(),[(self.key,1,"published")])
        self.assertEqual(await self.publish(),[])
        self.channel.send.assert_awaited_once()
        embed=self.channel.send.await_args.kwargs["embed"]
        self.assertEqual(embed.colour.value,0xD2AA7A)
        self.assertEqual(embed.image.url,"attachment://proof.png")
        self.assertEqual({f.name:f.value for f in embed.fields}["CP allocation"],"<@1> • 100 CP\n<@2> • 100 CP")
        self.assertNotIn("view",self.channel.send.await_args.kwargs)
        self.assertEqual(self.ledger.pending_card(99)["allocation"],{1:100,2:100})
        result=await restore_final_cards(self.ledger,self.channel,self.bot,**self.providers,limit=1)
        self.assertEqual(result,{"restored":[99],"unresolved":[]})
        self.assertEqual(self.bot.add_view.call_args.kwargs["message_id"],99)
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)
    async def test_uncertain_send_is_not_repeated(self):
        self.channel.send.side_effect=TimeoutError()
        self.assertEqual(await self.publish(),[(self.key,1,"reconciliation_required")])
        self.queue=DinkPublication(self.ledger)
        self.assertEqual(await self.publish(),[])
        self.channel.send.assert_awaited_once()

    async def test_corrupted_archived_proof_cannot_publish_or_replay(self):
        with self.ledger.transaction() as db:
            db.execute("UPDATE dink_review_archive SET screenshot=? WHERE record_id=1",
                       (screenshot("green"),))
        with self.assertRaises(ValueError):
            self.queue.proposal(self.key,1)
        self.assertEqual(await self.publish(),[(self.key,1,"reconciliation_required")])
        self.channel.send.assert_not_awaited()
        with self.assertRaises(ValueError):
            self.fixture.stage(quote=None)
        self.assertIsNone(self.ledger.pending_card(99))

    async def test_draft_dink_review_cannot_award_points(self):
        self.assertEqual(await self.publish(),[(self.key,1,"published")])
        card=self.ledger.pending_card(99)
        with self.assertRaises(ValueError):
            self.ledger.decide(self.key,"discord:101",4,"approve",1,
                staff_ids={4},active_recipient_ids={1,2},
                approved_policy_versions={card["policy_version"]},
                bound_message=(DROPS_CHANNEL_ID,99,55),reviewer_name="reviewer")
        self.assertIsNotNone(self.ledger.pending_card(99))
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)
