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
    def test_raid_metadata_conflict_and_missing_party(self):
        data=loot()
        data["extra"]["amascutMetadata"]={"teamSize":3}
        event=parse_loot(data)
        self.assertEqual(event["party_status"],"conflicting")
        self.assertEqual(event["reported_team_size"],3)
        del data["extra"]["party"]
        self.assertEqual(parse_loot(data)["party_status"],"unknown")
        data["extra"]["amascutMetadata"]["teamSize"]=True
        with self.assertRaises(ValueError):
            parse_loot(data)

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
    async def test_duplicate_json_key_rejected(self):
        response=await self.client.post("/dink/"+TOKEN,data='{"type":"PET","type":"LOOT"}',headers={"Content-Type":"application/json"})
        self.assertEqual(response.status,400)

    async def test_json_multipart_and_auth(self):
        url="/dink/"+TOKEN
        self.assertEqual((await self.client.post("/dink/wrong",json=loot())).status,404)
        self.assertEqual((await self.client.post(url,json=loot())).status,204)
        form=FormData()
        form.add_field("payload_json",json.dumps(loot()))
        form.add_field("file",b"fake screenshot",filename="test.png",content_type="image/png")
        self.assertEqual((await self.client.post(url,data=form)).status,204)
        data=loot()
        data["playerName"]="Other"
        self.assertEqual((await self.client.post(url,json=data)).status,403)
        self.assertEqual((await self.client.post(url,json={"type":"PET"})).status,204)
        import sqlite3
        with sqlite3.connect(Path(self.tmp.name)/"dink_pilot.sqlite3") as db:
            self.assertEqual(db.execute("select count(*) from pilot_observations").fetchone()[0],1)


class SharedReceiverTests(AioHTTPTestCase):
    async def get_application(self):
        import time
        from contributions_dink_vetting import RegistrySnapshot
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"dink_pilot.sqlite3"
        self.snapshot={"generated_at":int(time.time()),"complete":True,"accounts":[
            {"rsn":"Vecs","wom_id":123,"discord_id":456,"active":True,
             "fingerprint":parse_loot(loot())["account_fingerprint"]},
            {"rsn":"Other","wom_id":124,"discord_id":457,"active":True},
            {"rsn":"Departed","wom_id":125,"discord_id":458,"active":False}]}
        return make_app(TOKEN,None,self.path,registry_loader=lambda:RegistrySnapshot(self.snapshot),
                        dynamic_settings={"lootEnabled":True,"minLootValue":1000000})

    async def test_shared_registry_and_config(self):
        import sqlite3
        url="/dink/"+TOKEN
        self.assertEqual((await self.client.post(url,json=loot())).status,204)
        for name in ("Outsider","Departed"):
            data=loot()
            data["playerName"]=name
            data["extra"]["party"]=[name]
            self.assertEqual((await self.client.post(url,json=data)).status,204)
        with sqlite3.connect(self.path) as db:
            rows=db.execute("select metadata from pilot_observations").fetchall()
        self.assertEqual(len(rows),1)
        self.assertEqual(json.loads(rows[0][0])["vetting"]["status"],"observation_needs_review")
        self.assertEqual((await self.client.get("/config/wrong")).status,404)
        response=await self.client.get("/config/"+TOKEN)
        self.assertEqual(await response.json(),{"lootEnabled":True,"minLootValue":1000000})
        self.snapshot["generated_at"]=0
        self.assertEqual((await self.client.post(url,json=loot())).status,503)

