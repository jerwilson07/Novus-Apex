import io
import unittest
from unittest.mock import AsyncMock
from types import SimpleNamespace as NS
from PIL import Image
from achievement_sprites import (WIKI_SPRITES,EXISTING,SPRITES,achievement_icon,
    with_achievement_icon,bind_application_sprites,validate_sprite,provision_achievement_sprites)
from contributions_manual_achievement import ACHIEVEMENTS

def png():
    output=io.BytesIO()
    Image.new("RGBA",(20,20),(255,100,0,255)).save(output,format="PNG")
    return output.getvalue()

class SpriteTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        SPRITES.clear()
        self.addCleanup(SPRITES.clear)

    def test_exact_catalogue_and_existing_icons(self):
        self.assertEqual(set(WIKI_SPRITES)|set(EXISTING),set(ACHIEVEMENTS))
        self.assertFalse(set(WIKI_SPRITES)&set(EXISTING))
        self.assertEqual(WIKI_SPRITES["fang ornament kit"][1],"Cursed_phalanx.png")
        self.assertEqual(WIKI_SPRITES["blorva"][1],"Ancient_blood_ornament_kit.png")
        self.assertEqual(WIKI_SPRITES["radiant oathplate"][1],"Purifying_sigil.png")
        self.assertTrue(achievement_icon("infernal cape"))
        self.assertEqual(with_achievement_icon("blorva","Blorva"),"Blorva")
        self.assertEqual(validate_sprite(png()),png())
        with self.assertRaises(Exception):
            validate_sprite(b"not a PNG")

    async def test_provision_idempotent_and_readback(self):
        existing=[]
        async def create(*,name,image):
            self.assertEqual(image,png())
            emoji=NS(id=100+len(existing),name=name,animated=False,available=True)
            existing.append(emoji)
            return emoji
        bot=NS(fetch_application_emojis=AsyncMock(side_effect=lambda:list(existing)),
               create_application_emoji=AsyncMock(side_effect=create))
        loader=AsyncMock(return_value=png())
        result,missing=await provision_achievement_sprites(bot,loader=loader)
        self.assertEqual(missing,())
        self.assertEqual(len(result),len(WIKI_SPRITES))
        self.assertEqual(bot.create_application_emoji.await_count,len(WIKI_SPRITES))
        results,missing=await provision_achievement_sprites(bot,loader=loader)
        self.assertEqual(set(results.values()),{"existing"})
        self.assertEqual(bot.create_application_emoji.await_count,len(WIKI_SPRITES))
        self.assertIn("novus_ach_blorva",achievement_icon("blorva"))
    def test_duplicate_names_never_bound(self):
        name=WIKI_SPRITES["blorva"][0]
        missing=bind_application_sprites([NS(id=i,name=name,animated=False,available=True) for i in (1,2)])
        self.assertIn("blorva",missing)
        self.assertEqual(achievement_icon("blorva"),"")
