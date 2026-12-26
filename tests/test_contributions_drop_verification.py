import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock, patch

from contributions_dink_archive import DinkImportArchive
from contributions_dink_review import canonical_drop_key
from contributions_drop_intake import manual_claim
from contributions_drop_verification import DropVerification
from contributions_drop_verification_discord import DropVerificationCommands, DropAttestationModal, install_drop_verification
from contributions_evidence_archive import EvidenceArchive
from contributions_review_ledger import ReviewLedger
from contributions_valuation import WikiPriceCache
from contributions_policy import GUILD_ID
from dink_observation_protocol import ObservationPage
from novus_roles import STAFF_IDS
from test_contributions_manual_drop import snapshot,screenshot

EVENT="event-log:fixture-123"
ITEM=20997
NOW=1000
WHEN=datetime.fromtimestamp(990,timezone.utc)
LAUNCH=datetime.fromtimestamp(900,timezone.utc)
PRICES={"data":{"20997":{"high":300000000,"low":300000000,"highTime":999,"lowTime":998}}}


class VerificationTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path=Path(d.name)
        self.archive=EvidenceArchive(path/"proof.sqlite3")
        self.ledger=ReviewLedger(path/"review.sqlite3")
        self.dink=DinkImportArchive(self.archive,scope_wom_id=1)
        self.service=DropVerification(self.ledger,self.archive,dink=self.dink)
        self.claim=manual_claim(snapshot(),authenticated_discord_id=11,item_id=ITEM,quantity=1,
                                source="Chambers of Xeric",party=["Vecs","Trial","Guest"],now=NOW)
        self.manual=self.service.manual.retain(100,self.claim,[screenshot()],received_at=NOW)
        self.args=dict(canonical_event=EVENT,occurred_at=WHEN,party="Vecs, Trial, guest: Guest",
                       source_reference="Independent fixture event record #123",confirmed=True,
                       attestor_id=99,staff_ids={99},snapshot=snapshot(),latest_prices=PRICES,
                       now=NOW,launch_at=LAUNCH)

    def dink_receipt(self,image=True):
        metadata={"type":"LOOT","wom_id":1,"rsn":"vecs","status":"membership_matched_unverified_origin",
                  "extra":{"loot_capture_version":2,"source":"Chambers of Xeric","items":[{"id":ITEM,"quantity":1}],
                           "reported_party":["guest","trial","vecs"]}}
        page=ObservationPage("a"*32,1,0,1,1,"row",1,NOW,metadata,screenshot().data if image else None)
        return self.dink.accept(page)["receipt_key"]

    def attest(self,receipt=None,**overrides):
        return self.service.attest(receipt or self.manual.receipt_key,ITEM,**dict(self.args,**overrides))

    def test_manual_attestation_retains_original_and_canonical_manifest(self):
        self.assertEqual(self.service.page("manual"),(self.manual.receipt_key,))
        detail,images=self.service.inspect(self.manual.receipt_key)
        self.assertEqual(detail.items,((ITEM,1),))
        result=self.attest()
        self.assertEqual(result["status"],"pending")
        self.assertEqual(result["awards"],{11:150,12:150})
        self.assertEqual(self.ledger.totals(11)["points"],0)
        record,proof=self.service.retained(result["event_key"])
        self.assertEqual(proof,images)
        self.assertEqual(record["attestor_id"],99)
        self.assertEqual(record["receipt_archive_ref"],self.manual.archive_ref)
        self.assertTrue(self.archive.verify(result["event_key"],1,record["event_archive_ref"]))
        replay=self.attest(latest_prices=None)
        self.assertEqual(replay["status"],"already_recorded")
        self.assertEqual(replay["awards"],result["awards"])
        self.assertEqual(self.service.item_state(self.manual.receipt_key,ITEM)["state"],"pending")

    def test_ineligible_participants_and_unverified_party_held_without_reservation(self):
        for change in ({"attestor_id":11,"staff_ids":{11}},{"attestor_id":12,"staff_ids":{12}},
                       {"confirmed":False},{"staff_ids":set()},{"party":"Vecs, guest: Trial, guest: Guest"},
                       {"party":"Vecs, Trial, Guest"},{"canonical_event":"manual-drop:100"},
                       {"canonical_event":"not-namespaced"},{"source_reference":"short"},
                       {"occurred_at":datetime.fromtimestamp(NOW+1,timezone.utc)}):
            with self.subTest(change=change), self.assertRaises((PermissionError,ValueError)):
                self.attest(**change)
        held=self.attest(party="Vecs, Trial")
        self.assertEqual(held["status"],"needs_review")
        self.assertEqual(self.attest(latest_prices=None)["status"],"needs_review")
        self.assertIsNone(self.service.retained(canonical_drop_key(EVENT,ITEM)))
        self.assertEqual(self.ledger.totals(11)["points"],0)

    def test_dink_manual_cannot_be_attested_as_another_event(self):
        key=self.dink_receipt()
        self.assertEqual(self.service.page("dink"),(key,))
        result=self.attest(key)
        self.assertEqual(result["status"],"pending")
        with self.assertRaises(ValueError):
            self.attest(canonical_event=EVENT)
        with self.assertRaises(ValueError):
            self.attest(canonical_event="event-log:another-event")
        with self.assertRaises(ValueError):
            self.attest(key,canonical_event="event-log:third-event")
        self.assertEqual(self.ledger.totals(11)["points"],0)
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],1)

    def test_new_screenshot_and_event_id_cannot_duplicate_same_acquisition(self):
        key=self.dink_receipt()
        result=self.attest(key)
        self.assertEqual(result["status"],"pending")
        other=self.service.manual.retain(101,self.claim,[screenshot("red")],received_at=NOW)
        candidate="event-log:independent-id"
        with self.assertRaisesRegex(ValueError,"Possible duplicate acquisition"):
            self.attest(other.receipt_key,canonical_event=candidate)
        self.assertIsNone(self.service.retained(canonical_drop_key(candidate,ITEM)))
        self.assertIsNone(self.service.item_state(other.receipt_key,ITEM))
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],1)
        self.assertEqual(self.attest(key)["status"],"already_recorded")
        # A separately verified event with a distinct acquisition time is not blocked.
        second=self.attest(other.receipt_key,canonical_event=candidate,
                           occurred_at=datetime.fromtimestamp(991,timezone.utc))
        self.assertEqual(second["status"],"pending")
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],2)
        self.assertEqual(self.ledger.totals(11)["points"],0)

    def test_missing_proof_stops_dink_attestation(self):
        key=self.dink_receipt(image=False)
        with self.assertRaises(ValueError):
            self.attest(key)

    def test_recovery_after_preparation_failure(self):
        with patch.object(self.ledger,"submit",side_effect=RuntimeError("fixture interruption")):
            with self.assertRaises(RuntimeError):
                self.attest()
        key=canonical_drop_key(EVENT,ITEM)
        self.assertIsNotNone(self.service.retained(key))
        self.assertEqual(self.service.item_state(self.manual.receipt_key,ITEM)["state"],"prepared")
        self.assertEqual(self.ledger.totals(11)["points"],0)
        self.assertEqual(self.attest()["status"],"pending")

    def test_recovery_reuses_original_quote_after_price_change(self):
        with patch.object(self.ledger,"submit",side_effect=RuntimeError("fixture interruption")):
            with self.assertRaises(RuntimeError):
                self.attest()
        key=canonical_drop_key(EVENT,ITEM)
        record,_=self.service.retained(key)
        self.assertEqual(record["prepared_valuation"]["effective_gp"],300_000_000)
        # A restart with a very different market price must not alter the
        # independently prepared allocation or its original quote timestamps.
        self.service=DropVerification(self.ledger,self.archive,dink=self.dink)
        changed={"data":{str(ITEM):{"high":900_000_000,"low":900_000_000,
                                   "highTime":NOW,"lowTime":NOW}}}
        recovered=self.attest(latest_prices=changed)
        self.assertEqual(recovered["awards"],{11:150,12:150})
        self.assertEqual(self.ledger.drop_valuation(key),record["prepared_valuation"])
        self.assertEqual(self.ledger.totals(11)["points"],0)
        self.assertEqual(self.attest(latest_prices=None)["status"],"already_recorded")

    def test_legacy_partial_prepare_requires_reconciliation(self):
        import hashlib,json
        with patch.object(self.ledger,"submit",side_effect=RuntimeError("fixture interruption")):
            with self.assertRaises(RuntimeError):
                self.attest()
        key=canonical_drop_key(EVENT,ITEM)
        record,_=self.service.retained(key)
        del record["prepared_valuation"]
        raw=json.dumps(record,sort_keys=True,separators=(",",":"),allow_nan=False)
        with self.archive.transaction() as db:
            db.execute("UPDATE drop_staff_attestations SET metadata=?,digest=? WHERE event_key=?",
                       (raw,hashlib.sha256(raw.encode()).hexdigest(),key))
        with self.assertRaisesRegex(ValueError,"Legacy prepared valuation"):
            self.attest()
        self.assertEqual(self.ledger.totals(11)["points"],0)

    def test_archive_transaction_failure_cannot_queue(self):
        import sqlite3
        with self.archive.transaction() as db:
            db.execute("""CREATE TRIGGER fail_attestation BEFORE INSERT ON drop_staff_attestations
                       BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.attest()
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],0)
        with self.archive.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM evidence_manifests").fetchone()[0],1)

    def test_tampered_attestation_blocks_idempotent_retry(self):
        self.attest()
        with self.archive.transaction() as db:
            db.execute("UPDATE drop_staff_attestations SET metadata='{}'")
        with self.assertRaises(ValueError):
            self.attest()


class DiscordVerificationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path=Path(d.name)
        self.archive=EvidenceArchive(path/"proof.sqlite3")
        self.ledger=ReviewLedger(path/"review.sqlite3")
        self.verification=DropVerification(self.ledger,self.archive)
        self.price=WikiPriceCache(None,"test")
        self.price.latest=AsyncMock(return_value=PRICES)
        self.membership=AsyncMock(return_value=snapshot())
        self.commands=DropVerificationCommands(self.verification,self.membership,self.price,
            launch_at=LAUNCH,staff_pilot_ids={99},clock=lambda:NOW)
        self.member=Obj(id=99,bot=False,roles=[Obj(id=next(iter(STAFF_IDS)))])
        self.interaction=Obj(guild_id=GUILD_ID,guild=Obj(id=GUILD_ID,fetch_member=AsyncMock(return_value=self.member)),
            user=Obj(id=99,bot=False),response=Obj(defer=AsyncMock(),send_message=AsyncMock(),send_modal=AsyncMock()),
            followup=Obj(send=AsyncMock()))
        claim=manual_claim(snapshot(),authenticated_discord_id=11,item_id=ITEM,quantity=1,
                            source="Chambers of Xeric",party=["Vecs","Trial","Guest"],now=NOW)
        self.receipt=self.verification.manual.retain(123,claim,[screenshot()],received_at=NOW)

    async def test_private_inspection_and_form(self):
        await self.commands.inspect(self.interaction,receipt=self.receipt.receipt_key)
        self.interaction.response.defer.assert_awaited_with(ephemeral=True,thinking=True)
        kwargs=self.interaction.followup.send.call_args.kwargs
        self.assertTrue(kwargs["ephemeral"])
        self.assertEqual(len(kwargs["files"]),1)
        view=kwargs["view"]
        button=view.children[0]
        await button.callback(self.interaction)
        modal=self.interaction.response.send_modal.call_args.args[0]
        self.assertIsInstance(modal,DropAttestationModal)
        self.assertEqual(len(modal.children),5)
        for f in kwargs["files"]:
            f.close()

    async def test_nonstaff_never_reads_proof(self):
        self.member.roles=[]
        with patch.object(self.verification,"inspect") as inspect:
            await self.commands.inspect(self.interaction,receipt=self.receipt.receipt_key)
            inspect.assert_not_called()
        kwargs=self.interaction.followup.send.call_args.kwargs
        self.assertTrue(kwargs["ephemeral"])
        self.assertNotIn("files",kwargs)

    async def test_modal_submission_rechecks_roles_and_never_awards(self):
        args=dict(actor_id=99,key=self.receipt.receipt_key,item_id=ITEM,event=EVENT,occurred=WHEN.isoformat(),
                  party="Vecs,Trial,guest: Guest",source_ref="Independent fixture record",confirmed=True)
        await self.commands.submit(self.interaction,**args)
        self.assertEqual(self.interaction.guild.fetch_member.await_count,2)
        self.assertEqual(self.ledger.totals(11)["points"],0)
        self.assertIn("Verification retained",self.interaction.followup.send.call_args.args[0])
        await self.commands.inspect(self.interaction,receipt=self.receipt.receipt_key)
        kwargs=self.interaction.followup.send.call_args.kwargs
        self.assertNotIn("view",kwargs)
        for f in kwargs["files"]:
            f.close()
        self.member.roles=[]
        await self.commands.submit(self.interaction,**args)
        self.assertIn("Verification not confirmed",self.interaction.followup.send.call_args.args[0])

    async def test_explicit_install_never_syncs(self):
        tree=Mock()
        cmd=install_drop_verification(tree,self.commands)
        self.assertEqual(cmd.name,"dropreview")
        tree.add_command.assert_called_once()
        tree.sync.assert_not_called()

