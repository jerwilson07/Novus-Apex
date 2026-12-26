import tempfile
import unittest
from dataclasses import replace
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import Mock

from contributions_dink_archive import DinkImportArchive,queue_attested_observation
from contributions_dink_review import VerifiedDropEvidence
from contributions_evidence_archive import EvidenceArchive
from contributions_review_ledger import ReviewLedger
from dink_feed_ingress import ObservationQueue
from dink_observation_export import read_page
from dink_observation_protocol import ObservationPage,encode,sign,verify,response_fields,MAX_RESPONSE
from test_contributions_manual_drop import snapshot,screenshot


class DinkImportTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.queue=ObservationQueue(self.root/"dink_feed_observations.sqlite3")
        self.archive=EvidenceArchive(self.root/"apex-private.sqlite3")
        self.importer=DinkImportArchive(self.archive,scope_wom_id=1)
        self.event={"type":"LOOT","rsn":"vecs","wom_id":1,"status":"membership_matched_unverified_origin",
                    "account_fingerprint":"private"}
        self.extra={"source":"Chambers of Xeric","items":[{"id":20997,"quantity":1,"priceEach":1}],
                    "party":["vecs","trial","guest"]}

    def record(self,image=True):
        self.queue.record(self.event,self.extra,screenshot().data if image else None,now=1000)

    def load(self,*,stream_id,cursor):
        request={"wom_id":1,"issued_at":1000,"nonce":"a"*64,"stream_id":stream_id,"cursor":cursor}
        value=read_page(self.queue,request,scope_wom_id=1)
        key=b"z"*32
        body=encode(dict(value,nonce=request["nonce"],issued_at=1000))
        document=verify(key,b"response",body,sign(key,b"response",body),MAX_RESPONSE)
        return response_fields(document,request,now=1000)

    def test_durable_observation_and_staff_queue_share_receipt(self):
        self.record()
        page=self.load(stream_id=None,cursor=0)
        result=self.importer.accept(page)
        self.assertEqual(result["status"],"retained")
        self.importer=DinkImportArchive(self.archive,scope_wom_id=1)
        self.assertEqual(self.importer.position()["cursor"],1)
        receipt,images=self.importer.read(result["receipt_key"])
        self.assertEqual(images,(screenshot(),))
        self.assertNotIn("account_fingerprint",receipt.metadata)
        self.assertEqual(self.importer.accept(page)["status"],"already_retained")
        ledger=ReviewLedger(self.root/"ledger.sqlite3")
        evidence=VerifiedDropEvidence("independent-run",1,"Chambers of Xeric",20997,1,
            datetime.fromtimestamp(990,timezone.utc),(("vecs",1),("trial",2),("guest",None)),
            receipt.archive_ref,True,True)
        args=dict(verified_encounter=True,attestor_id=99,staff_ids={99},
            latest_prices={"data":{"20997":{"high":300000000,"low":300000000,"highTime":999,"lowTime":998}}},
            now=1000,launch_at=datetime.fromtimestamp(900,timezone.utc))
        self.assertEqual(queue_attested_observation(self.importer,ledger,receipt.receipt_key,20997,
            replace(evidence,evidence_ref="wrong:proof"),snapshot(),**args)["status"],"needs_review")
        queued=queue_attested_observation(self.importer,ledger,receipt.receipt_key,20997,evidence,snapshot(),**args)
        self.assertEqual(queued["status"],"pending")
        self.assertEqual(queued["awards"],{11:150,12:150})
        self.assertEqual(ledger.totals(11)["points"],0)

    def test_legacy_capture_retained_but_never_enters_automated_drop_queue(self):
        import json,sqlite3
        self.record()
        # Simulate a pre-strict observation (the pilot never rewrites old rows).
        with sqlite3.connect(self.queue.path) as db:
            doc=json.loads(db.execute("SELECT metadata FROM observations").fetchone()[0])
            doc["extra"].pop("loot_capture_version")
            db.execute("UPDATE observations SET metadata=?",(json.dumps(doc),))
        result=self.importer.poll_once(self.load)
        receipt,images=self.importer.read(result["receipt_key"])
        self.assertTrue(images)
        self.assertTrue(receipt.metadata["extra"]["loot_evidence_invalid"])
        ledger=ReviewLedger(self.root/"ledger.sqlite3")
        result=queue_attested_observation(self.importer,ledger,receipt.receipt_key,20997,None,snapshot())
        self.assertEqual(result["status"],"needs_review")
        self.assertEqual(result["awards"],{})
        self.assertEqual(ledger.totals(11)["points"],0)

    def test_receipt_and_cursor_rollback_on_failed_archive_write(self):
        import sqlite3
        self.record()
        with self.archive.transaction() as db:
            db.execute("""CREATE TRIGGER fail_dink_receipt BEFORE INSERT ON dink_observation_receipts
                         BEGIN SELECT RAISE(ABORT, 'fixture'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.importer.poll_once(self.load)
        self.assertEqual(self.importer.position()["cursor"],0)
        with self.archive.transaction() as db:
            for table in ("dink_observation_receipts","evidence_manifests","evidence_blobs"):
                self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0],0)
            db.execute("DROP TRIGGER fail_dink_receipt")
        self.assertEqual(self.importer.poll_once(self.load)["status"],"retained")

    def test_missing_screenshot_is_retained_but_cannot_queue(self):
        self.record(image=False)
        result=self.importer.poll_once(self.load)
        receipt,images=self.importer.read(result["receipt_key"])
        self.assertIsNone(receipt.archive_ref)
        self.assertEqual(images,())
        ledger=ReviewLedger(self.root/"ledger.sqlite3")
        self.assertEqual(queue_attested_observation(self.importer,ledger,receipt.receipt_key,20997,None,snapshot())
                         ["status"],"needs_review")

    def test_gap_or_stream_change_blocks_until_staff_reconciles(self):
        self.record()
        self.importer.poll_once(self.load)
        original=self.importer.position()
        changed=ObservationPage("b"*32,1,1,1,1,"stream_changed")
        self.assertEqual(self.importer.accept(changed)["status"],"blocked")
        importer=DinkImportArchive(self.archive,scope_wom_id=1)
        loader=Mock()
        self.assertEqual(importer.poll_once(loader)["reason"],"stream_changed")
        loader.assert_not_called()
        self.assertEqual(importer.position()["stream_id"],original["stream_id"])
        self.assertEqual(importer.position()["cursor"],1)

    def test_corrupt_screenshot_and_wrong_scope_do_not_advance(self):
        self.record()
        page=self.load(stream_id=None,cursor=0)
        for bad in (replace(page,screenshot=b"not an image"),replace(page,wom_id=2)):
            with self.assertRaises(ValueError):
                self.importer.accept(bad)
        self.assertEqual(self.importer.position()["cursor"],0)
        with self.assertRaises(ValueError):
            DinkImportArchive(self.archive,scope_wom_id=2)
