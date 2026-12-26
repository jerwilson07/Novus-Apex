import tempfile
import unittest
from dataclasses import replace
from datetime import datetime,timezone
from pathlib import Path
from contributions_dink_review import VerifiedDropEvidence,queue_catalogued_drop
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID
from contributions_review_ledger import ReviewLedger

class CataloguedDropTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger=ReviewLedger(Path(tmp.name)/"review.sqlite3")
        self.snapshot=MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":1000,"complete":True,"roster":[{"wom_id":1,"rsn":"Main"},{"wom_id":2,"rsn":"Trial"}],
            "links":[{"wom_id":1,"discord_id":11,"primary":True},{"wom_id":2,"discord_id":12,"primary":True}],
            "active_discord_ids":[11],"trial_discord_ids":[12],"ineligible_wom_ids":[]},now=1000)
        self.obs={"rsn":"main","source":"Chambers of Xeric","items":[{"id":20997,"quantity":1}],
                  "party":["main","trial","guest"],"reported_team_size":3}
        self.evidence=VerifiedDropEvidence("verified-run",1,"Chambers of Xeric",20997,1,
            datetime.fromtimestamp(990,timezone.utc),(("main",1),("trial",2),("guest",None)),
            "fixture:proof",True,True)
        self.prices={"data":{"20997":{"high":1000000000,"low":1000000000,"highTime":999,"lowTime":998}}}

    def queue(self,**kw):
        args=dict(ledger=self.ledger,observation=self.obs,evidence=self.evidence,snapshot=self.snapshot,
            source_group="cox",verified_encounter=True,attestor_id=99,staff_ids={99},
            latest_prices=self.prices,now=1000,launch_at=datetime.fromtimestamp(900,timezone.utc))
        args.update(kw)
        return queue_catalogued_drop(**args)

    def test_retained_value_and_person_cap(self):
        first=self.queue()
        self.assertEqual(first["status"],"pending")
        self.assertEqual(first["awards"],{11:250,12:250})
        key=first["event_key"]
        value=self.ledger.drop_valuation(key)
        self.assertEqual(value["effective_gp"],1000000000)
        self.assertEqual(value["point_pool"],1000)
        self.assertEqual(value["team_size"],2)
        self.assertEqual(value["encounter_team_size"],3)
        self.assertEqual(value["clan_party"],[["main",11,1],["trial",12,2]])
        self.assertEqual(len(value["party"]),3)
        self.assertEqual(value["awards"],[[11,250],[12,250]])
        self.assertEqual(self.queue(),first)
        self.assertEqual(self.ledger.totals(11)["points"],0)
        args=dict(channel_id=DROPS_CHANNEL_ID,message_id=123,bot_id=42,original_embed={},archive_ref="archive:test")
        with self.assertRaises(ValueError):
            self.ledger.bind_message(key,1,drop_value_gp=1,**args)
        self.ledger.bind_message(key,1,drop_value_gp=1000000000,**args)
        with self.assertRaises(ValueError):
            self.ledger.decide(key,"approve1",98,"approve",1,staff_ids={98},active_recipient_ids={11,12},
                              approved_policy_versions={first["policy_version"]})

    def test_changed_quote_replay_cannot_replace_snapshot_even_when_cap_unchanged(self):
        key=self.queue()["event_key"]
        with self.assertRaises(ValueError):
            self.queue(latest_prices={"data":{"20997":{"high":1100000000,"low":1100000000,"highTime":999,"lowTime":998}}})
        self.assertEqual(self.ledger.drop_valuation(key)["effective_gp"],1000000000)

    def test_hold_unverified_or_conflicting_inputs(self):
        for kwargs in ({"verified_encounter":False},{"source_group":"tob"},{"attestor_id":11,"staff_ids":{11}},
                       {"attestor_id":12,"staff_ids":{12}},{"staff_ids":set()},{"latest_prices":{}},
                       {"evidence":replace(self.evidence,item_id=21079)}):
            self.assertEqual(self.queue(**kwargs)["status"],"needs_review")
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_drop_valuations").fetchone()[0],0)


    def test_dt2_components_use_actual_completed_item_quotes(self):
        from contributions_component_preview import VESTIGES,AXE_COMPONENTS,AXE_ID
        from contributions_catalogue_review import DT2_COMPONENTS
        for item,completed,price,expected in [
                *[(v,r,120000000,115000000) for v,r in VESTIGES.items()],
                *[(v,AXE_ID,400000000,100000000) for v in AXE_COMPONENTS],
                (28285,VESTIGES[28285],20000000,50000000)]:
            with self.subTest(item=item,price=price):
                source=DT2_COMPONENTS[item][0]
                if source.startswith("The "):
                    source=source.removeprefix("The ")
                e=replace(self.evidence,event_id=f"component-{item}-{price}",source=source,item_id=item,
                          party=(("main",1),))
                obs=dict(self.obs,source=source,items=[{"id":item,"quantity":1}],party=["main"],reported_team_size=1)
                prices={"data":{str(completed):{"high":price,"low":price,"highTime":999,"lowTime":998}}}
                result=self.queue(observation=obs,evidence=e,source_group="dt2",latest_prices=prices)
                self.assertEqual(result["status"],"pending")
                val=self.ledger.drop_valuation(result["event_key"])
                self.assertEqual(val["effective_gp"],expected)
                self.assertEqual(val["quote"]["item_id"],completed)
                self.assertEqual(val["quote"]["gp"],price)
                self.assertEqual(val["component_conversion"]["completed_item_id"],completed)
                self.assertEqual(result["awards"],{11:expected//1000000})
                self.assertEqual(self.queue(observation=obs,evidence=e,source_group="dt2",latest_prices=prices),result)
                self.assertEqual(self.queue(observation=obs,evidence=e,source_group="dt2",latest_prices={})["status"],"needs_review")
                self.assertEqual(self.queue(observation=obs,evidence=e,source_group="cox",latest_prices=prices)["status"],"needs_review")
                wrong=replace(e,source="Wintertodt")
                self.assertEqual(self.queue(observation=dict(obs,source=wrong.source),evidence=wrong,
                                            source_group="dt2",latest_prices=prices)["status"],"needs_review")
        self.assertEqual(self.ledger.totals(11)["points"],0)

    def test_eligible_clan_share_and_private_guest_count(self):
        prices={"data":{"20997":{"high":300000000,"low":300000000,"highTime":999,"lowTime":998}}}
        result=self.queue(latest_prices=prices)
        self.assertEqual(result["awards"],{11:150,12:150})
        record=self.ledger.drop_valuation(result["event_key"])
        self.assertEqual(record["team_size"],2)
        self.assertEqual(record["encounter_team_size"],3)
        self.assertNotIn("guest",[row[0] for row in record["clan_party"]])


    def test_cloth_requires_both_quotes_and_retains_immutable_conversion(self):
        from contributions_component_preview import CLOTH_ID, GAUNTLETS_ID, BRACELET_ID
        source="Doom of Mokhaiotl"
        e=replace(self.evidence,event_id="cloth-test",source=source,item_id=CLOTH_ID,party=(("main",1),))
        obs=dict(self.obs,source=source,items=[{"id":CLOTH_ID,"quantity":1}],party=["main"],reported_team_size=1)
        args=dict(observation=obs,evidence=e,source_group="doom")
        def price(gp,t=999):
            return {"high":gp,"low":gp,"highTime":t,"lowTime":t}
        prices={str(GAUNTLETS_ID):price(100_000_000),str(BRACELET_ID):price(20_000_000)}
        for bad in ({str(CLOTH_ID):price(90_000_000)},
                    {str(GAUNTLETS_ID):price(100_000_000)},
                    {str(BRACELET_ID):price(20_000_000)},
                    dict(prices,**{str(BRACELET_ID):price(20_000_000,1001)}),
                    dict(prices,**{str(GAUNTLETS_ID):price(100_000_000,1001)})):
            self.assertEqual(self.queue(**args,latest_prices={"data":bad})["status"],"needs_review")
        self.assertEqual(self.queue(**dict(args,verified_encounter=False),latest_prices={"data":prices})["status"],"needs_review")
        wrong=replace(e,source="Wintertodt")
        self.assertEqual(self.queue(**dict(args,evidence=wrong,observation=dict(obs,source=wrong.source)),
                                    latest_prices={"data":prices})["status"],"needs_review")
        result=self.queue(**args,latest_prices={"data":prices})
        self.assertEqual(result["awards"],{11:80})
        record=self.ledger.drop_valuation(result["event_key"])
        self.assertEqual(record["effective_gp"],80_000_000)
        self.assertEqual(record["quote"]["item_id"],GAUNTLETS_ID)
        self.assertEqual(record["component_conversion"]["deduction_quote"]["item_id"],BRACELET_ID)
        self.assertEqual(record["component_conversion"]["deduction_quote"]["gp"],20_000_000)
        self.assertEqual(self.queue(**args,latest_prices={"data":prices}),result)
        with self.assertRaises(ValueError):
            self.queue(**args,latest_prices={"data":dict(prices,**{str(BRACELET_ID):price(21_000_000)})})
        floor=self.queue(**dict(args,evidence=replace(e,event_id="cloth-floor")),
                         latest_prices={"data":dict(prices,**{str(GAUNTLETS_ID):price(40_000_000)})})
        self.assertEqual(floor["awards"],{11:50})
        self.assertEqual(self.ledger.totals(11)["points"],0)
