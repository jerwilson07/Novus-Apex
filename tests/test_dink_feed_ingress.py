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
from dink_feed_ingress import ObservationQueue, make_app, checked_image, AccountRateLimit, ACCOUNT_REQUESTS_PER_MINUTE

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
        url="/dink?token="+TOKEN
        for _ in range(2):
            form=FormData()
            form.add_field("payload_json",json.dumps(payload()))
            form.add_field("file",png(),filename="loot.png",content_type="image/png")
            self.assertEqual((await self.client.post(url,data=form)).status,204)
        self.assertEqual((await self.client.post(url,json=payload("Former"))).status,204)
        self.assertEqual((await self.client.post("/dink?token=wrong",json=payload())).status,404)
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
    async def test_observation_logs_exclude_credentials_and_payload(self):
        with self.assertLogs("novus.dink.pilot", level="INFO") as captured:
            for _ in range(2):
                response = await self.client.post("/dink?token="+TOKEN, json=payload())
                self.assertEqual(response.status, 204)
        lines = [r.getMessage() for r in captured.records]
        self.assertEqual(lines[0], "Dink pilot observation stored screenshot=False")
        self.assertEqual(lines[2], "Dink pilot duplicate suppressed")
        diagnostic = json.loads(lines[1].removeprefix("Dink loot diagnostic "))
        self.assertEqual(diagnostic, {"rsn":"active","item_id":12817,"item":"Elysian sigil",
            "quantity":1,"reported_unit_gp":12345,"reported_1m_threshold":False,
            "outcome":"observed","cp_status":"observation_only"})
        for secret in (TOKEN, "fixture-account-hash", "@everyone", "private"):
            self.assertNotIn(secret, " ".join(captured.output))

    async def test_loot_diagnostics_do_not_leak_token_in_item_name(self):
        p = payload()
        p["extra"]["items"][0]["name"] = TOKEN
        with self.assertLogs("novus.dink.pilot", level="INFO") as captured:
            response = await self.client.post("/dink?token="+TOKEN, json=p)
            self.assertEqual(response.status,204)
        diagnostic = json.loads(captured.records[1].getMessage().removeprefix("Dink loot diagnostic "))
        self.assertIsNone(diagnostic["item"])
        self.assertNotIn(TOKEN, " ".join(captured.output))

    async def test_token_cannot_impersonate_another_active_account(self):
        self.snapshot["accounts"].append({"rsn":"other","wom_id":2})
        self.assertEqual((await self.client.post("/dink?token="+TOKEN,json=payload("Other"))).status,204)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM observations").fetchone()[0],0)
    async def test_account_burst_is_throttled_without_more_queue_writes(self):
        url="/dink?token="+TOKEN
        for _ in range(ACCOUNT_REQUESTS_PER_MINUTE):
            self.assertEqual((await self.client.post(url,json=payload())).status,204)
        response=await self.client.post(url,json=payload())
        self.assertEqual(response.status,503)
        self.assertEqual(response.headers["Retry-After"],"60")
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM observations").fetchone()[0],1)

    async def test_radiant_chat_is_normalized_observation_only(self):
        from dink_feed_gate import RADIANT_MESSAGE
        p=payload()
        p["type"]="CHAT"
        p["extra"]={"type":"GAMEMESSAGE","message":RADIANT_MESSAGE,"source":"private sender"}
        self.assertEqual((await self.client.post("/dink?token="+TOKEN,json=p)).status,204)
        p["extra"]["type"]="PUBLICCHAT"
        self.assertEqual((await self.client.post("/dink?token="+TOKEN,json=p)).status,204)
        with sqlite3.connect(self.path) as db:
            rows=db.execute("SELECT metadata,status FROM observations").fetchall()
        self.assertEqual(len(rows),1)
        metadata=json.loads(rows[0][0])
        self.assertEqual(metadata["extra"],{"achievement":"radiant oathplate","evidence":"creation_game_message"})
        self.assertEqual(rows[0][1],"observation_only")

    async def test_invalid_attachment(self):
        form=FormData()
        form.add_field("payload_json",json.dumps(payload()))
        form.add_field("file",b"not an image",filename="bad.png",content_type="image/png")
        self.assertEqual((await self.client.post("/dink?token="+TOKEN,data=form)).status,400)

    async def test_persisted_party_size_and_conflict_are_unverified_evidence(self):
        p=payload()
        p["extra"]["party"]=["active","other","guest"]
        p["extra"]["amascutMetadata"]={"teamSize":3,"private":"not retained"}
        self.assertEqual((await self.client.post("/dink?token="+TOKEN,json=p)).status,204)
        p["extra"]["amascutMetadata"]["teamSize"]=2
        self.assertEqual((await self.client.post("/dink?token="+TOKEN,json=p)).status,204)
        with sqlite3.connect(self.path) as db:
            rows=[json.loads(row[0])["extra"] for row in db.execute("SELECT metadata FROM observations ORDER BY id")]
        self.assertEqual(rows[0]["reported_party"],["active","guest","other"])
        self.assertEqual(rows[0]["reported_team_size"],3)
        self.assertNotIn("loot_evidence_invalid",rows[0])
        self.assertEqual(rows[0]["loot_capture_version"],2)
        self.assertEqual(rows[1]["reported_team_size"],2)
        self.assertTrue(rows[1]["loot_evidence_invalid"])
        self.assertNotIn("private",str(rows))

class ImageTests(unittest.TestCase):
    def test_invalid_screenshot(self):
        with self.assertRaises(ValueError):
            checked_image(b"bad")
    def test_valid(self):
        self.assertTrue(checked_image(png()).startswith(b"\x89PNG"))

class AccountLimitTests(unittest.TestCase):
    def test_separate_accounts_expiry_and_bounded_cardinality(self):
        limit=AccountRateLimit(limit=2,max_accounts=2)
        self.assertTrue(limit.allow(1,now=100))
        self.assertTrue(limit.allow(1,now=101))
        self.assertFalse(limit.allow(1,now=102))
        self.assertTrue(limit.allow(2,now=102))
        self.assertFalse(limit.allow(3,now=102))
        self.assertTrue(limit.allow(1,now=160))
        self.assertTrue(limit.allow(3,now=163))
        self.assertLessEqual(len(limit.requests),2)
