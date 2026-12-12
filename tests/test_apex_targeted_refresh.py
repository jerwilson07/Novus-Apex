import unittest
from types import SimpleNamespace
from bot import apex_panel_identity, PB_TOP10_TITLE, PB_RAIDS_TITLE

def message(title,controls=(),owner=42):
 return SimpleNamespace(author=SimpleNamespace(id=owner),webhook_id=None,
  components=[SimpleNamespace(children=[SimpleNamespace(content=title),
      *[SimpleNamespace(custom_id=c) for c in controls]])])

class TargetedRefreshTests(unittest.TestCase):
 def test_exact_overall_and_raids_identity(self):
  apex_panel_identity(message(PB_TOP10_TITLE,["pb:home:raid-submit","pb:home:boss-submit","pb:home:rules","pb:home:mine"]),42,"overall")
  apex_panel_identity(message(PB_RAIDS_TITLE),42,"raids")

 def test_rejects_foreign_or_mismatched_controls(self):
  for msg in (message(PB_RAIDS_TITLE,owner=99),message(PB_RAIDS_TITLE,["unexpected"]),message(PB_TOP10_TITLE)):
   with self.assertRaises(ValueError):
    apex_panel_identity(msg,42,"raids")
