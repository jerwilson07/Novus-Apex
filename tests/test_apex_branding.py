import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from apex_branding import DEFAULT_ACCENT, load_branding, live_accent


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
        self.assertEqual(self.apply(0,"#D2AA7A"),(0,DEFAULT_ACCENT))
        self.assertEqual(self.apply(1,"#123456"),(1,0x123456))
        self.assertEqual(self.apply(0,"#D2AA7A"),(1,0x123456))
        self.assertEqual(self.apply(2,"#D2AA7A"),(2,DEFAULT_ACCENT))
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

    def test_invalid_first_manifest_preserves_approved_accent(self):
        self.assertEqual(DEFAULT_ACCENT,0xD2AA7A)
        self.assertEqual(self.apply(0,"#123456"),(0,DEFAULT_ACCENT))


    def test_live_update_persists_and_rejects_stale_deployment(self):
        self.apply(0,"#D2AA7A")
        actor=1532830356875513906
        self.assertEqual(live_accent(self.db),(0,DEFAULT_ACCENT))
        self.assertEqual(live_accent(self.db,expected_revision=0,color="#123abc",
                                     actor_id=actor,reason="Council color update"),(1,0x123ABC))
        self.assertEqual(self.apply(0,"#D2AA7A"),(1,0x123ABC))
        with self.assertRaises(ValueError):
            live_accent(self.db,expected_revision=0,color="#123456",actor_id=actor,reason="stale")
        self.assertEqual(live_accent(self.db,expected_revision=1,color="#123ABC",
                                     actor_id=actor,reason="unchanged"),(1,0x123ABC))
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT revision,actor_id,reason FROM apex_branding_live_audit").fetchall(),
                             [(1,str(actor),"Council color update")])
        self.assertEqual(live_accent(self.db,expected_revision=1,color="#D2AA7A",
                                     actor_id=actor,reason="rollback"),(2,DEFAULT_ACCENT))

    def test_live_update_rejects_invalid_inputs(self):
        self.apply(0,"#D2AA7A")
        for overrides in ({"color":"red"},{"actor_id":1},{"reason":""},{"expected_revision":True}):
            args=dict(expected_revision=0,color="#123456",actor_id=1532830356875513906,reason="test")
            args.update(overrides)
            with self.assertRaises(ValueError):
                live_accent(self.db,**args)
        self.assertEqual(live_accent(self.db),(0,DEFAULT_ACCENT))
