import hashlib
import json
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from test_dink_receipt_readback import NOW,png,snapshot
from dink_receipt_hold import archive_path,hold_config,preserve_receipt,read_archive
from dink_pilot_runtime import build

ITEM=31109
RECEIVED=NOW-60

class HoldTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.token=self.root/"dink_feed_tokens.sqlite3"
        self.obs=self.root/"dink_feed_observations.sqlite3"
        with sqlite3.connect(self.token) as db:
            db.execute("CREATE TABLE tokens(wom_id INTEGER PRIMARY KEY,digest TEXT)")
            db.execute("INSERT INTO tokens VALUES(11,'PRIVATE_TOKEN_DIGEST')")
        with sqlite3.connect(self.obs) as db:
            db.execute("""CREATE TABLE observations(id INTEGER PRIMARY KEY,fingerprint TEXT,received INTEGER,
                metadata TEXT,screenshot BLOB,status TEXT)""")
        self.image=png()

    def add(self,*,wid=11,item=ITEM,received=RECEIVED,image=None,kind="LOOT",price=37148772):
        data={"wom_id":wid,"type":kind,"status":"membership_matched_unverified_origin",
              "rsn":"PRIVATE_RSN","account_fingerprint":"PRIVATE_HASH","extra":{"source":"PRIVATE_SOURCE",
              "items":[{"id":item,"quantity":1,"reported_price":price,"name":"PRIVATE_NAME"}]}}
        with sqlite3.connect(self.obs) as db:
            db.execute("INSERT INTO observations(fingerprint,received,metadata,screenshot,status) VALUES(?,?,?,?,?)",
                ("PRIVATE_FINGERPRINT",received,json.dumps(data),self.image if image is None else image,"observation_only"))

    def hold(self):
        return preserve_receipt(self.root,snapshot(),RECEIVED,ITEM,now=NOW)

    def test_exact_archive_and_backup_replay_after_source_pruning(self):
        self.add(); self.add(wid=22); self.add(item=99); self.add(kind="COLLECTION")
        before=[p.read_bytes() for p in (self.token,self.obs)]
        result=self.hold()
        self.assertTrue(result["archive_verified"] and result["local_backup_verified"] and result["created"])
        self.assertEqual(result["sha256"],hashlib.sha256(self.image).hexdigest())
        self.assertEqual(result["cp_writes"],0)
        archive=archive_path(self.root,RECEIVED,ITEM)
        self.assertEqual(read_archive(archive)[-1],self.image)
        self.assertNotIn(b"PRIVATE_",archive.read_bytes())
        self.assertEqual(before,[p.read_bytes() for p in (self.token,self.obs)])
        self.assertFalse(self.hold()["created"])
        with sqlite3.connect(self.obs) as db:
            db.execute("DELETE FROM observations")
        self.assertFalse(self.hold()["created"])
        self.assertEqual(read_archive(archive)[-1],self.image)

    def test_duplicate_matching_receipts_and_bad_proof_fail_closed(self):
        self.add(); self.add()
        with self.assertRaises(ValueError):
            self.hold()
        self.assertFalse(archive_path(self.root,RECEIVED,ITEM).exists())
        with sqlite3.connect(self.obs) as db:
            db.execute("DELETE FROM observations")
        self.add(image=b"not an image")
        with self.assertRaises(ValueError):
            self.hold()

    def test_archive_conflict_is_not_overwritten(self):
        self.add(); self.hold()
        archive=archive_path(self.root,RECEIVED,ITEM)
        before=archive.read_bytes()
        with sqlite3.connect(self.obs) as db:
            db.execute("DELETE FROM observations")
        self.add(price=123)
        with self.assertRaises(ValueError):
            self.hold()
        self.assertEqual(archive.read_bytes(),before)

    def test_invalid_registry_or_missing_enrollment_no_file(self):
        self.add()
        with self.assertRaises(ValueError):
            preserve_receipt(self.root,dict(snapshot(),generated_at=NOW-61),RECEIVED,ITEM,now=NOW)
        with sqlite3.connect(self.token) as db:
            db.execute("DELETE FROM tokens")
        with self.assertRaises(ValueError):
            self.hold()
        self.assertFalse(archive_path(self.root,RECEIVED,ITEM).exists())

    def test_config_and_runtime_no_new_route(self):
        env={"DINK_PILOT_ENABLED":"true","DINK_PILOT_USER_ID":"123456789012345678",
             "DINK_PILOT_DATA_DIR":str(self.root),"DINK_SYNC_ORIGIN":"https://sync.example.com",
             "DINK_RECEIVER_ORIGIN":"https://receiver.example.com","DINK_REGISTRY_KEY":"01"*32,
             "DINK_ENROLLMENT_KEY":"02"*32,"DINK_TOKEN_KEY":"03"*32,"DINK_HASH_KEY":"04"*32}
        self.assertIsNone(hold_config(env))
        hold=dict(env,DINK_PILOT_RECEIPT_HOLD_ENABLED="true",
                  DINK_PILOT_RECEIPT_HOLD_AT=str(RECEIVED),DINK_PILOT_RECEIPT_HOLD_ITEM_ID=str(ITEM))
        self.assertEqual(hold_config(hold),(RECEIVED,ITEM))
        with self.assertRaises(ValueError):
            hold_config(dict(hold,DINK_PILOT_RECEIPT_HOLD_ITEM_ID="../bad"))
        plain,_=build(env); enabled,_=build(hold)
        self.assertEqual({r.resource.canonical for r in plain.router.routes()},
                         {r.resource.canonical for r in enabled.router.routes()})
        self.assertEqual(len(enabled.cleanup_ctx),len(plain.cleanup_ctx)+1)
