"""Verified rejoin cutoff preserves only permanent CP; never deletes audit rows."""
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from contributions_policy import GUILD_ID
from contributions_membership import MembershipSnapshot
from contributions_review_ledger import ReviewLedger
from contributions_reports import ContributionReports

class RejoinResetTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger=ReviewLedger(Path(tmp.name)/"review.sqlite3")
        self.left=datetime(2026,12,18,5,tzinfo=timezone.utc)
        self.now=self.left+timedelta(days=6)
        self.snapshot=MembershipSnapshot({
            "schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":int(self.now.timestamp()),"complete":True,
            "roster":[{"wom_id":1,"rsn":"Main"},{"wom_id":2,"rsn":"Other"}],
            "links":[{"wom_id":1,"discord_id":10,"primary":True},
                     {"wom_id":2,"discord_id":20,"primary":True}],
            "active_discord_ids":[10,20],"trial_discord_ids":[],"ineligible_wom_ids":[]
        },now=int(self.now.timestamp()))

    def episode(self,left,joined,**kw):
        options=dict(discord_id=10,wom_id=1,departed_at=left,rejoined_at=joined,
                     snapshot=self.snapshot,now=self.now,verified_member_wide=True,
                     evidence_ref="sync:verified:"+left.isoformat())
        options.update(kw)
        return self.ledger.record_rejoin_episode(**options)

    def approve(self,key,at,category,pts,*,pending=False):
        self.ledger.submit(key,10,category,at,pts,"test-policy","fixture")
        if not pending:
            self.decide(key,pts)
    def decide(self,key,pts,decision="approve"):
        self.ledger.decide(key,decision+":"+key,99,decision,1,staff_ids={99},
                           active_recipient_ids=set(pts),approved_policy_versions={"test-policy"},
                           reason="Audit correction" if decision=="reverse" else "")

    def test_grace_then_repeat_immediate_and_audit_retained(self):
        before=self.left-timedelta(hours=1)
        joined=self.left+timedelta(hours=48)
        self.approve("drop",before,"drops",{10:150,20:150})
        self.approve("pet",before,"pets",{10:100})
        self.approve("kit",before,"cosmetics",{10:75})
        self.approve("achievement:infernal_cape:10",before,"progression",{10:100})
        self.approve("pb:old",before,"progression",{10:50})
        self.approve("event:old",before,"events",{10:20})
        self.approve("old:pending",before,"drops",{10:30},pending=True)
        self.assertEqual(self.episode(self.left,joined),"grace")
        self.assertEqual(self.ledger.totals(10)["points"],495)
        self.assertEqual(self.episode(self.left,joined),"duplicate")
        later=joined+timedelta(hours=2)
        cutoff=later+timedelta(minutes=1)
        self.assertEqual(self.episode(later,cutoff),"reset")
        self.assertEqual(self.episode(later,cutoff),"duplicate")
        self.decide("old:pending",{10:30}) # late approval must not restore earned pre-reset CP
        self.approve("new",cutoff,"drops",{10:40})
        self.assertEqual(self.ledger.totals(10)["points"],215)
        self.assertEqual(self.ledger.totals(20)["points"],150)
        p=ContributionReports(self.ledger).profile(10,self.snapshot,now=self.now)
        self.assertEqual((p["lifetime"],p["monthly"]),(215,40))
        self.decide("kit",{10:75},"reverse")
        self.assertEqual(self.ledger.totals(10)["points"],140)
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_rejoin_episodes").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],10)

    def test_first_over_48h_and_invalid_evidence(self):
        self.approve("drop",self.left-timedelta(seconds=1),"drops",{10:10})
        with self.assertRaises(ValueError):
            self.episode(self.left,self.left+timedelta(hours=49),verified_member_wide=False)
        with self.assertRaises(ValueError):
            self.episode(self.left,self.left+timedelta(hours=49),wom_id=2)
        with self.assertRaises(ValueError):
            self.episode(self.left-timedelta(seconds=1),self.left+timedelta(hours=49))
        joined=self.left+timedelta(hours=48,seconds=1)
        self.assertEqual(self.episode(self.left,joined),"reset")
        self.assertEqual(self.ledger.totals(10)["points"],0)
        with self.assertRaises(ValueError):
            self.episode(self.left,joined,evidence_ref="conflicting")
        with self.assertRaises(ValueError):
            self.episode(self.left+timedelta(hours=1),joined+timedelta(hours=1))
