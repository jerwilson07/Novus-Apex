import io
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from aiohttp import FormData
from aiohttp.test_utils import AioHTTPTestCase
from PIL import Image
from dink_feed_gate import GUILD_ID, GROUP_ID
from dink_feed_ingress import ObservationQueue, make_app, checked_image

TOKEN="x"*43
def payload(name="Active"):
    return {"type":"LOOT","playerName":name,"seasonalWorld":False,
        "dinkAccountHash":"fixture-account-hash-0001","content":"@everyone raw",
        "discordUser":{"id":"private"},"extra":{"source":"Corporeal Beast",
        "items":[{"id":12817,"quantity":1,"name":"Elysian sigil","priceEach":12345}]}}
def png():
    out=io.BytesIO()
    Image.new("RGB",(8,8),"blue").save(out,"PNG")
    return out.getvalue()

class IngressTests(AioHTTPTestCase):
    async def get_application(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"dink_feed_observations.sqlite3"
        self.snapshot={"schema_version":1,"guild_id":GUILD_ID,"group_id":GROUP_ID,
            "complete":True,"generated_at":int(time.time()),"accounts":[{"rsn":"active","wom_id":1}]}
        return make_app(token_resolver=lambda token:1 if token==TOKEN else None,hash_key=b"y"*32,snapshot_loader=lambda:self.snapshot,
                        queue=ObservationQueue(self.path))
    async def test_screenshot_replay_and_membership(self):
        url="/dink/"+TOKEN
        for _ in range(2):
            form=FormData()
            form.add_field("payload_json",json.dumps(payload()))
            form.add_field("file",png(),filename="loot.png",content_type="image/png")
            self.assertEqual((await self.client.post(url,data=form)).status,204)
        self.assertEqual((await self.client.post(url,json=payload("Former"))).status,204)
        self.assertEqual((await self.client.post("/dink/wrong",json=payload())).status,404)
        with sqlite3.connect(self.path) as db:
            rows=db.execute("SELECT metadata,screenshot,status FROM observations").fetchall()
        self.assertEqual(len(rows),1)
        self.assertIn("Elysian sigil",rows[0][0])
        self.assertNotIn("fixture-account-hash",rows[0][0])
        self.assertNotIn("@everyone",rows[0][0])
        self.assertNotIn("private",rows[0][0])
        self.assertTrue(rows[0][1].startswith(b"\x89PNG"))
        self.assertEqual(rows[0][2],"observation_only")
        self.snapshot["generated_at"]=0
        self.assertEqual((await self.client.post(url,json=payload())).status,503)
    async def test_token_cannot_impersonate_another_active_account(self):
        self.snapshot["accounts"].append({"rsn":"other","wom_id":2})
        self.assertEqual((await self.client.post("/dink/"+TOKEN,json=payload("Other"))).status,204)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM observations").fetchone()[0],0)
    async def test_invalid_attachment(self):
        form=FormData()
        form.add_field("payload_json",json.dumps(payload()))
        form.add_field("file",b"not an image",filename="bad.png",content_type="image/png")
        self.assertEqual((await self.client.post("/dink/"+TOKEN,data=form)).status,400)

class ImageTests(unittest.TestCase):
    def test_invalid_screenshot(self):
        with self.assertRaises(ValueError):
            checked_image(b"bad")
    def test_valid(self):
        self.assertTrue(checked_image(png()).startswith(b"\x89PNG"))
