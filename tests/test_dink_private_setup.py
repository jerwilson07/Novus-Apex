import unittest
from dink_private_setup import private_setup

class PrivateSetupTests(unittest.TestCase):
    def test_recipient_bound_https_setup(self):
        token="a"*43
        result=private_setup("https://example.com/", token, actor_id=42, recipient_id=42)
        self.assertEqual(result["webhook_url"],"https://example.com/dink?token="+token)
        self.assertIn("Never share",result["instructions"])
        for origin in ("http://example.com","https://u@example.com","https://example.com/path",
                       "https://example.com?x=1","https://example.com/#x"):
            with self.assertRaises(ValueError):
                private_setup(origin,token,actor_id=42,recipient_id=42)
        with self.assertRaises(ValueError):
            private_setup("https://example.com",token,actor_id=42,recipient_id=43)
        with self.assertRaises(ValueError):
            private_setup("https://example.com","bad",actor_id=42,recipient_id=42)
