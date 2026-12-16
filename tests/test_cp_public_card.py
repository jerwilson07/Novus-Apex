import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from contributions_public_card import base_card,pending_card,member_appearance,retain_media
from contributions_final_review import render_pending
from contributions_policy import GUILD_ID

class PublicCardTests(unittest.IsolatedAsyncioTestCase):
    async def test_shared_card(self):
        guild=NS(id=GUILD_ID,fetch_member=AsyncMock(return_value=NS(id=1,display_name="Vecs",
            display_avatar=NS(url="https://cdn.discordapp.com/avatars/1/avatar.png"))))
        appearance=await member_appearance(guild,1,item_name="Twisted bow",item_key="item:20997")
        self.assertEqual(appearance["member_name"],"Vecs")
        self.assertIn("Twisted%20bow.png",appearance["sprite_url"])
        proposal={"allocation":{1:100,2:100},"drop_value_gp":300_000_000}
        manual=render_pending("Twisted bow",proposal,**appearance)
        automatic=pending_card("Twisted bow",proposal,**appearance)
        self.assertEqual(manual.to_dict(),automatic.to_dict())
        self.assertEqual(manual.colour.value,0xD2AA7A)
        self.assertEqual(manual.author.name,"Vecs")
        self.assertEqual(manual.thumbnail.url,appearance["sprite_url"])
        self.assertEqual({f.name:f.value for f in manual.fields}["CP allocation"],"<@1> • 100 CP\n<@2> • 100 CP")
        manual.set_image(url="attachment://proof.png")
        refreshed=retain_media(base_card("Twisted bow",member_id=1),manual)
        self.assertEqual(refreshed.image.url,"attachment://proof.png")
        self.assertEqual(refreshed.author.name,manual.author.name)
        self.assertEqual(refreshed.thumbnail.url,manual.thumbnail.url)
    async def test_missing_cosmetics_and_wrong_guild(self):
        guild=NS(id=GUILD_ID)
        appearance=await member_appearance(guild,1,item_name="Jal-nib-rek",item_key="pet:jal-nib-rek")
        self.assertEqual(appearance,{"member_id":1})
        with self.assertRaises(ValueError):
            await member_appearance(NS(id=2),1,item_name="Twisted bow",item_key="item:20997")
        with self.assertRaises(ValueError):
            pending_card("Twisted bow",{"allocation":{1:0}})
