import unittest
from datetime import date
from bot import parse_ms,valid_tick_time
from proof_date import unique_eligible_date

class TickDateTests(unittest.TestCase):
 def test_exact_tick_values(self):
  for value in ("0.60","1.20","30.60","1:00.00","14:32.40","1:02:03.60"):
   self.assertTrue(valid_tick_time(parse_ms(value)),value)
  for value in ("1","1.00","14:32.60","1:02:03.50","0.601"):
   self.assertFalse(valid_tick_time(parse_ms(value)),value)
 def test_unique_date_only(self):
  start=date(2026,11,7); today=date(2026,12,1)
  self.assertEqual(unique_eligible_date("Date 11/21/2026",start,today),"2026-11-21")
  self.assertEqual(unique_eligible_date("2026-11-21 Nov 21, 2026",start,today),"2026-11-21")
  self.assertIsNone(unique_eligible_date("11/21/2026 11/22/2026",start,today))
  self.assertIsNone(unique_eligible_date("12/01/2026",start,today))
  self.assertIsNone(unique_eligible_date("11/06/2026",start,today))

 def test_older_membership_dates_can_be_suggested(self):
  today=date(2026,12,14)
  self.assertEqual(unique_eligible_date("2026-10-21",date.min,today),"2026-10-21")
  self.assertIsNone(unique_eligible_date("2027-01-01",date.min,today))


class RulesDisplayTests(unittest.IsolatedAsyncioTestCase):
 async def test_rules_keep_minimal_modal_title(self):
  from types import SimpleNamespace
  from unittest.mock import AsyncMock
  from bot import PB_RULES_TEXT,RulesModal,show_pb_rules
  response=SimpleNamespace(send_modal=AsyncMock())
  await show_pb_rules(SimpleNamespace(response=response))
  response.send_modal.assert_awaited_once()
  modal=response.send_modal.await_args.args[0]
  self.assertIsInstance(modal,RulesModal)
  self.assertEqual(modal.title,"PB Rules")
  self.assertTrue(PB_RULES_TEXT.startswith("**1\\. Eligibility**\n"))
  self.assertEqual(sum(line.startswith(f"**{n}\\. ") for n in range(1,9) for line in PB_RULES_TEXT.splitlines()),8)
  self.assertNotIn("November 7",PB_RULES_TEXT)
