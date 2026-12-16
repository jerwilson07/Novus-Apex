import unittest
from datetime import date,datetime,timezone
from contributions_tenure_dates import anniversary,calendar_months,tenure_parts,local_date

class TenureDatesTests(unittest.TestCase):
    def test_calendar_clamp_and_eastern_date(self):
        start=date(2026,1,31)
        self.assertEqual(anniversary(start,1),date(2026,2,28))
        self.assertEqual(tenure_parts(start,date(2026,3,15)),(1,15))
        self.assertEqual(calendar_months(start,date(2026,2,27)),0)
        self.assertEqual(local_date(datetime(2026,12,15,1,tzinfo=timezone.utc)),date(2026,12,14))
        self.assertEqual(anniversary(date(2024,2,29),12),date(2025,2,28))
        with self.assertRaises(ValueError):
            calendar_months(start,date(2026,1,30))
