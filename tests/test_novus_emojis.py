import unittest
from novus_emojis import EMOJIS, EMOJI_DATA
from novus_config import NOVUS_CHECK, NOVUS_ADDED_BOSS_EMOJIS, NOVUS_PB_TROPHY_IDS
from novus_logging import _COX_NEW_ID, _TFA_NEW_ID

class EmojiRegistryTests(unittest.TestCase):
    def test_pinned_live_ids(self):
        self.assertEqual(NOVUS_CHECK, "<a:neoncheck:1575270636455076010>")
        self.assertEqual(NOVUS_ADDED_BOSS_EMOJIS["Chambers of Xeric"], EMOJIS["cox"])
        self.assertEqual(_COX_NEW_ID, str(EMOJI_DATA["cox"][1]))
        self.assertEqual(_TFA_NEW_ID, str(EMOJI_DATA["tfa"][1]))
        self.assertEqual(NOVUS_PB_TROPHY_IDS, {1:1572259759548272752, 2:1572259827885940928, 3:1572260053191491634})

    def test_rank_labels_use_pinned_in_game_sprites(self):
        from novus_emojis import rank_label
        for key in ("squire","duellist","inquisitor","expert","knight","paladin","challenger","vanguard","paragon","master","grandmaster"):
            self.assertTrue(rank_label(key).startswith(EMOJIS[key]+" "))
        self.assertEqual(rank_label("trial member"),EMOJIS["squire"]+" Trial Member")
        self.assertEqual(rank_label("grandmaster",ca=True),EMOJIS["grandmaster"]+" Grandmaster CA")
        self.assertEqual(rank_label("templar"),"Templar")
        self.assertEqual(rank_label(None),"Unverified")

    def test_prestige_icons_resolve_existing_guild_emojis_only(self):
        from types import SimpleNamespace
        from novus_emojis import rank_label,refresh_prestige_rank_icons
        self.addCleanup(refresh_prestige_rank_icons,[])
        emojis=[SimpleNamespace(name=name,id=i,animated=False,available=True)
                for i,name in enumerate(("Templar","Sovereign","Ascendant"),start=10)]
        self.assertEqual(refresh_prestige_rank_icons(emojis),())
        self.assertEqual(rank_label("templar"),"<:Templar:10> Templar")
        self.assertEqual(rank_label("sovereign"),"<:Sovereign:11> Sovereign")
        self.assertEqual(rank_label("ascendant"),"<:Ascendant:12> Ascendant")
        self.assertEqual(refresh_prestige_rank_icons(emojis[:2]),("ascendant",))
        self.assertEqual(rank_label("ascendant"),"Ascendant")
