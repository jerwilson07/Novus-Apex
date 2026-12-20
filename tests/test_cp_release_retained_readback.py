import hashlib,io,sqlite3,tempfile,unittest
from pathlib import Path
from PIL import Image
from cp_rejoin_probe import retained_readback,retained_scope

class RetainedReadbackTests(unittest.TestCase):
    def test_read_only_exact_digest_and_scope(self):
        image=io.BytesIO()
        Image.new("RGB",(2,2)).save(image,format="PNG")
        blob=image.getvalue()
        digest=hashlib.sha256(blob).hexdigest()
        scope=(100,31109,digest)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            folder=root/"dink-retained-proof";folder.mkdir()
            path=folder/"receipt-100-31109.sqlite3"
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE retained_receipt(received INTEGER,item_id INTEGER,quantity INTEGER,sha256 TEXT,screenshot BLOB)")
                db.execute("INSERT INTO retained_receipt VALUES(?,?,?,?,?)",(100,31109,1,digest,blob))
            original=path.read_bytes()
            out=retained_readback(root,scope)
            self.assertTrue(out["archive_verified"])
            self.assertFalse(out["independent_party_verified"])
            self.assertEqual(out["cp_writes"],0)
            self.assertEqual(path.read_bytes(),original)
            with self.assertRaises(ValueError):
                retained_readback(root,(100,31109,"a"*64))
            self.assertEqual(path.read_bytes(),original)
            with sqlite3.connect(path) as db:
                db.execute("UPDATE retained_receipt SET screenshot=?",(b"invalid",))
            with self.assertRaises(ValueError):
                retained_readback(root,scope)
    def test_scope_is_exact_and_transport_not_enabled(self):
        env={"DINK_RETAINED_TRANSFER_AT":"100","DINK_RETAINED_TRANSFER_ITEM":"31109","DINK_RETAINED_TRANSFER_SHA256":"a"*64}
        self.assertEqual(retained_scope(env),(100,31109,"a"*64))
        self.assertIsNone(retained_scope(env|{"CP_DINK_RETAINED_IMPORT_ENABLED":"true"}))
        with self.assertRaises(ValueError): retained_scope(env|{"DINK_RETAINED_TRANSFER_ITEM":"../x"})
