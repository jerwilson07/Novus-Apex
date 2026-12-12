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
        self.assertFalse(imports.intersection({"bingo_v4","bingo_v4_scoring","bingo_skill_review","onyx_strategy_demo"}))
        self.assertFalse(hasattr(bot,"onyx_sandbox"))
        self.assertFalse(hasattr(bot,"OnyxPanel"))
        ready = next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=="on_ready")
        source = ast.unparse(ready)
        self.assertIn("run_bingo_registration(bot, store)",source)
        self.assertIn("post_bingo_registration_milestones()",source)
        self.assertNotIn("mark_offline",source)
