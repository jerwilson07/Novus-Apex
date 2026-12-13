import tempfile
import time
from pathlib import Path
from aiohttp.test_utils import AioHTTPTestCase
from dink_enrollment_server import make_enrollment_app
from dink_enrollment_protocol import REDEEM_PATH, mint, verify, verify_setup_response
from dink_feed_tokens import AccountTokens
from dink_feed_gate import GUILD_ID, GROUP_ID

class EnrollmentServerTests(AioHTTPTestCase):
    async def get_application(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.key=b"e"*32
        self.tokens=AccountTokens(Path(self.tmp.name)/"dink_feed_tokens.sqlite3",key=b"t"*32)
        self.snapshot={"schema_version":1,"guild_id":GUILD_ID,"group_id":GROUP_ID,
            "complete":True,"generated_at":int(time.time()),"accounts":[{"rsn":"vecs","wom_id":7}]}
        return make_enrollment_app(key=self.key,tokens=self.tokens,snapshot_loader=lambda:self.snapshot,
             receiver_origin="https://example.com",pilot_users={42})

    async def submit(self,raw,sig,actor=42):
        return await self.client.post(REDEEM_PATH,data=raw,headers={
            "Content-Type":"application/json","X-Novus-Actor":str(actor),"X-Novus-Signature":sig})

    async def test_signed_enrollment_replay_and_rotation(self):
        raw,sig=mint(self.key,actor_id=42,wom_id=7)
        self.assertEqual((await self.submit(raw,sig,43)).status,403)
        self.assertEqual((await self.submit(raw,"0"*64)).status,401)
        response=await self.submit(raw,sig)
        self.assertEqual(response.status,200)
        self.assertEqual(response.headers["Cache-Control"],"no-store")
        proof=verify(self.key,raw,sig,actor_id=42)
        body=await response.read()
        setup=verify_setup_response(self.key,proof,body,response.headers["X-Novus-Signature"])
        token=setup["webhook_url"].split("?token=",1)[-1]
        self.assertEqual(self.tokens.resolve(token),7)
        self.assertEqual((await self.submit(raw,sig)).status,409)
        other,_=mint(self.key,actor_id=42,wom_id=7)
        with self.assertRaises(ValueError):
            verify_setup_response(self.key,verify(self.key,other,_,actor_id=42),body,response.headers["X-Novus-Signature"])
        self.snapshot["accounts"]=[]
        raw,sig=mint(self.key,actor_id=42,wom_id=7,rotate=True)
        self.assertEqual((await self.submit(raw,sig)).status,409)
        self.assertEqual(self.tokens.resolve(token),7)
