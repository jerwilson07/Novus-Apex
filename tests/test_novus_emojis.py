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

class PrestigeProvisionTests(unittest.IsolatedAsyncioTestCase):
    async def test_copies_only_missing_exact_role_images_and_is_idempotent(self):
        from types import SimpleNamespace as NS
        from unittest.mock import AsyncMock
        from novus_emojis import provision_prestige_rank_icons, refresh_prestige_rank_icons, PRESTIGE_ROLE_IDS
        self.addCleanup(refresh_prestige_rank_icons,[])
        emojis=[NS(name="templar",id=100,available=True,animated=False)]
        roles=[NS(id=rid,name=key.title(),icon=NS(read=AsyncMock(return_value=key.encode())))
               for key,rid in PRESTIGE_ROLE_IDS.items()]
        async def create(**kwargs):
            e=NS(name=kwargs["name"],id=101+len(emojis),available=True,animated=False)
            emojis.append(e)
            return e
        guild=NS(id=1532817291048124466,fetch_emojis=AsyncMock(side_effect=lambda:list(emojis)),
                 fetch_roles=AsyncMock(return_value=roles),create_custom_emoji=AsyncMock(side_effect=create))
        results,missing=await provision_prestige_rank_icons(guild)
        self.assertEqual(missing,())
        self.assertEqual(results,{"templar":"existing","sovereign":"created","ascendant":"created"})
        self.assertEqual([c.kwargs["image"] for c in guild.create_custom_emoji.call_args_list],[b"sovereign",b"ascendant"])
        roles[0].icon.read.assert_not_awaited()
        results,missing=await provision_prestige_rank_icons(guild)
        self.assertEqual(missing,())
        self.assertEqual(set(results.values()),{"existing"})
        self.assertEqual(guild.create_custom_emoji.await_count,2)
        guild.id=1
        with self.assertRaises(ValueError):
            await provision_prestige_rank_icons(guild)
