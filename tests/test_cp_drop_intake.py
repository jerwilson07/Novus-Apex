import tempfile
import time
import unittest
from io import BytesIO
from pathlib import Path
from PIL import Image
from contributions_drop_catalogue import ItemCatalogue
from contributions_drop_intake import ManualIntake,DuplicateProof
from contributions_drop_roster import RosterSelection
from contributions_manual_drop import DropDraft
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID

def screenshot(color):
    buf=BytesIO()
    Image.new("RGB",(20,20),color).save(buf,format="PNG")
    return buf.getvalue()

def snapshot():
    now=int(time.time())
    return MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
        "complete":True,"generated_at":now,"active_discord_ids":[1,2],"trial_discord_ids":[],
        "ineligible_wom_ids":[],"roster":[{"wom_id":11,"rsn":"alice"},{"wom_id":22,"rsn":"bob"}],
        "links":[{"wom_id":11,"discord_id":1,"primary":True},{"wom_id":22,"discord_id":2,"primary":True}]},now=now)

class IntakeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"intake.sqlite"
        self.store=ManualIntake(self.path)
        self.catalogue=ItemCatalogue([{"id":20997,"name":"Twisted bow"},{"id":21000,"name":"Twisted buckler"}])
        self.draft=DropDraft(1,self.catalogue.resolve("item:20997"),99)
        self.data=screenshot("red")
    def test_durable_and_idempotent(self):
        roster=RosterSelection(1,(2,),1)
        result=self.store.stage(self.draft,roster,snapshot(),self.data)
        self.assertEqual(result["status"],"pending_attestation")
        restarted=ManualIntake(self.path)
        saved=restarted.evidence(result["id"])
        self.assertEqual(saved["screenshot"],self.data)
        self.assertEqual(saved["claim"]["party_size"],3)
        self.assertEqual(saved["claim"]["guest_count"],1)
        self.assertEqual(restarted.stage(self.draft,roster,snapshot(),self.data),
                         {"id":result["id"],"status":"already_received"})
        with self.assertRaises(DuplicateProof):
            restarted.stage(self.draft,RosterSelection(1),snapshot(),self.data)
        with self.assertRaises(DuplicateProof):
            restarted.stage(DropDraft(2,self.draft.item,100),RosterSelection(2,(1,),1),snapshot(),self.data)
        other=DropDraft(1,self.catalogue.resolve("item:21000"),99)
        self.assertEqual(restarted.stage(other,roster,snapshot(),self.data)["status"],"pending_attestation")
    def test_gate_and_bad_proof(self):
        with self.assertRaises(ValueError):
            self.store.stage(self.draft,RosterSelection(1,(),1),snapshot(),self.data)
        with self.assertRaises(ValueError):
            self.store.stage(self.draft,RosterSelection(2),snapshot(),self.data)
        with self.assertRaises(Exception):
            self.store.stage(self.draft,RosterSelection(1),snapshot(),b"not a screenshot")
        self.assertIsNone(self.store.evidence(1))
    def test_permanent_reward_pending_once(self):
        item=self.catalogue.resolve("reward:radiant oathplate")
        draft=DropDraft(1,item,99)
        with self.assertRaises(ValueError):
            self.store.stage(draft,RosterSelection(1,(2,)),snapshot(),self.data)
        self.store.stage(draft,RosterSelection(1),snapshot(),self.data)
        with self.assertRaises(DuplicateProof):
            self.store.stage(DropDraft(1,item,100),RosterSelection(1),snapshot(),screenshot("blue"))
        self.assertEqual(self.store.stage(DropDraft(2,item,101),RosterSelection(2),snapshot(),screenshot("blue"))["status"],"pending_attestation")
