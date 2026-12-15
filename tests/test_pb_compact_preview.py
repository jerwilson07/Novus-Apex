import unittest
import bot
from test_pb_ui import record

class CompactPBPreviewTests(unittest.TestCase):
 def rows(self,times):
  return [record(id=i,category="Bosses",activity="Vorkath",variant="Standard",
                 ms=ms,member_ids=str(i),status="approved") for i,ms in enumerate(times,1)]
 def test_compact_rows_and_external_heading(self):
  rows=self.rows([40200,42600,43800])
  view=bot.CompactPBCategoryPreview("Solo & Duo Bosses (A-Z)",
      [("Vorkath","Standard",rows)],guild_id=bot.NOVUS_GUILD_ID)
  self.assertIsInstance(view.children[0],bot.ui.TextDisplay)
  self.assertEqual(view.children[0].content,"## Solo & Duo Bosses (A-Z)")
  text="\n".join(x.content for x in view.walk_children() if isinstance(x,bot.ui.TextDisplay))
  self.assertIn("-# 4. No record",text)
  self.assertIn("-# 5. No record",text)
  self.assertIn(bot.card_rank_icon(1,bot.NOVUS_GUILD_ID)+" [**"+bot.fmt(40200)+"**](https://example.com/proof.png)",text)
  self.assertNotIn("NOVUS #1",text)
  self.assertNotIn("Empty",text)
  self.assertFalse(any(isinstance(x,bot.ui.Separator) for x in view.walk_children()))
  self.assertFalse(any(isinstance(x,bot.ui.Button) for x in view.walk_children()))
 def test_empty_and_ties(self):
  rows=self.rows([40200,42600,42600,43800])
  view=bot.CompactPBCategoryPreview("DT2 Bosses",
      [("Duke Sucellus","Awakened",[]),("Vorkath","Standard",rows)],guild_id=bot.NOVUS_GUILD_ID)
  text="\n".join(x.content for x in view.walk_children() if isinstance(x,bot.ui.TextDisplay))
  self.assertIn("Duke Sucellus (Awakened)",text)
  self.assertEqual(text.count(bot.card_rank_icon(2,bot.NOVUS_GUILD_ID)+" [**"+bot.fmt(42600)+"**]"),2)
  self.assertEqual(text.count("No record"),6)
 def test_budget(self):
  with self.assertRaises(ValueError):
   bot.CompactPBCategoryPreview("Bosses",[("Vorkath","Standard",[])]*30,guild_id=bot.NOVUS_GUILD_ID)

 def test_raid_and_boss_cards_share_cyan_accent(self):
  for activity,variant in (("Vorkath","Standard"),("Theatre of Blood","Trio")):
   card=bot.compact_pb_card(activity,variant,[],guild_id=bot.NOVUS_GUILD_ID)
   self.assertEqual(card.accent_colour,0x00A8E1)
  board=bot.RaidLeaderboard("Theatre of Blood",[("Trio",[])])
  self.assertTrue(all(card.accent_colour==0x00A8E1 for card in board.children))

 def test_prestige_minigames_use_novus_red_on_all_boards(self):
  for activity in ("Fight Caves","Inferno","Fortis Colosseum"):
   with self.subTest(activity=activity):
    card=bot.compact_pb_card(activity,"Standard",[],guild_id=bot.NOVUS_GUILD_ID)
    self.assertEqual(card.accent_colour,bot.RED)
    board=bot.BossLeaderboard(activity,[("Standard",[])])
    self.assertEqual(board.children[0].accent_colour,bot.RED)
    category=next(cat for cat,activities in bot.CATS.items() if activity in activities)
    browser=bot.Browser(123,category,list(bot.CATS[category]).index(activity),[("Standard",[])])
    self.assertTrue(all(item.accent_colour==bot.RED for item in browser.children if isinstance(item,bot.ui.Container)))

 def test_time_link_and_fallback(self):
  rows=self.rows([40200,42600])
  card=bot.compact_pb_card("Vorkath","Standard",rows,guild_id=bot.NOVUS_GUILD_ID,omit=(2,))
  view=bot.PBLayoutView(timeout=None)
  view.add_item(card)
  text="\n".join(x.content for x in view.walk_children() if isinstance(x,bot.ui.TextDisplay))
  self.assertIn("[**"+bot.fmt(40200)+"**](https://example.com/proof.png)",text)
  self.assertIn("**"+bot.fmt(42600)+"** · ",text)
  self.assertIn("PB #2",text)
  self.assertNotIn("[Proof]",text)

 def test_grouped_preview_pages_preserve_every_card(self):
  entries=[("Vorkath","Standard",[])]*30
  pages=bot.compact_pb_pages("Bosses",entries,guild_id=bot.NOVUS_GUILD_ID)
  self.assertGreater(len(pages),1)
  self.assertEqual(sum(len(p.children)-1 for p in pages),30)
  self.assertTrue(all(p.total_children_count<=40 for p in pages))
  self.assertTrue(all(bot.pb_view_text_units(p)<=bot.PB_PUBLIC_TEXT_LIMIT for p in pages))
 def test_category_order(self):
  for key in ("Bosses","DT2 Bosses","Slayer Bosses"):
   heading,names=bot.compact_pb_category(key)
   self.assertEqual(list(names),sorted(names,key=str.casefold))

 def test_official_plan_keeps_variants_and_category_heading(self):
  plan=bot.compact_public_page_plan(bot.NOVUS_GUILD_ID,"Duke Sucellus",[("Normal",[]),("Awakened",[])])
  self.assertEqual(len(plan),1)
  view=plan[0][1]
  self.assertEqual(view.children[0].content,"## DT2 Bosses (A-Z)")
  self.assertEqual(len(view.children),3)
  text="\n".join(x.content for x in view.walk_children() if isinstance(x,bot.ui.TextDisplay))
  self.assertIn("Duke Sucellus (Normal)",text)
  self.assertIn("Duke Sucellus (Awakened)",text)
  self.assertIsNone(bot.compact_public_heading("Vardorvis"))
 def test_official_raid_plan_keeps_all_brackets(self):
  activity="The Fractured Archive"
  plan=bot.compact_public_page_plan(bot.NOVUS_GUILD_ID,activity,[(variant,[]) for variant in bot.RAIDS[activity]])
  self.assertTrue(all(v.total_children_count<=40 for _,v in plan))
  self.assertEqual(sum(isinstance(x,bot.ui.Container) for _,v in plan for x in v.children),len(bot.RAIDS[activity]))

 def test_each_raid_name_only_above_first_card(self):
  for activity,variants in bot.RAIDS.items():
   plan=bot.compact_public_page_plan(bot.NOVUS_GUILD_ID,activity,[(v,[]) for v in variants])
   self.assertEqual(plan[0][1].children[0].content,"## "+activity)
   text="\n".join(item.content for _,view in plan for item in view.walk_children() if isinstance(item,bot.ui.TextDisplay))
   self.assertEqual(text.count(activity),1)
   for variant in variants:
    self.assertIn("**"+variant+"**",text.splitlines())
