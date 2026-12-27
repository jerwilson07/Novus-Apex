import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock, patch

import discord

from contributions_drop_publication import DropCardPublisher, cards, drop_card_plan, expected_components, ACTIVE_IDS
from contributions_drop_verification import DropVerification
from contributions_drop_verification_discord import DropVerificationCommands
from contributions_drop_intake import manual_claim
from contributions_evidence_archive import EvidenceArchive
from contributions_policy import GUILD_ID, DROPS_CHANNEL_ID
from contributions_review_controller import ReviewController
from contributions_review_delivery import ReviewDeliveryWorker
from contributions_review_ledger import ReviewLedger
from contributions_valuation import WikiPriceCache
from novus_roles import STAFF_IDS
from test_contributions_drop_verification import EVENT,ITEM,NOW,WHEN,LAUNCH,PRICES
from test_contributions_manual_drop import snapshot,screenshot

APPROVED="fixture-policy-v1"
BOT=456


class FakeMessage:
    def __init__(self,channel,kwargs,mid):
        self.id=mid
        self.channel=channel
        self.guild=channel.guild
        self.author=Obj(id=BOT,bot=True)
        self.webhook_id=None
        self.content=""
        self.embeds=[kwargs["embed"].copy()]
        self.components=[Obj(children=list(kwargs["view"].children))]
        self.attachments=[]
        for f in kwargs["files"]:
            data=f.fp.read()
            self.attachments.append(Obj(filename=f.filename,size=len(data),
                url="https://cdn.discordapp.com/attachments/1/2/"+f.filename,read=AsyncMock(return_value=data)))
        self.edit=AsyncMock(side_effect=self._edit)

    async def _edit(self,**kwargs):
        self.components=[Obj(children=list(kwargs["view"].children))]
        return self


class FakeChannel:
    def __init__(self):
        self.id=DROPS_CHANNEL_ID
        self.guild=Obj(id=GUILD_ID)
        self.messages=[]
        self.send=AsyncMock(side_effect=self._send)
        self.fetch_message=AsyncMock(side_effect=self._fetch)

    async def _send(self,**kwargs):
        message=FakeMessage(self,kwargs,123+len(self.messages))
        self.messages.append(message)
        return message

    async def _fetch(self,mid):
        return next(m for m in self.messages if m.id==mid)

    async def history(self,*,limit):
        for m in reversed(self.messages[-limit:]):
            yield m


class PublicationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.archive=EvidenceArchive(root/"proof.sqlite3")
        self.ledger=ReviewLedger(root/"review.sqlite3")
        self.verification=DropVerification(self.ledger,self.archive)
        self.claim=manual_claim(snapshot(),authenticated_discord_id=11,item_id=ITEM,quantity=1,
                               source="Chambers of Xeric",party=["Vecs","Trial","Guest"],now=NOW)
        self.receipt=self.verification.manual.retain(123,self.claim,[screenshot()],received_at=NOW)
        result=self.verification.attest(self.receipt.receipt_key,ITEM,canonical_event=EVENT,
            occurred_at=WHEN,party="Vecs,Trial,guest: Guest",source_reference="Independent fixture record",
            confirmed=True,attestor_id=99,staff_ids={99},snapshot=snapshot(),latest_prices=PRICES,now=NOW,launch_at=LAUNCH)
        self.key=result["event_key"]
        self.channel=FakeChannel()
        self.bot=Obj(user=Obj(id=BOT),is_ready=Mock(return_value=True),fetch_channel=AsyncMock(return_value=self.channel),add_view=Mock())
        self.worker=ReviewDeliveryWorker(self.ledger,archive=self.archive,approve_card=AsyncMock(),
                                         deny_dm=AsyncMock(),remove_denied_card=AsyncMock())
        self.controller=ReviewController(self.bot,self.ledger,self.worker,
            load_membership=AsyncMock(return_value=snapshot()),approved_policy_versions={APPROVED})
        self.publisher=DropCardPublisher(self.verification,self.controller,clock=lambda:NOW)
        self.authorize=AsyncMock()

    def approve_policy_fixture(self):
        """Test-only simulate a future approved non-draft policy and its valuation record."""
        record=self.ledger.drop_valuation(self.key)
        record["policy_version"]=APPROVED
        raw=json.dumps(record,sort_keys=True,separators=(",",":"),allow_nan=False)
        with self.ledger.transaction() as db:
            db.execute("UPDATE reviewed_proposals SET policy_version=? WHERE event_key=?",(APPROVED,self.key))
            db.execute("UPDATE reviewed_drop_valuations SET digest=?,record_json=? WHERE event_key=?",
                       (hashlib.sha256(raw.encode()).hexdigest(),raw,self.key))

    async def publish(self,include=False):
        return await self.publisher.publish(self.key,include_proof=include,authorize=self.authorize)

    async def test_draft_private_card_only_no_posts(self):
        plan,_=drop_card_plan(self.verification,self.key,bot_id=BOT,include_proof=False)
        card=cards(plan)
        self.assertEqual(card.title,"Loot Drop")
        self.assertIn("Twisted bow",card.description)
        self.assertIn("300,000,000 gp (200 NP)",card.description)
        self.assertIn("100 NP each",card.description)
        self.assertIn("<@11> <@12>",card.description)
        self.assertNotIn("guest",card.description.lower())
        self.assertEqual(card.colour.value,0x00A8E1)
        with self.assertRaises(ValueError):
            await self.publish()
        self.channel.send.assert_not_awaited()
        self.assertIsNone(self.publisher.journal.get(self.key))

    async def test_stale_guest_excluded_receipt_is_held_not_rewritten(self):
        self.approve_policy_fixture()
        # Simulate retained pre-policy arithmetic even with a matching checksum
        # and approved policy version. The immutable original remains intact.
        record=self.ledger.drop_valuation(self.key)
        record["awards"]=[[11,150],[12,150]]
        raw=json.dumps(record,sort_keys=True,separators=(",",":"),allow_nan=False)
        with self.ledger.transaction() as db:
            db.execute("UPDATE reviewed_proposals SET allocation=? WHERE event_key=?",
                       (json.dumps(record["awards"],separators=(",",":")),self.key))
            db.execute("UPDATE reviewed_drop_valuations SET digest=?,record_json=? WHERE event_key=?",
                       (hashlib.sha256(raw.encode()).hexdigest(),raw,self.key))
        with self.assertRaisesRegex(ValueError,"requires reconciliation"):
            drop_card_plan(self.verification,self.key,bot_id=BOT,include_proof=False)
        with self.assertRaisesRegex(ValueError,"requires reconciliation"):
            self.ledger.decide(self.key,"test:stale:approval",101,"approve",1,
                staff_ids={101},active_recipient_ids={11,12},approved_policy_versions={APPROVED})
        self.assertEqual(self.ledger.totals(11)["points"],0)
        self.assertEqual(self.ledger.drop_valuation(self.key),record)
        self.channel.send.assert_not_awaited()

    async def test_approved_policy_fixture_binds_then_enables_and_no_points(self):
        self.approve_policy_fixture()
        result=await self.publish()
        self.assertEqual(result,{"status":"published","message_id":123})
        message=self.channel.messages[0]
        self.assertEqual(len(message.attachments),0)
        self.assertEqual(self.publisher.journal.get(self.key)["state"],"ready")
        self.assertEqual(self.ledger.pending_card(123)["event_key"],self.key)
        self.assertEqual(self.ledger.totals(11)["points"],0)
        self.assertEqual([b.custom_id for b in message.components[0].children],list(ACTIVE_IDS))
        self.assertTrue(all(not b.disabled for b in message.components[0].children))
        self.assertEqual((await self.publish())["status"],"already_published")
        self.channel.send.assert_awaited_once()
        args=self.channel.send.await_args.kwargs
        self.assertTrue(all(b.disabled for b in args["view"].children))
        self.assertEqual(args["allowed_mentions"].to_dict(),{"parse":[]})

    async def test_explicit_proof_option_preserves_bytes(self):
        self.approve_policy_fixture()
        await self.publish(True)
        msg=self.channel.messages[0]
        self.assertEqual(len(msg.attachments),1)
        self.assertEqual(await msg.attachments[0].read(),screenshot().data)
        with self.assertRaises(ValueError):
            await self.publish(False)
        self.channel.send.assert_awaited_once()

    async def test_send_timeout_after_accept_recovers_one_post(self):
        self.approve_policy_fixture()
        async def accept_then_timeout(**kwargs):
            await self.channel._send(**kwargs)
            raise TimeoutError("ambiguous")
        self.channel.send.side_effect=accept_then_timeout
        with self.assertRaises(TimeoutError):
            await self.publish()
        self.assertEqual(self.publisher.journal.get(self.key)["state"],"sending")
        self.assertEqual((await self.publish())["status"],"published")
        self.channel.send.assert_awaited_once()

    async def test_send_timeout_before_accept_never_resends(self):
        self.approve_policy_fixture()
        self.channel.send.side_effect=TimeoutError("ambiguous")
        with self.assertRaises(TimeoutError):
            await self.publish()
        with self.assertRaises(ValueError):
            await self.publish()
        self.channel.send.assert_awaited_once()
        self.assertIsNone(self.ledger.pending_card(123))

    async def test_edit_timeout_after_activation_recovers_bound_message(self):
        self.approve_policy_fixture()
        async def send(**kwargs):
            msg=await self.channel._send(**kwargs)
            async def edit_timeout(**kw):
                await msg._edit(**kw)
                raise TimeoutError("ambiguous edit")
            msg.edit.side_effect=edit_timeout
            return msg
        self.channel.send.side_effect=send
        with self.assertRaises(TimeoutError):
            await self.publish()
        self.assertEqual(self.publisher.journal.get(self.key)["state"],"bound")
        self.assertIsNotNone(self.ledger.pending_card(123))
        self.assertEqual((await self.publish())["status"],"published")
        self.channel.send.assert_awaited_once()
        self.channel.messages[0].edit.assert_awaited_once()

    async def test_wrong_message_or_corrupted_proof_cannot_bind(self):
        self.approve_policy_fixture()
        async def bad(**kwargs):
            msg=await self.channel._send(**kwargs)
            msg.attachments[0].read.return_value=b"changed"
            return msg
        self.channel.send.side_effect=bad
        with self.assertRaises(ValueError):
            await self.publish(True)
        self.assertIsNone(self.ledger.pending_card(123))
        self.assertEqual(self.publisher.journal.get(self.key)["state"],"sending")
        with self.assertRaises(ValueError):
            await self.publish(True)
        self.channel.send.assert_awaited_once()

    async def test_revoked_staff_or_stale_membership_no_send(self):
        self.approve_policy_fixture()
        self.authorize.side_effect=PermissionError("staff revoked")
        with self.assertRaises(PermissionError):
            await self.publish()
        self.authorize.side_effect=None
        self.publisher.clock=lambda:NOW+1000
        with self.assertRaises(ValueError):
            await self.publish()
        self.channel.send.assert_not_awaited()

    async def test_private_preview_can_only_show_draft_without_public_buttons(self):
        price=WikiPriceCache(None,"test")
        service=DropVerificationCommands(self.verification,self.controller.load_membership,price,
            launch_at=LAUNCH,staff_pilot_ids={99},clock=lambda:NOW,publisher=self.publisher)
        staff=Obj(id=99,bot=False,roles=[Obj(id=next(iter(STAFF_IDS)))])
        interaction=Obj(guild_id=GUILD_ID,guild=Obj(id=GUILD_ID,fetch_member=AsyncMock(return_value=staff)),
                        user=staff,response=Obj(defer=AsyncMock()),followup=Obj(send=AsyncMock()))
        await service.preview_card(interaction,99,self.key)
        kwargs=interaction.followup.send.call_args.kwargs
        self.assertTrue(kwargs["ephemeral"])
        self.assertEqual(kwargs["embed"].footer.text,"Draft preview · no NP awarded")
        self.assertNotIn("view",kwargs)
        self.approve_policy_fixture()
        await service.preview_card(interaction,99,self.key)
        kwargs=interaction.followup.send.call_args.kwargs
        self.assertEqual([b.label for b in kwargs["view"].children],["Publish card","Publish with proof"])
        self.channel.send.assert_not_awaited()

    async def test_existing_approval_controller_can_review_exact_bound_message(self):
        self.approve_policy_fixture()
        await self.publish()
        msg=self.channel.messages[0]
        actor=Obj(id=101,bot=False,display_name="Reviewer",roles=[Obj(id=next(iter(STAFF_IDS)))])
        guild=Obj(id=GUILD_ID,fetch_member=AsyncMock(return_value=actor))
        interaction=Obj(id=555,message=msg,channel_id=DROPS_CHANNEL_ID,guild=guild,user=actor)
        with patch("contributions_review_controller.time.time",return_value=NOW):
            _,state=await self.controller._commit(interaction,"approve","")
        self.assertEqual(state,"approved")
        self.assertEqual(self.ledger.totals(11)["points"],100)

    async def test_dink_and_manual_use_identical_visible_card(self):
        from contributions_dink_archive import DinkImportArchive
        from dink_observation_protocol import ObservationPage
        with tempfile.TemporaryDirectory() as tmp:
            archive=EvidenceArchive(Path(tmp)/"proof.sqlite3")
            ledger=ReviewLedger(Path(tmp)/"review.sqlite3")
            dink=DinkImportArchive(archive,scope_wom_id=1)
            metadata={"type":"LOOT","wom_id":1,"rsn":"vecs","status":"membership_matched_unverified_origin",
                      "extra":{"loot_capture_version":2,"source":"Chambers of Xeric","items":[{"id":ITEM,"quantity":1}],
                               "reported_party":["guest","trial","vecs"]}}
            page=ObservationPage("a"*32,1,0,1,1,"row",1,NOW,metadata,screenshot().data)
            receipt=dink.accept(page)["receipt_key"]
            verification=DropVerification(ledger,archive,dink=dink)
            result=verification.attest(receipt,ITEM,canonical_event=EVENT,occurred_at=WHEN,
                party="Vecs,Trial,guest: Guest",source_reference="Independent fixture record",
                confirmed=True,attestor_id=99,staff_ids={99},snapshot=snapshot(),latest_prices=PRICES,
                now=NOW,launch_at=LAUNCH)
            manual_plan,_=drop_card_plan(self.verification,self.key,bot_id=BOT,include_proof=False)
            dink_plan,_=drop_card_plan(verification,result["event_key"],bot_id=BOT,include_proof=False)
            self.assertEqual(cards(manual_plan).to_dict(),cards(dink_plan).to_dict())

    async def test_final_approval_holds_changed_account_owner_or_card(self):
        from contributions_membership import MembershipSnapshot
        self.approve_policy_fixture()
        await self.publish()
        msg=self.channel.messages[0]
        actor=Obj(id=101,bot=False,display_name="Reviewer",roles=[Obj(id=next(iter(STAFF_IDS)))])
        interaction=Obj(id=555,message=msg,channel_id=DROPS_CHANNEL_ID,user=actor,
                        guild=Obj(id=GUILD_ID,fetch_member=AsyncMock(return_value=actor)))
        swapped=MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":NOW,"complete":True,"roster":[{"wom_id":1,"rsn":"Vecs"},{"wom_id":2,"rsn":"Trial"}],
            "links":[{"wom_id":1,"discord_id":12,"primary":True},{"wom_id":2,"discord_id":11,"primary":True}],
            "active_discord_ids":[11],"trial_discord_ids":[12],"ineligible_wom_ids":[]},now=NOW)
        self.controller.load_membership.return_value=swapped
        with patch("contributions_review_controller.time.time",return_value=NOW):
            with self.assertRaises(ValueError):
                await self.controller._commit(interaction,"approve","")
        self.controller.load_membership.return_value=snapshot()
        msg.embeds[0].description="Changed visible allocation"
        with patch("contributions_review_controller.time.time",return_value=NOW):
            with self.assertRaises(ValueError):
                await self.controller._commit(interaction,"approve","")
        self.assertEqual(self.ledger.totals(11)["points"],0)


    async def test_final_approval_holds_changed_embed_fields_and_author(self):
        self.approve_policy_fixture()
        await self.publish()
        msg=self.channel.messages[0]
        actor=Obj(id=101,bot=False,display_name="Reviewer",roles=[Obj(id=next(iter(STAFF_IDS)))])
        interaction=Obj(id=556,message=msg,channel_id=DROPS_CHANNEL_ID,user=actor,
                        guild=Obj(id=GUILD_ID,fetch_member=AsyncMock(return_value=actor)))
        original=msg.embeds[0].copy()
        with patch("contributions_review_controller.time.time",return_value=NOW):
            for altered in (original.copy().add_field(name="Bonus CP",value="250 CP"),
                            original.copy().set_author(name="Different recipient"),
                            original.copy().set_thumbnail(url="https://example.org/unverified.png")):
                msg.embeds=[altered]
                with self.assertRaisesRegex(ValueError,"Displayed review card"):
                    await self.controller._commit(interaction,"approve","")
                self.assertEqual(self.ledger.totals(11)["points"],0)
            msg.embeds=[original]
            _,state=await self.controller._commit(interaction,"approve","")
        self.assertEqual(state,"approved")
        self.assertEqual(self.ledger.totals(11)["points"],100)
        self.assertEqual(self.ledger.totals(12)["points"],100)

    async def test_verified_published_drop_denial_never_awards(self):
        self.approve_policy_fixture()
        await self.publish()
        actor=Obj(id=101,bot=False,display_name="Reviewer",roles=[Obj(id=next(iter(STAFF_IDS)))])
        interaction=Obj(id=557,message=self.channel.messages[0],channel_id=DROPS_CHANNEL_ID,user=actor,
                        guild=Obj(id=GUILD_ID,fetch_member=AsyncMock(return_value=actor)))
        action,state=await self.controller._commit(interaction,"deny","Proof unclear")
        self.assertEqual(state,"denied")
        self.assertEqual(self.ledger.totals(11)["points"],0)
        self.assertEqual(self.ledger.totals(12)["points"],0)
        self.assertEqual(self.ledger.delivery(action)["kind"],"deny")
        self.assertIsNone(self.ledger.pending_card(123))
        with self.assertRaises(ValueError):
            await self.controller._commit(interaction,"approve","")