class VettingTests(unittest.TestCase):
    def test_mismatch_and_missing_party(self):
        from contributions_dink_vetting import RegistrySnapshot
        event=parse_loot(loot())
        event["party"]=None
        registry=RegistrySnapshot({"generated_at":1000,"complete":True,"accounts":[
            {"rsn":"Vecs","wom_id":1,"discord_id":2,"active":True,"fingerprint":"0"*64}]},now=1000)
        result=registry.vet(event)
        self.assertIn("account_fingerprint_mismatch",result["reasons"])
        self.assertIn("missing_party_not_solo",result["reasons"])
    def test_config_cannot_expose_webhooks(self):
        from contributions_dink_vetting import safe_dynamic_config
        with self.assertRaises(ValueError):
            safe_dynamic_config({"lootWebhook":"https://example.invalid"})
        with self.assertRaises(ValueError):
            safe_dynamic_config({"lootNotifMessage":"https://example.invalid"})

    def test_canonical_display_and_stable_wom_index(self):
        from contributions_dink_vetting import RegistrySnapshot
        event=parse_loot(loot())
        snapshot=RegistrySnapshot({"generated_at":1000,"complete":True,"accounts":[
            {"rsn":"Vecs","wom_username":"vecs","wom_id":1,"discord_id":2,"active":True}]},now=1000)
        result=snapshot.vet(event)
        self.assertEqual(result["recipient_rsn"],"Vecs")
        self.assertEqual(result["recipient_wom_id"],1)
        self.assertEqual(snapshot.by_wom_id[1].discord_id,2)
        renamed=RegistrySnapshot({"generated_at":1000,"complete":True,"accounts":[
            {"rsn":"NewName","wom_username":"newname","wom_id":1,"discord_id":2,"active":True}]},now=1000)
        self.assertEqual(renamed.by_wom_id[1].discord_id,2)
        self.assertEqual(renamed.vet(event)["status"],"ignored_nonmember")
        with self.assertRaises(ValueError):
            RegistrySnapshot({"generated_at":1000,"complete":True,"accounts":[
                {"rsn":"Wrong","wom_username":"vecs","wom_id":1,"discord_id":2,"active":True}]},now=1000)


class Schema2PilotTests(unittest.TestCase):
    def snapshot(self):
        from contributions_membership import MembershipSnapshot
        from contributions_policy import GUILD_ID
        return MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":1000,"complete":True,
            "roster":[{"wom_id":1,"rsn":"Vecs"},{"wom_id":2,"rsn":"Other"},
                      {"wom_id":3,"rsn":"Unresolved"},{"wom_id":4,"rsn":"Friend"}],
            "links":[{"wom_id":1,"discord_id":11,"primary":True},
                     {"wom_id":2,"discord_id":12,"primary":True}],
            "active_discord_ids":[11],"trial_discord_ids":[12],"ineligible_wom_ids":[4]},now=1000)

    def test_member_and_trial_observations_never_claim_verification(self):
        from contributions_dink_vetting import Schema2PilotRegistry
        registry=Schema2PilotRegistry(self.snapshot())
        event=parse_loot(loot())
        result=registry.vet(event,now=1000)
        self.assertEqual(result["status"],"observation_needs_review")
        self.assertEqual(result["recipient_membership"],"member")
        self.assertIn("unverified_account_fingerprint",result["reasons"])
        self.assertEqual({m["discord_id"] for m in result["registered_party_members"]},{11,12})
        data=loot()
        data["playerName"]="Other"
        trial=registry.vet(parse_loot(data),now=1000)
        self.assertEqual(trial["recipient_membership"],"trial")
        self.assertEqual(trial["recipient_discord_id"],12)

    def test_unresolved_identity_held_and_nonmembers_ignored(self):
        from contributions_dink_vetting import Schema2PilotRegistry
        registry=Schema2PilotRegistry(self.snapshot())
        for name,status in (("Unresolved","observation_needs_review"),
                            ("Friend","ignored_nonmember"),("Outsider","ignored_nonmember")):
            data=loot()
            data["playerName"]=name
            data["extra"]["party"]=[name]
            result=registry.vet(parse_loot(data),now=1000)
            self.assertEqual(result["status"],status)
            if name=="Unresolved":
                self.assertIn("unresolved_roster_identity",result["reasons"])
                self.assertNotIn("recipient_discord_id",result)
        with self.assertRaises(ValueError):
            registry.vet(parse_loot(loot()),now=1121)
