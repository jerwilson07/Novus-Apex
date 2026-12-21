"""Local-only migration receipt and compensating reversal rehearsal.
No production plan, Discord account, live credentials or role API are read.
"""
import json
import tempfile
import unittest
from datetime import datetime,timezone
from pathlib import Path
from contributions_review_ledger import ReviewLedger

class MigrationRehearsalTests(unittest.TestCase):
    def test_all_whitelisted_receipts_replay_and_reversal(self):
        policy=json.loads((Path(__file__).resolve().parent.parent/"contributions_ranking_draft.json").read_text())
        self.assertFalse(policy["approved"])
        self.assertTrue(all(flag is False for flag in policy["activation"].values()))
        items=policy["transition"]["retroactive_achievement_keys"]
        self.assertEqual(len(set(items)),16)
        self.assertEqual(policy["fixed_points"]["menaphite ornament kit"],50)
        when=datetime(2026,12,20,0,tzinfo=timezone.utc)
        # These IDs, timestamps and policy approvals are deliberately synthetic.
        actor,member,other=99,10,20
        fixture_policy="rehearsal-only-policy"
        with tempfile.TemporaryDirectory() as tmp:
            ledger=ReviewLedger(Path(tmp)/"review.sqlite3")
            ledger.submit("fixture:existing:drop",member,"drops",when,{member:30,other:20},fixture_policy,"fixture")
            ledger.decide("fixture:existing:drop","approve:drop",actor,"approve",1,
                          staff_ids={actor},active_recipient_ids={member,other},approved_policy_versions={fixture_policy})
            keys=[]
            points=0
            for item in items:
                key="achievement:"+item.replace("'","").replace(" ","_")+":10"
                cp=policy["fixed_points"][item]
                category="progression" if item in ("master ca","grandmaster ca") else "cosmetics"
                keys.append(key);points+=cp
                args=(key,member,category,when,{member:cp},fixture_policy,"fixture:review")
                self.assertEqual(ledger.submit(*args,retroactive_unlock=True),"pending")
                with self.assertRaises(ValueError):
                    ledger.decide(key,"unapproved:"+key,actor,"approve",1,staff_ids={actor},
                                  active_recipient_ids={member},approved_policy_versions=set())
                with self.assertRaises(PermissionError):
                    ledger.decide(key,"self:"+key,member,"approve",1,staff_ids={member},
                                  active_recipient_ids={member},approved_policy_versions={fixture_policy})
                kw=dict(staff_ids={actor},active_recipient_ids={member},approved_policy_versions={fixture_policy})
                self.assertEqual(ledger.decide(key,"approve:"+key,actor,"approve",1,**kw),"approved")
                self.assertEqual(ledger.submit(*args,retroactive_unlock=True),"approved")
                self.assertEqual(ledger.decide(key,"approve:"+key,actor,"approve",1,**kw),"duplicate")
                with self.assertRaises(ValueError):
                    ledger.submit(key,member,category,when,{member:cp+1},fixture_policy,"fixture:review",retroactive_unlock=True)
            self.assertEqual(ledger.totals(member)["points"],30+points)
            self.assertEqual(ledger.totals(other)["points"],20)
            with ledger.transaction() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_unlock_acquisitions").fetchone()[0],0)
            # Compensating reversals retain audit history and unrelated credits.
            for key in keys:
                kw=dict(staff_ids={actor},active_recipient_ids={member},reason="Fixture rollback")
                self.assertEqual(ledger.decide(key,"reverse:"+key,actor,"reverse",1,**kw),"reversed")
                self.assertEqual(ledger.decide(key,"reverse:"+key,actor,"reverse",1,**kw),"duplicate")
            self.assertEqual(ledger.totals(member)["points"],30)
            self.assertEqual(ledger.totals(other)["points"],20)
            with ledger.transaction() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions WHERE state='reversed'").fetchone()[0],16)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points WHERE direction=-1").fetchone()[0],16)

    def test_draft_policy_cannot_be_approved_even_in_allowlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger=ReviewLedger(Path(tmp)/"review.sqlite3")
            ledger.submit("achievement:infernal_cape:10",10,"cosmetics",datetime(2026,12,20,tzinfo=timezone.utc),
                          {10:100},"council-draft-2026-12-14","fixture",retroactive_unlock=True)
            with self.assertRaises(ValueError):
                ledger.decide("achievement:infernal_cape:10","approve:fixture",99,"approve",1,
                              staff_ids={99},active_recipient_ids={10},approved_policy_versions={"council-draft-2026-12-14"})
            self.assertEqual(ledger.totals(10)["points"],0)
