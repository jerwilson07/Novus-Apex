import unittest
from novus_artwork import PB_BANNER_WEBP, PB_BANNER_URL, PB_DIRECTORY_DIVIDER_URL, CINEMATIC_STAGE, ASSETS, ICON_NAME
from novus_brand_palette import BLUE, CHAMPAGNE
from apex_branding import DEFAULT_ACCENT

class ArtworkTests(unittest.TestCase):
    def test_existing_approved_files(self):
        for path in (PB_BANNER_WEBP, CINEMATIC_STAGE, ASSETS / ICON_NAME, ASSETS / "pb-directory-divider.png"):
            self.assertTrue(path.is_file(), path)
        self.assertTrue(PB_BANNER_URL.endswith("/assets/Novus_Animated_Banner.webp"))
        self.assertTrue(PB_DIRECTORY_DIVIDER_URL.endswith("/assets/pb-directory-divider.png"))
    def test_unchanged_palette(self):
        self.assertEqual(BLUE, 0x00A8E1)
        self.assertEqual(DEFAULT_ACCENT, CHAMPAGNE)
        self.assertEqual(CHAMPAGNE, 0xD2AA7A)
