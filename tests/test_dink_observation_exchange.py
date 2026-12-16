import tempfile
import time
import unittest
from pathlib import Path
from aiohttp import web
from aiohttp.test_utils import TestClient,TestServer
from dink_feed_ingress import ObservationQueue,RETENTION
from dink_observation_exchange import ImportedObservations,mount_observation_route
from dink_observation_transport import PATH,encode,sign,verify,response_fields,next_observation
from dink_feed_gate import DROPS_CHANNEL_ID
from test_dink_feed_ingress import png

KEY=b"x"*32
NONCE="a"*64

class ExchangeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.source=ObservationQueue(root/"dink_feed_observations.sqlite3")
        (root/"apex").mkdir()
        self.target=ImportedObservations(root/"apex"/"dink_feed_observations.sqlite3")
        self.now=int(time.time())
        self.event={"type":"LOOT","rsn":"active","wom_id":1,"destination_id":DROPS_CHANNEL_ID,
                    "account_fingerprint":"private","status":"membership_matched_unverified_origin"}
        self.source.record(self.event,{"items":[{"id":20997,"quantity":1}]},png(),now=self.now)
    async def test_signed_route_and_local_import(self):
        app=web.Application()
        mount_observation_route(app,self.source,KEY)
        async with TestClient(TestServer(app)) as client:
            request=encode({"nonce":NONCE,"issued_at":self.now,"after":0})
            bad=await client.post(PATH,data=request,headers={"X-Novus-Signature":"0"*64})
            self.assertEqual(bad.status,404)
            reply=await client.post(PATH,data=request,headers={"X-Novus-Signature":sign(KEY,b"request",request)})
            self.assertEqual(reply.status,200)
            raw=await reply.read()
            data=verify(KEY,b"response",raw,reply.headers["X-Novus-Signature"])
            row=response_fields(data,NONCE,0)
            self.assertEqual(row["screenshot"],png())
            self.assertNotIn("account_fingerprint",row["metadata"])
            self.target.store(row,0)
            self.assertEqual(self.target.cursor(),1)
            with self.assertRaises(ValueError):
                self.target.store(row,0)
            with self.assertRaises(ValueError):
                response_fields(data,"b"*64,0)
            with self.assertRaises(ValueError):
                verify(KEY,b"response",raw+b" ",reply.headers["X-Novus-Signature"])
    async def test_source_ids_never_reused(self):
        self.source.record(self.event,{"items":[{"id":20998,"quantity":1}]},png(),now=self.now+RETENTION+1)
        self.assertEqual(next_observation(self.source,1)["id"],2)
        self.assertIsNone(next_observation(self.source,2))
