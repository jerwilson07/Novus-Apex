import unittest
from dink_feed_gate import GUILD_ID, GROUP_ID
from dink_feed_preview import preview, LABELS, CYAN

class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = {"schema_version":1, "guild_id":GUILD_ID, "group_id":GROUP_ID,
            "complete":True, "generated_at":1000, "accounts":[{"rsn":"vecs","wom_id":1}]}
        self.event = {"type":"LOOT", "rsn":"vecs", "wom_id":1,
            "status":"membership_matched_unverified_origin",
            "extra":{"source":"Corporeal Beast", "items":[{"name":"Elysian sigil","quantity":1}],
                     "killCount":1500}}
    def test_private_loot_format(self):
        result = preview(self.event,self.snapshot,now=1000)
        embed = result["embed"]
        self.assertEqual(embed.title,"NOVUS | Loot")
        self.assertEqual(embed.colour.value,CYAN)
        self.assertIn("Elysian sigil × 1",embed.description)
        self.assertIn("**KC:** 1,500",embed.description)
        self.assertEqual(len(embed.description.splitlines()),4)
        self.assertEqual(result["allowed_mentions"].to_dict(),{"parse":[]})
        self.assertIn("not independently verified",embed.footer.text)
    def test_rechecks_membership(self):
        self.event["wom_id"]=2
        self.assertIsNone(preview(self.event,self.snapshot,now=1000))
        with self.assertRaises(ValueError):
            preview(self.event,self.snapshot,now=1061)
    def test_all_types_and_sanitization(self):
        for kind,label in LABELS.items():
            self.event["type"]=kind
            self.event["extra"]={"source":"@everyone https://example.com/x",
                "petName":"**pet**", "itemName":"<@123>", "task":"https://example.com/x",
                "clueType":"Elite","victimName":"@everyone"}
            result=preview(self.event,self.snapshot,now=1000)
            self.assertEqual(result["embed"].title,"NOVUS | "+label)
            self.assertNotIn("@everyone",result["embed"].description)
            self.assertNotIn("https://",result["embed"].description)
