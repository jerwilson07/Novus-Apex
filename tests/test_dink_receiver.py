import json
import sqlite3
import tempfile
import threading
import unittest
from copy import deepcopy
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from contributions_dink_receiver import decode_payload, parse_observation, ObservationStore, make_server

KEY=b"test-only-key-12345678901234567890"
SECRET="local-fixture-route-12345678901234567890"

def fixture():
    return {"type":"LOOT","playerName":"Fixture","clanName":"Novus","seasonalWorld":False,
            "dinkAccountHash":"synthetic-account-hash-1234567890",
            "extra":{"source":"Tombs of Amascut","category":"EVENT","killCount":42,
                     "party":["Fixture","Other"],"amascutMetadata":{"teamSize":2},
                     "items":[{"id":123,"quantity":1,"priceEach":2000000},{"id":124,"quantity":2,"priceEach":3000000}]}}

class ReceiverTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"test.sqlite3"
        self.store=ObservationStore(self.path)

    def test_structured_data_and_reported_party(self):
        evidence=parse_observation(fixture(),KEY)
        self.assertEqual(evidence["items"],[(123,1,2000000),(124,2,3000000)])
        self.assertEqual(evidence["party_status"],"reported")
        self.assertNotIn("synthetic-account-hash",json.dumps(evidence))

    def test_missing_or_conflicting_party_never_implies_solo(self):
        p=fixture(); del p["extra"]["party"]
        self.assertEqual(parse_observation(p,KEY)["party_status"],"unavailable")
        p=fixture(); p["extra"]["amascutMetadata"]["teamSize"]=3
        self.assertEqual(parse_observation(p,KEY)["party_status"],"conflicting")

    def test_retries_and_restart(self):
        p=fixture()
        self.assertEqual(self.store.record(parse_observation(p,KEY)),"observed")
        p["extra"]["items"].reverse()
        p["extra"]["items"][0]["priceEach"]+=5
        self.assertEqual(ObservationStore(self.path).record(parse_observation(p,KEY)),"duplicate")
        p["extra"]["killCount"]+=1
        self.assertEqual(self.store.record(parse_observation(p,KEY)),"observed")
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM dink_test_observations").fetchone()[0],2)

    def test_no_kc_not_persisted(self):
        p=fixture(); del p["extra"]["killCount"]
        self.assertEqual(self.store.record(parse_observation(p,KEY)),"unkeyed")

    def test_wrong_scope_and_malformed(self):
        for change in ({"type":"PET"},{"seasonalWorld":True},{"clanName":"Other"}):
            self.assertIsNone(parse_observation(dict(fixture(),**change),KEY))
        p=fixture(); p["extra"]["items"][0]["quantity"]=True
        with self.assertRaises(ValueError): parse_observation(p,KEY)
        with self.assertRaises(ValueError): decode_payload("application/json",b'{"type":"LOOT","type":"PET"}')

    def test_json_and_multipart(self):
        data=json.dumps(fixture()).encode()
        self.assertEqual(decode_payload("application/json",data),fixture())
        body=(b'--test\r\nContent-Disposition: form-data; name="payload_json"\r\n\r\n'+data+
              b'\r\n--test\r\nContent-Disposition: form-data; name="file"; filename="test.png"\r\n'
              b'Content-Type: image/png\r\n\r\nfake-image\r\n--test--\r\n')
        self.assertEqual(decode_payload("multipart/form-data; boundary=test",body),fixture())

    def test_loopback_endpoint(self):
        server=make_server(self.store,SECRET,KEY)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join,2)
        self.addCleanup(server.shutdown)
        base="http://127.0.0.1:"+str(server.server_port)
        def send(path):
            with urlopen(Request(base+path,data=json.dumps(fixture()).encode(),
                                headers={"Content-Type":"application/json"}),timeout=3) as response:
                return json.load(response)["result"]
        with self.assertRaises(HTTPError) as error: send("/dink/wrong")
        self.assertEqual(error.exception.code,404)
        self.assertEqual(send("/dink/"+SECRET),"observed")
        self.assertEqual(send("/dink/"+SECRET),"duplicate")
