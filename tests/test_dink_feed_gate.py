import json
import unittest
from dink_feed_gate import admit, decode_notification, GUILD_ID, GROUP_ID, DROPS_CHANNEL_ID

KEY=b"x"*32
def snapshot():
    return {"schema_version":1,"guild_id":GUILD_ID,"group_id":GROUP_ID,
            "complete":True,"generated_at":1000,"accounts":[{"rsn":"Active","wom_id":1},{"rsn":"Clan Alt","wom_id":2}]}
def payload(name="Active", kind="LOOT"):
    return {"type":kind,"playerName":name,"seasonalWorld":False,"dinkAccountHash":"fixture-account-hash-0001","extra":{}}

class FeedGateTests(unittest.TestCase):
    def test_active_alt_departed(self):
        self.assertEqual(admit(payload("Clan_Alt"),snapshot(),hash_key=KEY,now=1000)["destination_id"],DROPS_CHANNEL_ID)
        self.assertIsNone(admit(payload("Former"),snapshot(),hash_key=KEY,now=1000))
        s=snapshot()
        s["accounts"]=[]
        self.assertIsNone(admit(payload(),s,hash_key=KEY,now=1000))
    def test_fail_closed(self):
        with self.assertRaises(ValueError):
            admit(payload(),snapshot(),hash_key=KEY,now=1061)
        s=snapshot()
        s["complete"]=False
        with self.assertRaises(ValueError):
            admit(payload(),s,hash_key=KEY,now=1000)
    def test_types_and_privacy(self):
        for kind in ("LOOT","PET","COLLECTION","COMBAT_ACHIEVEMENT","CLUE","PLAYER_KILL"):
            event=admit(payload(kind=kind),snapshot(),hash_key=KEY,now=1000)
            self.assertEqual(event["status"],"membership_matched_unverified_origin")
            self.assertNotIn("dinkAccountHash",event)
        self.assertIsNone(admit(payload(kind="CHAT"),snapshot(),hash_key=KEY,now=1000))
        p=payload()
        p["seasonalWorld"]=True
        self.assertIsNone(admit(p,snapshot(),hash_key=KEY,now=1000))
    def test_duplicate_json_keys(self):
        with self.assertRaises(ValueError):
            decode_notification(b'{"type":"LOOT","type":"PET"}')
        self.assertEqual(decode_notification(json.dumps(payload()).encode()),payload())

    def test_radiant_game_message_only(self):
        from dink_feed_gate import RADIANT_MESSAGE
        p=payload(kind="CHAT")
        p["extra"]={"type":"GAMEMESSAGE","message":RADIANT_MESSAGE}
        event=admit(p,snapshot(),hash_key=KEY,now=1000)
        self.assertEqual(event["type"],"CHAT")
        self.assertEqual(event["status"],"membership_matched_unverified_origin")
        for kind in ("PUBLICCHAT","CLAN_CHAT","PRIVATECHAT","UNKNOWN"):
            p["extra"]["type"]=kind
            self.assertIsNone(admit(p,snapshot(),hash_key=KEY,now=1000))
        p["extra"]={"type":"GAMEMESSAGE","message":"Unrelated game message"}
        self.assertIsNone(admit(p,snapshot(),hash_key=KEY,now=1000))
