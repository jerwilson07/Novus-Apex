import unittest
from datetime import datetime,timezone
import bot

class DailyPBCleanupTests(unittest.TestCase):
 def test_quiet_hour_dst(self):
  self.assertEqual(bot.daily_pb_cleanup_key(datetime(2026,12,13,9,15,tzinfo=timezone.utc)),"pb_daily_clean_2026-12-13")
  self.assertEqual(bot.daily_pb_cleanup_key(datetime(2026,7,13,8,15,tzinfo=timezone.utc)),"pb_daily_clean_2026-07-13")
  self.assertIsNone(bot.daily_pb_cleanup_key(datetime(2026,12,13,10,0,tzinfo=timezone.utc)))
 def test_tail_and_continuation(self):
  keys=list(bot.PB_DIRECTORY_ORDER)+[bot.SNAPSHOT_CONTINUATION_KEY,bot.PB_FOOTER_KEY]
  roots={key:{"message":i+1} for i,key in enumerate(keys)}
  self.assertEqual(bot.edited_public_tail(roots,[],set()),[])
  self.assertEqual(bot.edited_public_tail(roots,[],{roots[keys[2]]["message"]}),keys[2:])
  pages=[{"activity":keys[5],"message":999}]
  self.assertEqual(bot.edited_public_tail(roots,pages,{999}),keys[5:])
