import unittest
from unittest.mock import patch
import bot
from test_pb_ui import record

class TieTests(unittest.TestCase):
 def rows(self,times):
  return [record(id=i,category="Bosses",activity="Vorkath",variant="Standard",ms=ms,member_ids=str(i),status="approved") for i,ms in enumerate(times,1)]
 def test_second_tie_points_and_trophies(self):
  rows=self.rows([40200,42600,42600,43800])
  ranked=list(bot.competition_ranked(rows))
  self.assertEqual([p for p,r in ranked],[1,2,2,4])
  scores={x["member_id"]:x["points"] for x in bot.pb_point_totals(rows)}
  self.assertEqual(scores,{1:5,2:3,3:3})
  view=bot.BossLeaderboard("Vorkath",[("Standard",rows)])
  text="\n".join(x.content for x in view.walk_children() if isinstance(x,bot.ui.TextDisplay))
  icon=bot.card_rank_icon(2,rows[0]["guild"])
  self.assertEqual(text.count(f"{icon} **42.60**"),2)
  self.assertNotIn(f"{bot.card_rank_icon(3,rows[0]['guild'])} **",text)
  self.assertEqual(bot.build_member_profile(rows,3)["seconds"],1)
 def test_fifth_place_ties_and_duplicate_solo(self):
  rows=self.rows([1000,2000,3000,4000,5000,5000,6000])
  rows.insert(1,dict(rows[0],id=99,ms=1500))
  result=bot.unique_solo_results(rows,5)
  self.assertEqual([p for p,r in bot.competition_ranked(result)],[1,2,3,4,5,5])
 def test_tied_first_and_no_third_when_three_share_first(self):
  rows=self.rows([1000,1000,1000,2000])
  scores={x["member_id"]:x["points"] for x in bot.pb_point_totals(rows)}
  self.assertEqual(scores,{1:5,2:5,3:5})
  self.assertFalse(bot.qualifies_for_first_place(rows[1],rows[0],rows))
  view=bot.BossLeaderboard("Vorkath",[("Standard",rows)])
  text="\n".join(x.content for x in view.walk_children() if isinstance(x,bot.ui.TextDisplay))
  self.assertEqual(text.count(bot.card_rank_icon(1,rows[0]["guild"])+" 01.00"),3)
