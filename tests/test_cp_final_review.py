import discord
import tempfile
import unittest
from pathlib import Path
from datetime import datetime,timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from contributions_review_ledger import ReviewLedger
from contributions_final_review import render_pending,render_approved,deliver_decision,FinalReviewView
from contributions_policy import DROPS_CHANNEL_ID,GUILD_ID
from novus_roles import STAFF_IDS
from test_cp_drop_intake import snapshot
from novus_emojis import emoji_parts

class FinalReviewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger=ReviewLedger(Path(tmp.name)/"ledger.sqlite")
        self.policy="fixture-approved-v1"
        self.message=NS(id=99,channel=NS(id=DROPS_CHANNEL_ID),author=NS(id=77),
                        edit=AsyncMock(),delete=AsyncMock())
        self.user=NS(send=AsyncMock())
        self.bot=NS(user=NS(id=77),fetch_user=AsyncMock(return_value=self.user))
    def stage(self,policy=None):
        policy=policy or self.policy
        self.ledger.submit("drop:fixture",1,"drops",datetime.now(timezone.utc),{1:250,2:250},policy,"archive:fixture",attestor_id=3)
        embed=render_pending("Twisted bow",{"allocation":{1:250,2:250},"drop_value_gp":1_000_000_000})
        self.ledger.bind_message("drop:fixture",1,channel_id=DROPS_CHANNEL_ID,message_id=99,bot_id=77,
            original_embed=embed.to_dict(),archive_ref="archive:fixture",drop_value_gp=1_000_000_000)
        return self.ledger.pending_card(99)
    def decide(self,decision,reason="",actor=4):
        return self.ledger.decide("drop:fixture","discord:100",actor,decision,1,staff_ids={actor},
            active_recipient_ids={1,2},reason=reason,approved_policy_versions={self.policy,"council-draft-test"},
            bound_message=(DROPS_CHANNEL_ID,99,77),reviewer_name="vecs")
    async def test_approval_terminal_card(self):
        card=self.stage()
        view=FinalReviewView(self.ledger,card,None,None)
        self.assertEqual([b.label for b in view.children],["Approve","Deny"])
        self.assertEqual(self.decide("approve"),"approved")
        row=self.ledger.delivery("discord:100")
        embed=render_approved(row)
        self.assertEqual(embed.footer.text,"Approved by @vecs")
        fields={f.name:f.value for f in embed.fields}
        self.assertEqual(fields["CP allocation"],"<@1> • 250 CP\n<@2> • 250 CP")
        self.assertNotIn("Guests",fields)
        self.assertNotIn("Party size",fields)
        self.assertEqual(embed.timestamp,datetime.fromisoformat(row["occurred_at"]))
        self.assertFalse(any(field.name=="Status" for field in embed.fields))
        self.assertEqual(embed.footer.icon_url,f"https://cdn.discordapp.com/emojis/{emoji_parts('neoncheck')[1]}.gif")
        self.assertTrue(await deliver_decision(self.ledger,self.bot,"discord:100",message=self.message))
        self.assertIsNone(self.message.edit.await_args.kwargs["view"])
        self.assertEqual(self.message.edit.await_args.kwargs["embed"].footer.text,"Approved by @vecs")
        self.assertTrue(await deliver_decision(self.ledger,self.bot,"discord:100",message=self.message))
        self.message.edit.assert_awaited_once()
        self.assertIsNone(self.ledger.pending_card(99))
        self.user.send.assert_not_awaited()
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT SUM(points) FROM reviewed_points").fetchone()[0],500)
    async def test_denial_private_and_remove(self):
        self.stage()
        self.assertEqual(self.decide("deny","Missing proof"),"denied")
        self.assertTrue(await deliver_decision(self.ledger,self.bot,"discord:100",message=self.message))
        self.assertIn("Missing proof",self.user.send.await_args.args[0])
        self.message.delete.assert_awaited_once()
        self.message.edit.assert_not_awaited()
        self.assertTrue(await deliver_decision(self.ledger,self.bot,"discord:100",message=self.message))
        self.user.send.assert_awaited_once()
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)
    async def test_draft_and_self_approval_blocked(self):
        self.stage("council-draft-test")
        with self.assertRaises(PermissionError):
            self.decide("approve",actor=3)
        with self.assertRaises(ValueError):
            self.decide("approve")
        self.assertIsNotNone(self.ledger.pending_card(99))
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)

    async def test_unknown_channel_is_not_confirmed_deletion(self):
        self.stage()
        self.decide("deny","Missing proof")
        response=NS(status=404,reason="Not Found")
        self.message.delete.side_effect=discord.NotFound(response,{"code":10003,"message":"Unknown Channel"})
        self.assertFalse(await deliver_decision(self.ledger,self.bot,"discord:100",message=self.message))
        self.assertNotEqual(self.ledger.delivery("discord:100")["card_state"],"done")
        self.message.delete.side_effect=discord.NotFound(response,{"code":10008,"message":"Unknown Message"})
        self.assertTrue(await deliver_decision(self.ledger,self.bot,"discord:100",message=self.message))
        self.assertEqual(self.ledger.delivery("discord:100")["card_state"],"done")
        self.user.send.assert_awaited_once()

    async def test_webhook_card_cannot_be_removed(self):
        self.stage()
        self.decide("deny","Missing proof")
        self.message.webhook_id=123
        self.assertFalse(await deliver_decision(self.ledger,self.bot,"discord:100",message=self.message))
        self.message.delete.assert_not_awaited()
        self.assertNotEqual(self.ledger.delivery("discord:100")["card_state"],"done")

    async def test_demoted_staff_cannot_approve_after_policy_lookup(self):
        card=self.stage()
        member=NS(id=4,name="reviewer",bot=False,roles=[NS(id=next(iter(STAFF_IDS)))])
        demoted=NS(id=4,name="reviewer",bot=False,roles=[])
        guild=NS(fetch_member=AsyncMock(side_effect=[member,demoted]))
        interaction=NS(id=200,guild_id=GUILD_ID,channel_id=DROPS_CHANNEL_ID,
            guild=guild,user=member,client=self.bot,
            response=NS(defer=AsyncMock(),send_message=AsyncMock()),followup=NS(send=AsyncMock()))
        view=FinalReviewView(self.ledger,card,AsyncMock(return_value=snapshot()),
                             AsyncMock(return_value={self.policy}))
        await view.act(interaction,"approve",self.message)
        self.assertEqual(guild.fetch_member.await_count,2)
        self.assertIsNotNone(self.ledger.pending_card(99))
        self.message.edit.assert_not_awaited()
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)
