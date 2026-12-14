import sqlite3
import tempfile
import unittest
from pathlib import Path
from dink_feed_tokens import AccountTokens

class AccountTokensTests(unittest.TestCase):
    def test_rotation_revocation_and_no_plaintext(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"dink_feed_tokens.sqlite3"
            tokens=AccountTokens(path,key=b"k"*32)
            first=tokens.issue(123)
            self.assertEqual(tokens.resolve(first),123)
            second=tokens.issue(123)
            self.assertIsNone(tokens.resolve(first))
            self.assertEqual(tokens.resolve(second),123)
            with sqlite3.connect(path) as db:
                self.assertNotIn(second,str(db.execute("SELECT * FROM tokens").fetchall()))
            tokens.revoke(123)
            self.assertIsNone(tokens.resolve(second))
