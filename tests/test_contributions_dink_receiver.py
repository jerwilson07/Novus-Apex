import json
import tempfile
import unittest
from pathlib import Path
from aiohttp import FormData
from aiohttp.test_utils import AioHTTPTestCase
from contributions_dink_receiver import make_app,parse_loot,PilotStore

TOKEN="test_token_"+"x"*43
def loot():
    return {"type":"LOOT","playerName":"Vecs","seasonalWorld":False,
            "dinkAccountHash":"fixture-account-hash-0000","extra":{"category":"EVENT","source":"Tombs of Amascut",
            "killCount":60,"items":[{"id":1234,"quantity":1,"priceEach":42069}],
            "party":["Vecs","Other"]}}

class ParserTests(unittest.TestCase):
    def test_party_and_missing_party(self):
        data=loot()
        result=parse_loot(data,"vecs")
        self.assertEqual(result["party"],["other","vecs"])
        self.assertNotIn("priceEach",result["items"][0])
        self.assertNotIn("dinkAccountHash",result)
        del data["extra"]["party"]
        self.assertEqual(parse_loot(data,"Vecs")["party_status"],"unknown")
    def test_rejects_invalid_and_seasonal(self):
        for key,value in [("seasonalWorld",True),("seasonalWorld",None),("dinkAccountHash","")]:
            data=loot()
            data[key]=value
            with self.assertRaises(ValueError):
                parse_loot(data,"Vecs")
        with self.assertRaises(PermissionError):
            parse_loot(loot(),"Other")
        data=loot()
        data["extra"]["party"]=["Vecs","vecs"]
        with self.assertRaises(ValueError):
            parse_loot(data,"Vecs")
    def test_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"dink_pilot.sqlite3"
            event=parse_loot(loot(),"Vecs")
            self.assertTrue(PilotStore(path).record(event))
            self.assertFalse(PilotStore(path).record(event))

class ReceiverTests(AioHTTPTestCase):
    async def get_application(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        return make_app(TOKEN,"Vecs",Path(self.tmp.name)/"dink_pilot.sqlite3")
    async def test_json_multipart_and_auth(self):
        url="/dink/"+TOKEN
        self.assertEqual((await self.client.post("/dink/wrong",json=loot())).status,404)
        self.assertEqual((await self.client.post(url,json=loot())).status,204)
        form=FormData()
        form.add_field("payload_json",json.dumps(loot()))
        form.add_field("files[0]",b"fake screenshot",filename="test.png",content_type="image/png")
        self.assertEqual((await self.client.post(url,data=form)).status,204)
        data=loot()
        data["playerName"]="Other"
        self.assertEqual((await self.client.post(url,json=data)).status,403)
        self.assertEqual((await self.client.post(url,json={"type":"PET"})).status,204)
        import sqlite3
        with sqlite3.connect(Path(self.tmp.name)/"dink_pilot.sqlite3") as db:
            self.assertEqual(db.execute("select count(*) from pilot_observations").fetchone()[0],1)
