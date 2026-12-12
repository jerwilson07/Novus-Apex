import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from apex_branding import DEFAULT_ACCENT, load_branding


class ApexBrandingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name)/"test.db"
        self.manifest = Path(self.temp.name)/"branding.json"

    def apply(self, revision, accent):
        self.manifest.write_text(json.dumps({"revision":revision,"top10_accent":accent}))
        return load_branding(self.db,self.manifest)

    def test_persistence_and_explicit_rollback(self):
        self.assertEqual(self.apply(0,"#EAC17B"),(0,DEFAULT_ACCENT))
        self.assertEqual(self.apply(1,"#123456"),(1,0x123456))
        self.assertEqual(self.apply(0,"#EAC17B"),(1,0x123456))
        self.assertEqual(self.apply(2,"#EAC17B"),(2,DEFAULT_ACCENT))
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT revision FROM apex_branding_revisions ORDER BY revision").fetchall(),[(0,),(1,),(2,)])

    def test_invalid_and_conflicting_revisions_retain_last_good(self):
        self.assertEqual(self.apply(1,"#123456"),(1,0x123456))
        for revision, accent in ((1,"#654321"),(2,"red"),(True,"#654321"),(-1,"#654321")):
            self.assertEqual(self.apply(revision,accent),(1,0x123456))
        self.manifest.write_text('{"revision":2,"revision":3,"top10_accent":"#654321"}')
        self.assertEqual(load_branding(self.db,self.manifest),(1,0x123456))
        self.manifest.unlink()
        self.assertEqual(load_branding(self.db,self.manifest),(1,0x123456))

    def test_invalid_first_manifest_preserves_original_accent(self):
        self.assertEqual(self.apply(0,"#123456"),(0,DEFAULT_ACCENT))
