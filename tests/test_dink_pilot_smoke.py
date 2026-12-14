"""Local integration smoke test; synthetic data only, no Discord or Railway writes."""
import io
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image
from dink_enrollment_protocol import mint, verify, verify_setup_response, REDEEM_PATH
from dink_enrollment_server import make_enrollment_app
from dink_feed_ingress import make_app, ObservationQueue
from dink_feed_tokens import AccountTokens
from dink_feed_gate import GUILD_ID, GROUP_ID
from dink_feed_preview import preview

class PilotSmokeTest(unittest.IsolatedAsyncioTestCase):
    async def test_credential_to_notification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            tokens=AccountTokens(root/"dink_feed_tokens.sqlite3",key=b"t"*32)
            path=root/"dink_feed_observations.sqlite3"
            queue=ObservationQueue(path)
            snapshot={"schema_version":1,"guild_id":GUILD_ID,"group_id":GROUP_ID,
                "complete":True,"generated_at":int(time.time()),
                "accounts":[{"rsn":"pilot","wom_id":7},{"rsn":"other","wom_id":8}]}
            key=b"e"*32
            enroll=make_enrollment_app(key=key,tokens=tokens,snapshot_loader=lambda:snapshot,
                receiver_origin="https://example.com",pilot_users={42})
            ingress=make_app(token_resolver=tokens.resolve,hash_key=b"h"*32,
                snapshot_loader=lambda:snapshot,queue=queue)
            async with TestClient(TestServer(enroll)) as client, TestClient(TestServer(ingress)) as receiver:
                raw,sig=mint(key,actor_id=42,wom_id=7)
                reply=await client.post(REDEEM_PATH,data=raw,headers={"Content-Type":"application/json",
                    "X-Novus-Actor":"42","X-Novus-Signature":sig})
                self.assertEqual(reply.status,200)
                result=verify_setup_response(key,verify(key,raw,sig,actor_id=42),
                    await reply.read(),reply.headers["X-Novus-Signature"])
                url="/dink?token="+result["webhook_url"].split("?token=",1)[-1]
                payload={"type":"LOOT","playerName":"Pilot","seasonalWorld":False,
                    "dinkAccountHash":"synthetic-account-hash-1234",
                    "extra":{"source":"Chambers of Xeric","killCount":100,
                        "items":[{"name":"Synthetic item","id":1,"quantity":1,"priceEach":50}]}}
                image=io.BytesIO()
                Image.new("RGB",(8,8),"blue").save(image,"PNG")
                for _ in range(2):
                    form=FormData()
                    form.add_field("payload_json",json.dumps(payload))
                    form.add_field("file",image.getvalue(),filename="loot.png",content_type="image/png")
                    self.assertEqual((await receiver.post(url,data=form)).status,204)
                self.assertEqual((await receiver.post(url,json=dict(payload,playerName="Other"))).status,204)
                with sqlite3.connect(path) as db:
                    rows=db.execute("SELECT metadata,screenshot,status FROM observations").fetchall()
                self.assertEqual(len(rows),1)
                metadata=json.loads(rows[0][0])
                self.assertEqual(rows[0][2],"observation_only")
                self.assertTrue(rows[0][1].startswith(b"\x89PNG"))
                self.assertIn("Synthetic item",preview(metadata,snapshot)["embed"].description)
                snapshot["accounts"].pop(0)
                self.assertIsNone(preview(metadata,snapshot))
                self.assertEqual((await receiver.post(url,json=payload)).status,204)
                with sqlite3.connect(path) as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM observations").fetchone()[0],1)
