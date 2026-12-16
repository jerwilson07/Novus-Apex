import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from test_cp_drop_intake import screenshot,snapshot
from contributions_drop_catalogue import ItemCatalogue
from contributions_drop_intake import ManualIntake
from contributions_drop_intake_review import IntakeReview
from contributions_drop_review_card import IntakeReviewView,render_card,deliver_private_notifications
from contributions_manual_drop import DropDraft
from contributions_drop_roster import RosterSelection
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID
from novus_roles import STAFF_IDS

class ReviewCardTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.intake=ManualIntake(Path(tmp.name)/"intake.sqlite")
        item=ItemCatalogue([{"id":20997,"name":"Twisted bow"}]).resolve("item:20997")
        self.id=self.intake.stage(DropDraft(1,item,99),RosterSelection(1,(2,),1),snapshot(),screenshot("red"))["id"]
        self.review=IntakeReview(self.intake)
        self.binding=dict(channel_id=DROPS_CHANNEL_ID,message_id=44,bot_id=55)
        self.assertTrue(self.review.bind_card(self.id,1,**self.binding))
        self.assertFalse(self.review.bind_card(self.id,1,**self.binding))
        self.message=NS(id=44,channel=NS(id=DROPS_CHANNEL_ID),author=NS(id=55),edit=AsyncMock())
        self.member=NS(id=3,roles=[NS(id=next(iter(STAFF_IDS)))])
        self.i=NS(id=123,guild_id=GUILD_ID,channel_id=DROPS_CHANNEL_ID,user=self.member,
                  guild=NS(fetch_member=AsyncMock(return_value=self.member)),
                  response=NS(defer=AsyncMock(),send_message=AsyncMock(),send_modal=AsyncMock()),
                  followup=NS(send=AsyncMock()),message=self.message)
        self.view=IntakeReviewView(self.review,self.id,1,bot_id=55,message_id=44)

    async def test_public_party_excludes_guests(self):
        evidence=self.review.evidence_revision(self.id)
        fields={f.name:f.value for f in render_card(self.id,evidence).fields}
        self.assertEqual(fields["Novus party size"],"2")
        self.assertEqual(fields["Novus participants"],"<@1>\n<@2>")
        self.assertNotIn("Guests",fields)
        self.assertEqual(evidence["claim"]["party_size"],3)
        self.assertEqual(evidence["claim"]["guest_count"],1)

    async def test_bound_authorized_review(self):
        self.assertTrue(self.view.is_persistent())
        self.assertEqual([b.label for b in self.view.children],["Verify Proof","Deny","Request Proof"])
        with self.assertRaises(ValueError):
            self.review.review(self.id,actor_id=3,staff_ids={3},action_id=124,decision="approve")
        with self.assertRaises(ValueError):
            self.review.bind_card(self.id,1,**(self.binding|{"message_id":45}))
        self.message.id=45
        await self.view.act(self.i,"approve",self.message)
        self.i.response.send_message.assert_awaited_once()
        self.message.id=44
        self.member.roles=[]
        await self.view.act(self.i,"approve",self.message)
        self.assertEqual(self.intake.evidence(self.id)["state"],"pending_attestation")
        self.member.roles=[NS(id=next(iter(STAFF_IDS)))]
        await self.view.act(self.i,"approve",self.message)
        self.assertEqual(self.intake.evidence(self.id)["state"],"ready_for_ledger")
        self.message.edit.assert_awaited_once()
        self.assertIsNone(self.message.edit.await_args.kwargs["view"])
        self.assertIn("CP pending",str(self.message.edit.await_args.kwargs["embed"].to_dict()))
        self.assertTrue(self.view.closed)
        self.assertFalse(self.view.matches(self.i,self.message))

    async def test_proof_reason_stays_private(self):
        await self.view.act(self.i,"request_proof",self.message,"Show roster.")
        self.assertNotIn("Show roster",str(self.message.edit.await_args.kwargs["embed"].to_dict()))
        user=NS(send=AsyncMock())
        bot=NS(fetch_user=AsyncMock(return_value=user))
        await deliver_private_notifications(self.review,bot)
        bot.fetch_user.assert_awaited_once_with(1)
        self.assertIn("Show roster.",user.send.await_args.args[0])
        self.assertEqual(self.review.pending_notifications(),[])
        await deliver_private_notifications(self.review,bot)
        user.send.assert_awaited_once()
