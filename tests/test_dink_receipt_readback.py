import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from PIL import Image
from dink_feed_gate import GROUP_ID
from novus_config import GUILD_ID
from dink_receipt_readback import inspect_receipts
from dink_pilot_runtime import build

NOW=1900000000
def snapshot():
    return {"schema_version":1,"guild_id":GUILD_ID,"group_id":GROUP_ID,"complete":True,
            "generated_at":NOW,"accounts":[{"rsn":"Vecs","wom_id":11},{"rsn":"Other","wom_id":22}]}
def png():
    b=io.BytesIO(); Image.new("RGB",(3,3),"red").save(b,"PNG"); return b.getvalue()

class ReadbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.tokens=self.root/"dink_feed_tokens.sqlite3"
        self.observations=self.root/"dink_feed_observations.sqlite3"
        with sqlite3.connect(self.tokens) as db:
            db.execute("CREATE TABLE tokens(wom_id INTEGER PRIMARY KEY,digest TEXT)")
            db.execute("INSERT INTO tokens VALUES(11,'PRIVATE_DIGEST')")
        with sqlite3.connect(self.observations) as db:
            db.execute("""CREATE TABLE observations(id INTEGER PRIMARY KEY,fingerprint TEXT,received INTEGER,
                       metadata TEXT,screenshot BLOB,status TEXT)""")
    def insert(self,wid=11,kind="LOOT",extra=None,image=None):
        meta={"wom_id":wid,"rsn":"Vecs" if wid==11 else "Other","type":kind,
              "status":"membership_matched_unverified_origin","account_fingerprint":"PRIVATE_HASH",
              "extra":extra if extra is not None else {"source":"PRIVATE_SOURCE","items":[
                  {"id":123,"quantity":2,"reported_price":500000,"name":"PRIVATE_ITEM"}]}}
        with sqlite3.connect(self.observations) as db:
            db.execute("INSERT INTO observations(fingerprint,received,metadata,screenshot,status) VALUES(?,?,?,?,?)",
                       ("PRIVATE_FINGERPRINT",NOW-60,json.dumps(meta),image,"observation_only"))
    def test_scope_valid_proof_and_no_writes(self):
        self.insert(image=png()); self.insert(kind="COLLECTION",image=png())
        self.insert(wid=22,image=png()); self.insert(image=b"not png"); self.insert(image=None)
        before=[p.read_bytes() for p in (self.tokens,self.observations)]
        result=inspect_receipts(self.root,snapshot(),now=NOW)
        self.assertEqual(result["type_counts"],{"COLLECTION":1,"LOOT":3})
        self.assertEqual(result["foreign_observations_omitted"],1)
        self.assertEqual([r["screenshot_verified"] for r in result["recent_loot"]],[True,False,False])
        self.assertEqual(result["recent_loot"][0]["reported"]["reported_ge_1m_count"],1)
        self.assertEqual(result["recent_loot"][0]["reported"]["items"][0]["item_id"],123)
        self.assertNotIn("PRIVATE",json.dumps(result))
        self.assertEqual(before,[p.read_bytes() for p in (self.tokens,self.observations)])
        self.assertEqual(result["cp_writes"],0)
    def test_party_summary_and_capture_provenance_never_imply_verified_party(self):
        self.insert(extra={"items":[{"id":123,"quantity":1}],"reported_party":["vecs","PRIVATE"],
                           "reported_team_size":2,"loot_capture_version":2})
        self.insert(extra={"items":[{"id":123,"quantity":1}],"reported_party":["other"],"reported_team_size":1})
        self.insert(extra={"items":[{"id":123,"quantity":1}]})
        result=inspect_receipts(self.root,snapshot(),now=NOW)
        self.assertEqual(result["party_metadata_counts"],{"reported_unverified":1,"conflicting":1,"missing":1})
        self.assertEqual(result["capture_provenance_counts"],{"strict_v2":1,"legacy_unverified":2})
        self.assertTrue(all(not row["independent_party_verified"] and not row["game_event_verified"] for row in result["recent_loot"]))
        self.assertNotIn("PRIVATE",json.dumps(result))
    def test_missing_enrollment_or_registry_fails_closed(self):
        with self.assertRaises(ValueError):
            inspect_receipts(self.root,dict(snapshot(),generated_at=NOW-61),now=NOW)
        with self.assertRaises(ValueError):
            inspect_receipts(self.root,dict(snapshot(),accounts=[{"rsn":"Other","wom_id":22}]),now=NOW)
        with sqlite3.connect(self.tokens) as db: db.execute("DELETE FROM tokens")
        with self.assertRaises(ValueError):
            inspect_receipts(self.root,snapshot(),now=NOW)
    def test_malformed_or_duplicate_loot_held_and_bounded(self):
        for _ in range(11):
            self.insert(extra={"items":[{"id":1,"quantity":1},{"id":1,"quantity":2}]})
        result=inspect_receipts(self.root,snapshot(),now=NOW)
        self.assertEqual(result["loot_receipts"],11)
        self.assertEqual(len(result["recent_loot"]),10)
        self.assertTrue(result["details_truncated"])
        self.assertTrue(all(not r["loot_fields_valid"] for r in result["recent_loot"]))
    def test_opt_in_never_mounts_route(self):
        env={"DINK_PILOT_ENABLED":"true","DINK_PILOT_USER_ID":"123456789012345678",
             "DINK_PILOT_DATA_DIR":str(self.root),"DINK_SYNC_ORIGIN":"https://sync.example.com",
             "DINK_RECEIVER_ORIGIN":"https://receiver.example.com",
             "DINK_REGISTRY_KEY":"01"*32,"DINK_ENROLLMENT_KEY":"02"*32,
             "DINK_TOKEN_KEY":"03"*32,"DINK_HASH_KEY":"04"*32}
        normal,_=build(env)
        enabled,_=build(dict(env,DINK_PILOT_READBACK_ENABLED="true"))
        self.assertEqual({r.resource.canonical for r in normal.router.routes()},
                         {r.resource.canonical for r in enabled.router.routes()})
        self.assertEqual(len(enabled.cleanup_ctx),len(normal.cleanup_ctx)+1)

if __name__=="__main__":
    unittest.main()
