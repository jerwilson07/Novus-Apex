"""Registration-only Bingo retirement regression checks."""
import ast
from pathlib import Path
import unittest
import bingo_registration
import bot

class RegistrationOnlyTests(unittest.TestCase):
    def test_signup_import_and_notification_survive_retirement(self):
        self.assertTrue(callable(bingo_registration.run))
        self.assertTrue(callable(bingo_registration.planning_destination))
        self.assertTrue(callable(bot.post_bingo_registration_milestones))
        self.assertTrue(callable(bot.render_bingo_registration_dashboard))
        tree = ast.parse(Path(bot.__file__).read_text())
        imports = {a.name for n in ast.walk(tree) if isinstance(n,ast.Import) for a in n.names}
        imports.update(n.module for n in ast.walk(tree) if isinstance(n,ast.ImportFrom))
        self.assertFalse(imports.intersection({"bingo_v4","bingo_v4_scoring","onyx_strategy_demo"}))
        self.assertFalse(hasattr(bot,"onyx_sandbox"))
        self.assertFalse(hasattr(bot,"OnyxPanel"))
        ready = next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=="on_ready")
        source = ast.unparse(ready)
        self.assertIn("run_bingo_registration(bot, store)",source)
        self.assertIn("post_bingo_registration_milestones()",source)
        self.assertIn("run_bingo_skill_review(bot, store)",source)
        self.assertNotIn("mark_offline",source)

    def test_skill_entries_use_current_eligible_names(self):
        import json
        from bingo_skill_review import eligible_entries, report_filename
        rows = [
            {"normalized_rsn":"current","submitted_at":"12/01/2026 10:00:00","response_key":"a","response_json":json.dumps({"rsn":"old","pvm_rating":"5"})},
            {"normalized_rsn":"current","submitted_at":"12/02/2026 10:00:00","response_key":"b","response_json":json.dumps({"rsn":"old","pvm_rating":"8"})},
        ]
        self.assertEqual(eligible_entries(rows),[{"rsn":"current","pvm_rating":"8"}])
        self.assertEqual(report_filename(40),"novus_bingo_skill_milestone_40.png")
    def test_docker_manifest_keeps_reports_not_gameplay(self):
        docker = Path(bot.__file__).with_name("Dockerfile").read_text()
        self.assertIn("bingo_registration.py",docker)
        self.assertIn("bingo_skill_review.py",docker)
        for name in ("onyx_strategy_demo.py","bingo_v4.py","bingo_v4_scoring.py"):
            self.assertNotIn(name,docker)
