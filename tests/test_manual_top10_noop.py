"""Ensure manual Apex refresh uses the same no-op guard as automatic refresh."""
import ast
import pathlib
import unittest


class ManualTop10RefreshTest(unittest.TestCase):
    def test_manual_refresh_uses_guard(self):
        source = pathlib.Path(__file__).resolve().parents[1] / "bot.py"
        tree = ast.parse(source.read_text())
        fn = next(node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == "refresh_apex_top10")
        calls = [node.func for node in ast.walk(fn) if isinstance(node, ast.Call)]
        self.assertTrue(any(isinstance(f, ast.Name) and f.id == "refresh_top10_if_changed" for f in calls))
        self.assertFalse(any(isinstance(f, ast.Attribute) and f.attr == "edit" for f in calls))


if __name__ == "__main__":
    unittest.main()
