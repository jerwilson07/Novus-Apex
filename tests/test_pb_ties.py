import unittest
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

 def test_cp_preview_counts_distinct_teams_but_not_repeat_rosters(self):
  rows=[record(id=i,category="Raids",activity="Theatre of Blood",variant="Trio",
               ms=ms,member_ids=members,status="approved")
        for i,ms,members in [(1,1000,"6,7,8"),(2,2000,"1,2,3"),(3,3000,"1,4,5"),(4,3500,"3,1,2")]]
  policy={"version":"test","pb":{"placement_points":{"1":50,"2":35,"3":25,"4":10,"5":10},"historical":False}}
  result=bot.board_cp_preview(rows,1,policy)
  self.assertEqual(result["cp"],60)
  self.assertEqual(result["official_podium_counts"],{"firsts":0,"seconds":1,"thirds":1})
  self.assertEqual([r["pb_id"] for r in result["items"]],[2,3])
  overall=next(x for x in bot.pb_point_totals(rows) if x["member_id"]==1)
  raids=next(x for x in bot.raid_pb_points(rows) if x["member_id"]==1)
  for board in (overall,raids):
   self.assertEqual((board["firsts"],board["seconds"],board["thirds"],board["points"]),(0,1,1,4))
  boss_rows=[dict(r,category="Bosses",activity="Nex",variant="Trio") for r in rows]
  boss=bot.board_cp_preview(boss_rows,1,policy)
  self.assertEqual(boss["cp"],60)
  overall_boss=next(x for x in bot.pb_point_totals(boss_rows) if x["member_id"]==1)
  self.assertEqual((overall_boss["seconds"],overall_boss["thirds"],overall_boss["points"]),(1,1,4))

