import json
from pathlib import Path
from unittest import TestCase
from contributions_plugin_guides import THREADS,text_for,forum_name

class PluginGuideTests(TestCase):
    def test_preserves_setup_and_explains_policy(self):
        policy=json.loads((Path(__file__).parent.parent/"contributions_ranking_draft.json").read_text())
        guides=[text_for(t,1234,policy) for t in THREADS]
        for text in guides:
            self.assertIn("original posts above",text)
            self.assertIn("/rank",text)
            self.assertIn("<#1234>",text)
        self.assertIn("250 CP",guides[0])
        self.assertIn("7 days",guides[0])
        self.assertIn("not mandatory",guides[1])
        self.assertIn("Submit Achievement",guides[1])
        self.assertIn("within 48 hours",guides[2])
        self.assertIn("green Verify",guides[2])
        self.assertTrue(forum_name("⚙️ | plugin-setup"))
        self.assertFalse(forum_name("old-plugin-setup"))
