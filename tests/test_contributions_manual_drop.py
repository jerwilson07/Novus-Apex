import io
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from PIL import Image

from contributions_drop_intake import manual_claim
from contributions_dink_review import VerifiedDropEvidence
from contributions_evidence_archive import EvidenceArchive,Screenshot
from contributions_manual_drop import ManualDropArchive,parse_party,queue_attested_receipt
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID
from contributions_review_ledger import ReviewLedger


def screenshot(color="blue"):
    out=io.BytesIO()
    Image.new("RGB",(16,16),color).save(out,"PNG")
    return Screenshot("image/png",out.getvalue())


def snapshot():
    return MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
        "generated_at":1000,"complete":True,"roster":[{"wom_id":1,"rsn":"Vecs"},{"wom_id":2,"rsn":"Trial"}],
        "links":[{"wom_id":1,"discord_id":11,"primary":True},{"wom_id":2,"discord_id":12,"primary":True}],
        "active_discord_ids":[11],"trial_discord_ids":[12],"ineligible_wom_ids":[]},now=1000)


class ManualArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)
        self.snapshot=snapshot()
        self.archive=ManualDropArchive(EvidenceArchive(self.path/"archive.sqlite3"))
        self.claim=manual_claim(self.snapshot,authenticated_discord_id=11,item_id=20997,quantity=1,
                                source="Chambers of Xeric",party=["Vecs","Trial","Guest"],now=1000)

    def test_round_trip_restart_replay_and_immutable_proof(self):
        images=[screenshot(),screenshot("green")]
        receipt=self.archive.retain(123,self.claim,images,received_at=1000)
        self.assertEqual(receipt.receipt_key,"manual-drop:123")
        self.archive=ManualDropArchive(EvidenceArchive(self.path/"archive.sqlite3"))
        recovered,saved=self.archive.read(receipt.receipt_key)
        self.assertEqual(receipt,recovered)
        self.assertEqual(tuple(images),saved)
        self.assertEqual(self.archive.retain(123,self.claim,images,received_at=1000),receipt)
        with self.assertRaises(ValueError):
            self.archive.retain(123,replace(self.claim,quantity=2),images,received_at=1000)
        with self.assertRaises(ValueError):
            self.archive.retain(123,self.claim,[screenshot("red")],received_at=1000)
        self.assertEqual(self.archive.page(),[receipt])
        self.assertEqual(self.archive.page(after=receipt.receipt_key),[])

    def test_receipt_and_archive_commit_together(self):
        import sqlite3
        with self.archive.archive.transaction() as db:
            db.execute("""CREATE TRIGGER abort_receipt BEFORE INSERT ON manual_drop_receipts
                          BEGIN SELECT RAISE(ABORT, 'fixture'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.archive.retain(123,self.claim,[screenshot()],received_at=1000)
        with self.archive.archive.transaction() as db:
            for table in ("manual_drop_receipts","evidence_manifests","evidence_blobs"):
                self.assertEqual(db.execute("SELECT COUNT(*) FROM "+table).fetchone()[0],0)

    def test_decode_validation_rejects_fake_or_duplicate_screenshots(self):
        for images in ([Screenshot("image/png",b"\x89PNG\r\n\x1a\nnot an image")],
                       [screenshot(),screenshot()],[],[screenshot()]*5):
            with self.subTest(images=len(images)),self.assertRaises(ValueError):
                self.archive.retain(123,self.claim,images,received_at=1000)
        self.assertEqual(self.archive.page(),[])

    def test_corrupt_screenshot_or_metadata_never_reads(self):
        receipt=self.archive.retain(123,self.claim,[screenshot()],received_at=1000)
        with self.archive.archive.transaction() as db:
            db.execute("UPDATE evidence_blobs SET data=?",(b"changed",))
        with self.assertRaises(ValueError):
            self.archive.read(receipt.receipt_key)

    def test_staff_attestation_is_required_to_queue_shared_review(self):
        ledger=ReviewLedger(self.path/"ledger.sqlite3")
        receipt=self.archive.retain(123,self.claim,[screenshot()],received_at=1000)
        evidence=VerifiedDropEvidence("independent-event",1,self.claim.source,20997,1,
            datetime.fromtimestamp(990,timezone.utc),(("vecs",1),("trial",2),("guest",None)),
            receipt.archive_ref,True,True)
        args=dict(verified_encounter=True,attestor_id=99,staff_ids={99},
                  latest_prices={"data":{"20997":{"high":300000000,"low":300000000,"highTime":999,"lowTime":998}}},
                  now=1000,launch_at=datetime.fromtimestamp(900,timezone.utc))
        for rejected in (replace(evidence,evidence_ref="other:proof"),replace(evidence,claimed_reward=False)):
            result=queue_attested_receipt(self.archive,ledger,receipt.receipt_key,rejected,self.snapshot,**args)
            self.assertEqual(result["status"],"needs_review")
        with ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],0)
        result=queue_attested_receipt(self.archive,ledger,receipt.receipt_key,evidence,self.snapshot,**args)
        self.assertEqual(result["status"],"pending")
        self.assertEqual(result["awards"],{11:150,12:150})
        self.assertEqual(ledger.totals(11)["points"],0)
        self.assertEqual(queue_attested_receipt(self.archive,ledger,receipt.receipt_key,evidence,self.snapshot,**args),result)

    def test_party_parser_preserves_spaces_and_rejects_duplicates(self):
        self.assertEqual(parse_party("Vecs, Trial Alt\nGuest"),("vecs","trial alt","guest"))
        for text in ("", "vecs, VECS", "vecs, @everyone"):
            with self.assertRaises(ValueError):
                parse_party(text)
