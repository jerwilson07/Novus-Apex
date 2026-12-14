"""Approved Apex artwork paths and public URLs. Replace files deliberately."""
from pathlib import Path

ASSETS = Path(__file__).parent / "assets"
PODIUM_ASSETS = ASSETS / "podium"
PUBLIC_ASSETS = "https://raw.githubusercontent.com/jerwilson07/Novus-Apex/main/assets"
BANNER_NAME = "Novus_Animated_Banner.webp"
ICON_NAME = "Novus_Animated.webp"
DIVIDER_NAME = "pb-directory-divider.png"
PB_BANNER_WEBP = ASSETS / BANNER_NAME
PB_BANNER_URL = f"{PUBLIC_ASSETS}/{BANNER_NAME}"
PB_DIRECTORY_DIVIDER_URL = f"{PUBLIC_ASSETS}/{DIVIDER_NAME}"
CINEMATIC_STAGE = PODIUM_ASSETS / "cinematic-stage.webp"
