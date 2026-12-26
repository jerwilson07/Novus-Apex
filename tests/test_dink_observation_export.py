import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase

from dink_feed_ingress import ObservationQueue,RETENTION
from dink_observation_export import attach_export,read_page
from dink_observation_client import observation_loader
from dink_observation_protocol import PATH,encode,sign,verify,response_fields,MAX_RESPONSE
from test_dink_feed_ingress import png

KEY=b"x"*32


def event(wid=1,kind="LOOT"):
    return {"type":kind,"rsn":"vecs" if wid==1 else "other","wom_id":wid,
            "account_fingerprint":"private-correlation","destination_id":123,
            "status":"membership_matched_unverified_origin"}


def extra():
    return {"source":"Chambers of Xeric","items":[{"id":20997,"quantity":1,
            "name":"client-supplied-name","priceEach":123}],"party":["vecs","guest","trial"]}


def request(cursor=0,stream=None,wid=1,nonce="a"*64,now=None):
    return {"nonce":nonce,"issued_at":int(time.time()) if now is None else now,
            "cursor":cursor,"stream_id":stream,"wom_id":wid}


class ExportTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.queue=ObservationQueue(Path(tmp.name)/"dink_feed_observations.sqlite3")

    def test_one_scoped_observation_and_monotonic_cursor(self):
        self.queue.record(event(2),extra(),png(),now=1000)
        self.queue.record(event(1,"PET"),extra(),png(),now=1001)
        self.queue.record(event(),extra(),png(),now=1002)
        req=request(now=1003)
        result=read_page(self.queue,req,scope_wom_id=1)
        self.assertEqual(result["status"],"row")
        self.assertEqual(result["next_cursor"],3)
        self.assertNotIn("private-correlation",str(result))
        self.assertNotIn("client-supplied-name",str(result))
        page=response_fields(dict(result,nonce=req["nonce"],issued_at=1003),req,now=1003)
        self.assertEqual(page.screenshot,png())
        self.assertEqual(page.metadata["extra"]["loot_capture_version"],2)
        self.assertNotIn("loot_evidence_invalid",page.metadata["extra"])
        self.assertEqual(page.metadata["extra"]["reported_price"] if "reported_price" in page.metadata["extra"] else
                         page.metadata["extra"]["items"][0]["reported_price"],123)
        again=read_page(self.queue,request(cursor=3,stream=page.stream_id,now=1003),scope_wom_id=1)
        self.assertEqual(again["status"],"empty")
        self.assertEqual(again["next_cursor"],3)

    def test_existing_production_pilot_database_preserves_receipts_on_upgrade(self):
        # Recreate the exact pre-export table layout used by the deployed
        # observation-only pilot. The upgrade must not replay or rewrite rows.
        import hashlib
        import json
        import sqlite3
        from contextlib import closing
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path=Path(tmp.name)/"dink_feed_observations.sqlite3"
        legacy_extra={"source":"Chambers of Xeric","items":[{"id":20997,"quantity":1,
            "name":"client-supplied-name","reported_price":123}],"reported_party":["guest","trial","vecs"]}
        rows=[]
        for ident,kind in ((1,"PET"),(2,"LOOT")):
            raw=json.dumps(dict(event(kind=kind),extra=legacy_extra),sort_keys=True,separators=(",",":"))
            image=png()
            fingerprint=hashlib.sha256(raw.encode()+b"\0"+hashlib.sha256(image).digest()).hexdigest()
            rows.append((ident,fingerprint,1000+ident,raw,image,"observation_only"))
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE observations (
                id INTEGER PRIMARY KEY, fingerprint TEXT NOT NULL, received INTEGER NOT NULL,
                metadata TEXT NOT NULL, screenshot BLOB, status TEXT NOT NULL
                CHECK(status='observation_only'))""")
            db.executemany("INSERT INTO observations VALUES (?,?,?,?,?,?)",rows)
        queue=ObservationQueue(path)
        req=request(now=1003)
        result=read_page(queue,req,scope_wom_id=1)
        page=response_fields(dict(result,nonce=req["nonce"],issued_at=1003),req,now=1003)
        self.assertEqual((page.observation_id,page.high_water,page.next_cursor),(2,2,2))
        self.assertEqual(page.screenshot,rows[1][4])
        self.assertEqual(page.metadata["status"],"membership_matched_unverified_origin")
        self.assertEqual(page.metadata["extra"]["items"],[{"id":20997,"quantity":1,"reported_price":123}])
        self.assertTrue(page.metadata["extra"]["loot_evidence_invalid"])
        self.assertNotIn("loot_capture_version",page.metadata["extra"])
        self.assertNotIn("private-correlation",str(page.metadata))
        self.assertNotIn("client-supplied-name",str(page.metadata))
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("SELECT * FROM observations ORDER BY id").fetchall(),rows)
        self.assertEqual(read_page(ObservationQueue(path),
            request(cursor=2,stream=page.stream_id,now=1003),scope_wom_id=1)["status"],"empty")

    def test_retention_does_not_reuse_id_and_gap_is_explicit(self):
        self.queue.record(event(),extra(),png(),now=1000)
        first=read_page(self.queue,request(now=1000),scope_wom_id=1)
        self.queue=ObservationQueue(self.queue.path)
        self.queue.record(event(),extra(),png(),now=1000+RETENTION+1)
        result=read_page(self.queue,request(now=1000+RETENTION+1),scope_wom_id=1)
        self.assertEqual(result["status"],"gap")
        self.assertEqual(result["next_cursor"],0)
        row=read_page(self.queue,request(cursor=1,stream=first["stream_id"],now=1000+RETENTION+1),scope_wom_id=1)
        self.assertEqual(row["next_cursor"],2)
        self.assertEqual(row["stream_id"],first["stream_id"])
        changed=read_page(self.queue,request(cursor=1,stream="b"*32),scope_wom_id=1)
        self.assertEqual(changed["status"],"stream_changed")

    def test_screenshotless_observation_retained_as_unverified(self):
        self.queue.record(event(),extra(),None,now=1000)
        req=request(now=1000)
        result=read_page(self.queue,req,scope_wom_id=1)
        page=response_fields(dict(result,nonce=req["nonce"],issued_at=1000),req,now=1000)
        self.assertIsNone(page.screenshot)
        self.assertEqual(page.status,"row")

    def test_https_client_rejects_unpinned_origin_and_verifies_bound_response(self):
        with self.assertRaises(ValueError):
            observation_loader("http://receiver.up.railway.app",KEY,expected_host="receiver.up.railway.app",scope_wom_id=1)
        with self.assertRaises(ValueError):
            observation_loader("https://example.com",KEY,expected_host="receiver.up.railway.app",scope_wom_id=1)
        self.queue.record(event(),extra(),png(),now=int(time.time()))
        def reply(req,timeout):
            document=verify(KEY,b"request",req.data,req.get_header("X-novus-observation-signature"),1024)
            page=read_page(self.queue,document,scope_wom_id=1)
            body=encode(dict(page,nonce=document["nonce"],issued_at=int(time.time())))
            response=Mock()
            response.status=200
            response.headers.get_content_type.return_value="application/json"
            response.headers.get.return_value=sign(KEY,b"response",body)
            response.read.return_value=body
            response.__enter__=Mock(return_value=response)
            response.__exit__=Mock(return_value=False)
            return response
        with patch("dink_observation_client.build_opener") as opener:
            opener.return_value.open.side_effect=reply
            loader=observation_loader("https://receiver.up.railway.app",KEY,
                                      expected_host="receiver.up.railway.app",scope_wom_id=1)
            page=loader(stream_id=None,cursor=0)
        self.assertEqual(page.screenshot,png())
        self.assertEqual(page.observation_id,1)


class ExportHTTPTests(AioHTTPTestCase):
    async def get_application(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.queue=ObservationQueue(Path(tmp.name)/"dink_feed_observations.sqlite3")
        self.queue.record(event(),extra(),png())
        app=web.Application()
        attach_export(app,self.queue,key=KEY,scope_wom_id=1)
        return app

    async def call(self,document,signature=None):
        body=encode(document)
        return await self.client.post(PATH,data=body,headers={"Content-Type":"application/json",
            "X-Novus-Observation-Signature":signature or sign(KEY,b"request",body)})

    async def test_authentication_scope_nonce_and_signed_response(self):
        req=request()
        self.assertEqual((await self.call(req,"0"*64)).status,404)
        self.assertEqual((await self.call(request(wid=2))).status,404)
        self.assertEqual((await self.call(request(now=int(time.time())-31))).status,404)
        response=await self.call(req)
        self.assertEqual(response.status,200)
        self.assertEqual(response.headers["Cache-Control"],"no-store")
        body=await response.read()
        document=verify(KEY,b"response",body,response.headers["X-Novus-Observation-Signature"],MAX_RESPONSE)
        page=response_fields(document,req)
        self.assertEqual(page.screenshot,png())
        self.assertEqual((await self.call(req)).status,404)
        changed=dict(document,observation=dict(document["observation"],image_sha256="0"*64))
        with self.assertRaises(ValueError):
            response_fields(changed,req)
