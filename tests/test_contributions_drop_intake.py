import tempfile
import unittest
from dataclasses import replace
from datetime import datetime,timezone
from pathlib import Path

from contributions_drop_intake import item_choices,manual_claim,dink_claim,queue_verified_claim
from contributions_dink_review import VerifiedDropEvidence
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID
from contributions_review_ledger import ReviewLedger
from dink_feed_ingress import clean_extra


class SharedIntakeTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger=ReviewLedger(Path(tmp.name)/"review.sqlite3")
        self.now=1000
        self.snapshot=MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":1000,"complete":True,"roster":[{"wom_id":1,"rsn":"Main"},{"wom_id":2,"rsn":"Trial"}],
            "links":[{"wom_id":1,"discord_id":11,"primary":True},{"wom_id":2,"discord_id":12,"primary":True}],
            "active_discord_ids":[11],"trial_discord_ids":[12],"ineligible_wom_ids":[]},now=self.now)
        self.source="Chambers of Xeric"
        self.metadata={"type":"LOOT","rsn":"main","wom_id":1,"status":"membership_matched_unverified_origin",
            "extra":clean_extra({"source":self.source,"party":["main","trial","guest"],
            "items":[{"id":20997,"quantity":1,"priceEach":1}],"amascutMetadata":{"teamSize":3}})}
        self.evidence=VerifiedDropEvidence("unique-verified-run",1,self.source,20997,1,
            datetime.fromtimestamp(990,timezone.utc),(("main",1),("trial",2),("guest",None)),
            "fixture:independent-proof",True,True)
        self.prices={"data":{"20997":{"high":300000000,"low":300000000,"highTime":999,"lowTime":998}}}

    def manual(self,**kwargs):
        args=dict(authenticated_discord_id=11,item_id=20997,quantity=1,source=self.source,
                  party=["Main","Trial","Guest"],now=self.now)
        args.update(kwargs)
        return manual_claim(self.snapshot,**args)

    def dink(self,**kwargs):
        args=dict(item_id=20997,now=self.now)
        args.update(kwargs)
        return dink_claim(self.snapshot,self.metadata,**args)

    def submit(self,claim,**kwargs):
        args=dict(verified_encounter=True,attestor_id=99,staff_ids={99},latest_prices=self.prices,
                  now=self.now,launch_at=datetime.fromtimestamp(900,timezone.utc))
        evidence=kwargs.pop("evidence",self.evidence)
        args.update(kwargs)
        return queue_verified_claim(self.ledger,claim,evidence,self.snapshot,**args)

    def test_manual_and_dink_share_one_review_record_and_no_awards(self):
        manual=self.manual()
        dink=self.dink()
        self.assertEqual(manual.item,dink.item)
        self.assertEqual(manual.rsn,"main")
        self.assertEqual(dink.reported_team_size,3)
        first=self.submit(dink)
        self.assertEqual(first["status"],"pending")
        self.assertEqual(first["awards"],{11:150,12:150})
        self.assertEqual(self.submit(manual),first)
        self.assertEqual(self.submit(manual,evidence=replace(self.evidence,evidence_ref="fixture:other"))["status"],
                         "needs_review")
        self.assertEqual(self.ledger.totals(11)["points"],0)
        self.assertEqual(self.ledger.totals(12)["points"],0)
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],1)

    def test_historical_party_membership_and_proof_cannot_be_inferred(self):
        for claim in (self.manual(),self.dink()):
            for evidence in (replace(self.evidence,claimed_reward=False),
                             replace(self.evidence,membership_at_event_verified=False),
                             replace(self.evidence,quantity=2),
                             replace(self.evidence,party=(("main",1),))):
                self.assertEqual(self.submit(claim,evidence=evidence)["status"],"needs_review")
        self.assertEqual(self.submit(self.manual(),attestor_id=11,staff_ids={11})["status"],"needs_review")
        self.assertEqual(self.submit(self.manual(),verified_encounter=False)["status"],"needs_review")
        self.assertEqual(self.submit(self.manual(),now=1121)["status"],"needs_review")
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],0)

    def test_manual_cannot_select_another_member_and_requires_explicit_party(self):
        for args in ({"authenticated_discord_id":99},{"item_id":999999},
                     {"party":None},{"party":["trial"]},{"party":["main","Main"]},{"quantity":True}):
            with self.subTest(args=args),self.assertRaises(ValueError):
                self.manual(**args)
        self.assertEqual(self.manual(authenticated_discord_id=12).wom_id,2)

    def test_dink_malformed_or_conflicting_items_hold(self):
        with self.assertRaises(ValueError):
            self.dink(item_id=21079)
        for raw in ({"items":[{"id":20997,"quantity":1},{"id":20997,"quantity":1}]},
                    {"party":["main","main"]},{"amascutMetadata":{"teamSize":2}},
                    {"items":[{"id":20997,"quantity":True}]}):
            original={"source":self.source,"party":["main","trial","guest"],
                      "items":[{"id":20997,"quantity":1}],"amascutMetadata":{"teamSize":3}}
            extra=clean_extra(dict(original,**raw))
            self.assertTrue(extra["loot_evidence_invalid"])
            with self.assertRaises(ValueError):
                dink_claim(self.snapshot,dict(self.metadata,extra=extra),item_id=20997,now=self.now)
        with self.assertRaises(ValueError):
            dink_claim(self.snapshot,dict(self.metadata,rsn="trial"),item_id=20997,now=self.now)

    def test_autocomplete_uses_canonical_ids_and_capped_exact_variants(self):
        self.assertEqual(item_choices("twisted bow")[0].item_id,20997)
        vestiges=item_choices("vestige")
        self.assertEqual({row.item_id for row in vestiges},{28285,28281,28279,28283})
        self.assertEqual(item_choices("ultor vestige")[0].name,"Ultor vestige")
        self.assertEqual(len(item_choices("")),25)
        self.assertEqual(item_choices("not an item"),())
        with self.assertRaises(ValueError):
            item_choices("",limit=26)
