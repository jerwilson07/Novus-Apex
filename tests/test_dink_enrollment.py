import tempfile
import unittest
from pathlib import Path
from dink_enrollment_protocol import mint, verify
from dink_feed_tokens import AccountTokens
from dink_feed_gate import GUILD_ID, GROUP_ID

class EnrollmentRedemptionTests(unittest.TestCase):
    def test_signed_actor_expiry_replay_rotation_and_membership(self):
        key=b"e"*32
        snapshot={"schema_version":1,"guild_id":GUILD_ID,"group_id":GROUP_ID,
                  "complete":True,"generated_at":1000,"accounts":[{"rsn":"Main","wom_id":7}]}
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"dink_feed_tokens.sqlite3"
            def store():
                return AccountTokens(path,key=b"t"*32)
            def receipt(rotate=False):
                return mint(key,actor_id=42,wom_id=7,rotate=rotate,now=1000)
            def redeem(proof,actor=42,stamp=1000,roster=snapshot):
                return store().redeem_enrollment(*proof,actor_id=actor,enrollment_key=key,snapshot=roster,now=stamp)
            proof=receipt()
            for bad in [(proof,43,1000,snapshot),(proof,42,1061,snapshot),(proof,42,1000,dict(snapshot,accounts=[])),((proof[0], "0"*64),42,1000,snapshot)]:
                with self.assertRaises(ValueError):
                    redeem(*bad)
            token=redeem(proof)
            self.assertEqual(store().resolve(token),7)
            with self.assertRaises(ValueError):
                redeem(proof)
            with self.assertRaises(ValueError):
                redeem(receipt())
            replacement=redeem(receipt(True))
            self.assertIsNone(store().resolve(token))
            self.assertEqual(store().resolve(replacement),7)
            store().revoke(7)
            with self.assertRaises(ValueError):
                redeem(proof)
