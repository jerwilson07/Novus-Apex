"""Ensure retired Bingo is not started or shipped."""
import ast
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]

class BingoRetirementTests(unittest.TestCase):
    def test_no_legacy_bingo_tasks_or_imports(self):
        source = (ROOT / "bot.py").read_text()
        tree = ast.parse(source)
        imports = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        imports.update(n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom))
        self.assertFalse(imports.intersection({"bingo_registration", "bingo_skill_review", "bingo_v4", "bingo_v4_scoring", "onyx_strategy_demo"}))
        for name in ("_bingo_registration_task", "_bingo_skill_task", "_bingo_milestone_task", "post_bingo_registration_milestones", "render_bingo_registration_dashboard"):
            self.assertNotIn(name, source)
    def test_retired_modules_not_shipped(self):
        docker = (ROOT / "Dockerfile").read_text()
        for name in ("bingo_registration.py", "bingo_skill_review.py", "bingo_v4.py", "bingo_v4_scoring.py", "onyx_strategy_demo.py"):
            self.assertNotIn(name, docker)
            self.assertFalse((ROOT / name).exists())
