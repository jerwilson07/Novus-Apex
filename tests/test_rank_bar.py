import io
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from contributions_rank_bar import NAMES,BOUND,bind,segment_png,progress_bar,provision_rank_bar

class RankBarTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        BOUND.clear()
        self.addCleanup(BOUND.clear)
    def test_short_fallback(self):
        self.assertEqual(progress_bar(65,100),"🟨"*3+"⬛"*2+"  65%")
        self.assertEqual(progress_bar(300,200),"🟩"*5+"  100%")
        self.assertEqual(progress_bar(300,200,evidence_complete=False),"🟨"*5+"  100% (partial)")
        self.assertEqual(progress_bar(0,100),"⬛"*5+"  0%")
    def test_segments_and_colors(self):
        emojis=[NS(name=name,id=i+1,animated=False,available=True) for i,name in enumerate(NAMES.values())]
        self.assertEqual(bind(emojis),())
        self.assertEqual(progress_bar(70,100),"".join(BOUND[k] for k in (("gold","left"),("gold","middle"),("gold","middle"),("half","middle"),("track","right")))+"  70%")
        self.assertEqual(progress_bar(100,100),"".join(BOUND[k] for k in (("green","left"),*[("green","middle")]*3,("green","right")))+"  100%")
        self.assertNotIn("green",progress_bar(100,100,evidence_complete=False))
        self.assertIn("half_left",progress_bar(10,100))
        self.assertIn("half_right",progress_bar(90,100))
        self.assertIn("track_left",progress_bar(0,100))
        self.assertEqual(progress_bar(99,100).count("<:"),5)
    def test_original_png_geometry(self):
        from PIL import Image
        for key in NAMES:
            with Image.open(io.BytesIO(segment_png(*key))) as im:
                self.assertEqual(im.size,(96,96))
                self.assertEqual(im.mode,"RGBA")
                self.assertEqual(im.getpixel((48,0))[3],0)
                self.assertEqual(im.getpixel((48,48))[3],255)
    async def test_provision_idempotent(self):
        emojis=[]
        async def create(*,name,image):
            self.assertTrue(image.startswith(b"\x89PNG"))
            e=NS(name=name,id=len(emojis)+1,animated=False,available=True)
            emojis.append(e)
            return e
        bot=NS(fetch_application_emojis=AsyncMock(side_effect=lambda:list(emojis)),create_application_emoji=AsyncMock(side_effect=create))
        result,missing=await provision_rank_bar(bot)
        self.assertEqual(missing,())
        self.assertEqual(set(result.values()),{"created"})
        result,missing=await provision_rank_bar(bot)
        self.assertEqual(set(result.values()),{"existing"})
        self.assertEqual(bot.create_application_emoji.await_count,len(NAMES))
