import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from io import BytesIO
from pathlib import Path
from PIL import Image,PngImagePlugin
from contributions_drop_correlation import EventRegistry,candidate_matches,source_ref,pixel_digest

def image(color,meta=False):
    b=BytesIO()
    info=PngImagePlugin.PngInfo()
    if meta:
        info.add_text("example","stripped by Dink")
    Image.new("RGB",(10,10),color).save(b,format="PNG",pnginfo=info)
    return b.getvalue()

class CorrelationTests(unittest.TestCase):
    def test_candidate_matching(self):
        now=datetime.now(timezone.utc)
        m={"item_id":20997,"member_wom_ids":[11,22],"received_at":now,"screenshot":image("red",True)}
        d={"item_id":20997,"wom_id":22,"received_at":now+timedelta(minutes=3),"screenshot":image("red")}
        self.assertNotEqual(m["screenshot"],d["screenshot"])
        self.assertEqual(pixel_digest(m["screenshot"]),pixel_digest(d["screenshot"]))
        self.assertEqual(candidate_matches(m,d),"matching_pixels")
        self.assertEqual(candidate_matches(m,dict(d,screenshot=image("blue"))),"possible_same_drop")
        self.assertIsNone(candidate_matches(m,dict(d,item_id=1)))
        self.assertIsNone(candidate_matches(m,dict(d,wom_id=33)))
        self.assertIsNone(candidate_matches(m,dict(d,screenshot=None,received_at=now+timedelta(days=2))))
    def test_reservation_and_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"events.sqlite"
            r=EventRegistry(path)
            args=dict(item_id=20997,recipient_wom_id=11,attestor_id=3,staff_ids={3},recipient_discord_id=1)
            m=source_ref("manual",1,20997)
            d=source_ref("dink",2,20997)
            with self.assertRaises(ValueError):
                r.reserve(m,**args)
            key=r.reserve(m,**args,distinct_reviewed=True)["event_key"]
            self.assertEqual(EventRegistry(path).reserve(d,**args,same_event_key=key),
                             {"event_key":key,"status":"linked_existing"})
            self.assertEqual(r.reserve(d,**args,distinct_reviewed=True)["event_key"],key)
            with self.assertRaises(ValueError):
                r.reserve(d,**dict(args,recipient_wom_id=22))
            distinct=r.reserve(source_ref("dink",3,20997),**args,distinct_reviewed=True)["event_key"]
            self.assertNotEqual(key,distinct)
            with self.assertRaises(ValueError):
                r.reserve(d,**args,same_event_key=distinct)
            with self.assertRaises(ValueError):
                r.reserve(source_ref("manual",4,20997),**dict(args,attestor_id=1,staff_ids={1}),distinct_reviewed=True)
