import json
from datetime import datetime,timedelta,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from contributions_migration_executor import digest
from contributions_review_ledger import ReviewLedger
from contributions_variable_events import (configured,proposal,rows,decide,source_ids,KEY_PREFIX,GUILD_ID)

class VariableEventTests(TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ledger=ReviewLedger(Path(self.temp.name)/"review.sqlite3")
        self.at=datetime.now(timezone.utc)-timedelta(seconds=1)
        self.policy=("approved-fixture","a"*64,self.at-timedelta(days=1))
        self.did=1234
        self.actor=5678

    def queue(self,amount=100):
        key,ref=proposal(self.did,self.actor,amount,"Bingo event",100,200,self.at,"b"*64,
                         (987,"member:2026-01-01"),self.policy)
        status=self.ledger.submit(key,self.did,"events",self.at,{self.did:amount},self.policy[0],ref,attestor_id=self.actor)
        return key,status

    def test_independent_review_duplicate_and_reversal(self):
        key,state=self.queue()
        self.assertEqual(state,"pending")
        self.assertEqual(self.queue(),(key,"pending"))
        with self.assertRaises(ValueError):
            self.queue(101)
        row=rows(self.ledger,key)[0]
        for actor in (self.did,self.actor):
            with self.assertRaises(PermissionError):
                decide(self.ledger,row,actor,"self","approve","No",self.policy,{self.did})
        with self.assertRaises(ValueError):
            decide(self.ledger,row,9999,"bad","approve","No",self.policy,set())
        self.assertEqual(decide(self.ledger,row,9999,"okay","approve","Verified",self.policy,{self.did}),"approved")
        self.assertEqual(decide(self.ledger,row,9999,"okay","approve","Verified",self.policy,{self.did}),"duplicate")
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT SUM(points*direction) FROM reviewed_points").fetchone()[0],100)
        self.assertEqual(decide(self.ledger,rows(self.ledger,key)[0],9999,"rev","reverse","Event corrected",self.policy,set()),"reversed")
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT SUM(points*direction) FROM reviewed_points").fetchone()[0],0)

    def test_explicit_activation_and_digest(self):
        self.assertIsNone(configured({}))
        policy=json.loads((Path(__file__).resolve().parent.parent/"contributions_ranking_draft.json").read_text())
        policy["approved"]=True
        policy["version"]="approved-fixture-only"
        policy["activation"].update(award=True,promote=True)
        env={"CP_VARIABLE_EVENT_AWARDS_ENABLED":"true","CP_MIGRATION_APPROVED_POLICY_JSON":json.dumps(policy),
             "CP_MIGRATION_APPROVED_POLICY_DIGEST":digest(policy),"CP_LAUNCH_AT":"2027-01-01T05:00:00+00:00"}
        start=datetime(2027,1,1,5,tzinfo=timezone.utc)
        with self.assertRaises(ValueError):configured(env,start-timedelta(seconds=1))
        self.assertEqual(configured(env,start)[0],policy["version"])
        for key,value in (("CP_MIGRATION_MAINTENANCE","true"),("CP_MIGRATION_APPROVED_POLICY_DIGEST","0"*64),
                          ("CP_LAUNCH_AT","2026-12-31T05:00:00+00:00")):
            with self.assertRaises(ValueError):configured({**env,key:value},start)

    def test_limits_and_links(self):
        with self.assertRaises(ValueError):self.queue(1001)
        with self.assertRaises(ValueError):self.queue(0)
        with self.assertRaises(ValueError):
            proposal(self.did,self.did,10,"x",100,200,self.at,"b"*64,(987,"member:2026-01-01"),self.policy)
        self.assertEqual(source_ids(f"https://discord.com/channels/{GUILD_ID}/123456789012345678/987654321098765432"),
                         (123456789012345678,987654321098765432))
        with self.assertRaises(ValueError):source_ids("https://example.com/123")
