import unittest
import novus_config as cfg
import novus_channels as channels
import novus_roles as roles
import diary

class SharedConfigurationTests(unittest.TestCase):
    def test_compatibility(self):
        self.assertEqual(cfg.GUILD_ID, channels.GUILD_ID)
        self.assertEqual(cfg.DIARY_TICKET_CATEGORY_ID, 1560643971623944203)
        self.assertEqual(cfg.STAFF_IDS, roles.STAFF_IDS)
        self.assertEqual(cfg.DIARY_RANK_IDS, roles.DIARY_RANK_IDS)
        self.assertEqual(diary.PUBLIC_PANEL_CHANNEL, "https://discord.com/channels/1532817291048124466/1533481323883401216")
        self.assertEqual(diary.PANEL, diary.PUBLIC_PANEL_CHANNEL + "/1565518684263293022")
        self.assertEqual(diary.DIARY_REVIEW_NOTIFY_ROLES, roles.DIARY_REVIEW_NOTIFY_ROLES)
