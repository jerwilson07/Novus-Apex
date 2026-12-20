import hashlib
import time
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch,Mock
from aiohttp import web
from aiohttp.test_utils import TestClient,TestServer
from dink_retained_transport import PATH,attach_retained_export,response_fields,temporary_config
from dink_retained_import import import_once
from dink_observation_protocol import encode,sign,verify,MAX_RESPONSE
from dink_receipt_hold import archive_path,store_archive,read_archive
from test_dink_receipt_readback import png

KEY=b"x"*32

class RetainedTransferTests(unittest.IsolatedAsyncioTestCase):
    async def test_exact_scope_and_off_volume_readback(self):
        now=int(time.time())
        at=now-3600
        scope=("vecs",at,31109)
        image=png()
        digest=hashlib.sha256(image).hexdigest()
        receipt=(11,at,31109,1,37148772,digest,image)
        with TemporaryDirectory() as a,TemporaryDirectory() as b:
            root=Path(a)
            dest=Path(b)
            source=archive_path(root,at,31109,create=True)
            store_archive(source,receipt)
            before=source.read_bytes()
            app=web.Application()
            attach_retained_export(app,root,Mock(),key=KEY,scope=scope,
                expected_digest=digest,expires_at=now+60)
            doc={"nonce":"a"*64,"issued_at":now,"account":"vecs","received_at":at,"item_id":31109}
            async def post(client,doc,key=KEY):
                raw=encode(doc)
                return await client.post(PATH,data=raw,headers={"Content-Type":"application/json",
                    "X-Novus-Observation-Signature":sign(key,b"request",raw)})
            with patch("dink_retained_transport.authorized_scope",return_value=11):
                async with TestClient(TestServer(app)) as client:
                    for bad in (dict(doc,item_id=99),dict(doc,account="other"),dict(doc,received_at=at-1)):
                        result=await post(client,bad)
                        self.assertEqual(result.status,404)
                    result=await post(client,doc,b"z"*32)
                    self.assertEqual(result.status,404)
                    result=await post(client,doc)
                    self.assertEqual(result.status,200)
                    self.assertEqual(result.headers["Cache-Control"],"no-store")
                    raw=await result.read()
                    proof=response_fields(verify(KEY,b"response",raw,result.headers["X-Novus-Observation-Signature"],MAX_RESPONSE),doc)
                    self.assertEqual((proof.image,proof.sha256),(image,digest))
                    self.assertEqual((await post(client,doc)).status,404)
            self.assertTrue(import_once(dest,lambda:proof,scope,digest,expires_at=now+60)["created"])
            self.assertFalse(import_once(dest,lambda:proof,scope,digest,expires_at=now+60)["created"])
            target=archive_path(dest,at,31109)
            self.assertEqual(read_archive(target),receipt)
            self.assertEqual(source.read_bytes(),before)
            self.assertEqual(len(list(dest.rglob("*.sqlite3"))),1)
            with self.assertRaises(ValueError):
                import_once(dest,lambda:proof,scope,"0"*64,expires_at=now+60)
            with self.assertRaises(ValueError):
                import_once(dest,lambda:proof,scope,digest,expires_at=now,now=now)
    def test_disabled_and_expired_no_config(self):
        self.assertIsNone(temporary_config({},"CP_DINK_RETAINED_IMPORT_ENABLED"))
        now=int(time.time())
        env={"CP_DINK_RETAINED_IMPORT_ENABLED":"true","DINK_RETAINED_TRANSFER_KEY":"ab"*32,
            "DINK_RETAINED_TRANSFER_AT":str(now-100),"DINK_RETAINED_TRANSFER_ITEM":"31109",
            "DINK_RETAINED_TRANSFER_EXPIRES_AT":str(now-1),"DINK_RETAINED_TRANSFER_SHA256":"01"*32}
        self.assertIsNone(temporary_config(env,"CP_DINK_RETAINED_IMPORT_ENABLED"))
        env["DINK_RETAINED_TRANSFER_EXPIRES_AT"]=str(now+7200)
        with self.assertRaises(ValueError):
            temporary_config(env,"CP_DINK_RETAINED_IMPORT_ENABLED")
