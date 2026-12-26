import json
from datetime import datetime,timezone
from pathlib import Path
from unittest import TestCase
from contributions_member_guide import publication_policy,render,PREVIEW_BANNER,TITLES,pin_description,PIN_TITLE
from contributions_manual_achievement_discord import AchievementService
from contributions_plugin_guides import text_for,THREADS

class MemberGuidePreviewTests(TestCase):
    def test_read_only_preview(self):
        policy,preview=publication_policy({})
        self.assertTrue(preview)
        self.assertFalse(policy["approved"])
        self.assertFalse(any(policy["activation"].values()))
        sections=render(policy,preview=preview)
        self.assertEqual(len(sections),len(TITLES))
        self.assertTrue(sections[0][1].startswith(PREVIEW_BANNER))
        self.assertIn("January 1, 2027",sections[0][1])
        for name in THREADS:
            self.assertIn("January 1",text_for(name,123,policy,preview=True))

    def test_submission_cutoff_inclusive(self):
        svc=AchievementService.__new__(AchievementService)
        svc.submission_starts_at=datetime(2027,1,1,5,tzinfo=timezone.utc)
        self.assertFalse(svc.submissions_open(datetime(2027,1,1,4,59,59,tzinfo=timezone.utc)))
        self.assertTrue(svc.submissions_open(datetime(2027,1,1,5,tzinfo=timezone.utc)))

    def test_reference_is_short_and_points_to_dropdown(self):
        policy,preview=publication_policy({})
        body=pin_description(policy,preview)
        self.assertEqual(PIN_TITLE,"NOVUS | Clan Points")
        self.assertLess(len(body),600)
        self.assertIn("Explore Novus → Ranking System",body)
        self.assertNotIn("thread",body)
