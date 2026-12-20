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


class PodiumRefreshComparisonTests(unittest.TestCase):
 def test_only_exact_verified_podium_url_is_normalized(self):
  from bot import normalize_verified_podium_media
  src="https://cdn.discordapp.com/attachments/1/2/podium.webp"
  value=[{"media":{"url":src},"label":src},{"media":{"url":src+"?other"}}]
  self.assertEqual(normalize_verified_podium_media(value,src,"podium.webp"),
   [{"media":{"url":"attachment://podium.webp"},"label":src},{"media":{"url":src+"?other"}}])


class Top10UploadTests(unittest.IsolatedAsyncioTestCase):
 async def test_exact_podium_bytes_and_components_skip_upload(self):
  from unittest.mock import AsyncMock,patch
  from types import SimpleNamespace as NS
  import bot
  source="https://cdn.discordapp.com/attachments/1/2/podium.webp"
  filename="podium.webp"
  payload=b"podium bytes"
  old=NS(author=NS(id=42),webhook_id=None,components=[NS(to_dict=lambda:{"media":{"url":source}})],
         edit=AsyncMock())
  view=NS(podium_image=payload,podium_filename=filename,
          to_components=lambda:[{"media":{"url":"attachment://"+filename}}],
          edit_options=lambda message:{"view":"replacement"})
  http=NS(get_from_cdn=AsyncMock(return_value=payload))
  with patch.object(bot,"bot",NS(user=NS(id=42),http=http)),patch.object(bot.ui.LayoutView,"from_message"),patch.object(bot,"podium_gallery_tile",return_value=NS(media=NS(url=source))):
   self.assertIs(await bot.refresh_top10_if_changed(old,view),old)
   old.edit.assert_not_awaited()
   http.get_from_cdn.assert_awaited_once_with(source)
   http.get_from_cdn.return_value=b"changed"
   await bot.refresh_top10_if_changed(old,view)
   old.edit.assert_awaited_once()
 async def test_changed_component_requires_refresh_without_downloading(self):
  from unittest.mock import AsyncMock,patch
  from types import SimpleNamespace as NS
  import bot
  source="https://cdn.discordapp.com/attachments/1/2/podium.webp"
  old=NS(author=NS(id=42),webhook_id=None,components=[NS(to_dict=lambda:{"media":{"url":source},"label":"old"})],
         edit=AsyncMock())
  view=NS(podium_image=b"podium",podium_filename="podium.webp",
          to_components=lambda:[{"media":{"url":"attachment://podium.webp"},"label":"new"}],
          edit_options=lambda message:{"view":"replacement"})
  http=NS(get_from_cdn=AsyncMock())
  with patch.object(bot,"bot",NS(user=NS(id=42),http=http)),patch.object(bot.ui.LayoutView,"from_message"),patch.object(bot,"podium_gallery_tile",return_value=NS(media=NS(url=source))):
   await bot.refresh_top10_if_changed(old,view)
   http.get_from_cdn.assert_not_awaited()
   old.edit.assert_awaited_once()


class ProofRefreshPacingTests(unittest.IsolatedAsyncioTestCase):
 async def test_unchanged_button_does_not_edit_or_wait(self):
  from unittest.mock import AsyncMock,patch
  from types import SimpleNamespace as NS
  import bot
  button={"type":2,"style":5,"label":"Proof","url":"https://example.com/proof?ex=abc"}
  old=NS(components=[NS(to_dict=lambda:{**button,"disabled":False,"id":3})],edit=AsyncMock(),attachments=[])
  view=NS(to_components=lambda:[button])
  with patch.object(bot.asyncio,"sleep",new_callable=AsyncMock) as sleep:
   self.assertIs(await bot.paced_startup_edit(old,view=view,attachments=[]),old)
   old.edit.assert_not_awaited()
   sleep.assert_not_awaited()
   changed=NS(to_components=lambda:[{**button,"url":"https://example.com/proof?ex=def"}])
   await bot.paced_startup_edit(old,view=changed,attachments=[])
   old.edit.assert_awaited_once()
   sleep.assert_awaited_once_with(2.0)
