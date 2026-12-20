import tempfile
import unittest
from pathlib import Path
from datetime import datetime,timezone
from contributions_manual_web import build_packet,configuration,signed_packet,URL
from contributions_manual_achievement import AchievementClaims
from contributions_evidence_archive import Screenshot
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID
from contributions_review_ledger import ReviewLedger
from contributions_trial_projection import ReadOnlyLedger
from contributions_reports import ContributionReports

class ManualWebTests(unittest.TestCase):
    def test_only_current_members_verified_positive_and_ledger_precedence(self):
        now=1000000000
        stamp=datetime.fromtimestamp(now,timezone.utc)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            archive=AchievementClaims(p/"manual.sqlite")
            ledger=ReviewLedger(p/"review.sqlite3")
            snapshot=MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":now,"complete":True,"roster":[{"wom_id":1,"rsn":"One"},{"wom_id":2,"rsn":"Two"}],
            "links":[{"discord_id":10,"wom_id":1,"primary":True},{"discord_id":20,"wom_id":2,"primary":True}],
            "active_discord_ids":[10],"trial_discord_ids":[20],"ineligible_wom_ids":[]},now=now)
            proof=[Screenshot("image/png",b"\x89PNG\r\n\x1a\nfixture")]
            for did,item in ((10,"ancient fabric"),(10,"radiant oathplate"),(20,"radiant oathplate")):
                c,_=archive.submit(snapshot,did,item,proof,now=now)
                archive.decide(c["event_key"],c["revision"],reviewer=99,staff_ids={99},decision="verified",reason="",snapshot=snapshot,now=now)
            ledger.submit("achievement:radiant_oathplate:10",10,"cosmetics",stamp,{10:200},"test","fixture")
            reports=ContributionReports(ReadOnlyLedger(p/"review.sqlite3"))
            before=(p/"manual.sqlite").read_bytes(),(p/"review.sqlite3").read_bytes()
            packet=build_packet(p/"manual.sqlite",reports,snapshot,now=now)
            self.assertEqual(packet["schema_version"],4)
            self.assertEqual(packet["rows"],[{"discord_id":10,"wom_id":1,"states":{"ancient fabric":"verified","radiant oathplate":"held"},"proof_states":{"ancient fabric":"verified","radiant oathplate":"verified"},"noncanonical_holds":0}])
            self.assertEqual(before,((p/"manual.sqlite").read_bytes(),(p/"review.sqlite3").read_bytes()))
            raw,sig=signed_packet(packet,b"a"*32)
            self.assertNotIn(b"fixture",raw)
            self.assertNotIn(b"reviewer",raw)
            self.assertEqual(len(sig),64)
            ledger.decide("achievement:radiant_oathplate:10","approve:radiant",99,"approve",1,staff_ids={99},active_recipient_ids={10},approved_policy_versions={"test"})
            packet=build_packet(p/"manual.sqlite",reports,snapshot,now=now)
            self.assertEqual(packet["rows"][0]["states"]["radiant oathplate"],"approved")
            self.assertEqual(packet["rows"][0]["proof_states"]["radiant oathplate"],"verified")
            ledger.decide("achievement:radiant_oathplate:10","reverse:radiant",99,"reverse",1,staff_ids={99},active_recipient_ids={10},reason="fixture reversal")
            packet=build_packet(p/"manual.sqlite",reports,snapshot,now=now)
            self.assertEqual(packet["rows"][0]["states"]["radiant oathplate"],"held")

    def test_disabled_and_separate_key(self):
        self.assertIsNone(configuration({},"/tmp"))
        cfg={"CP_MANUAL_WEB_ENABLED":"true","CP_MANUAL_ACHIEVEMENTS_ENABLED":"true","CP_MANUAL_WEB_URL":URL,"CP_MANUAL_WEB_TOKEN":"a"*64}
        self.assertIsNotNone(configuration(cfg,"/tmp"))
        with self.assertRaises(ValueError):
            configuration(cfg|{"CP_TRIAL_PROJECTION_TOKEN":"a"*64},"/tmp")

    def test_full_permanent_catalogue_net_credits_exclude_recurring_points(self):
        now=1000000000
        stamp=datetime.fromtimestamp(now,timezone.utc)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            AchievementClaims(p/"manual.sqlite")
            ledger=ReviewLedger(p/"review.sqlite3")
            snapshot=MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
                "generated_at":now,"complete":True,"roster":[{"wom_id":1,"rsn":"One"}],
                "links":[{"discord_id":10,"wom_id":1,"primary":True}],
                "active_discord_ids":[10],"trial_discord_ids":[],"ineligible_wom_ids":[]},now=now)
            for key,category,points,approve in (
                ("achievement:master_ca:10","progression",500,True),
                ("achievement:grandmaster_ca:10","progression",1000,False),
                ("achievement:menaphite_ornament_kit:10","cosmetics",75,True),
                ("achievement:dizanas_quiver:10","cosmetics",100,True),
                ("achievement:pvm_pet:10","progression",100,True),
                ("achievement:metamorphic_dust:10","cosmetics",75,True),
                ("achievement:sanguine_dust:10","cosmetics",75,True),
                ("drop:fixture","drops",250,True),
            ):
                ledger.submit(key,10,category,stamp,{10:points},"test","fixture")
                if approve:
                    ledger.decide(key,"approve:"+key,99,"approve",1,staff_ids={99},active_recipient_ids={10},approved_policy_versions={"test"})
            before=(p/"review.sqlite3").read_bytes()
            reports=ContributionReports(ReadOnlyLedger(p/"review.sqlite3"))
            packet=build_packet(p/"manual.sqlite",reports,snapshot,now=now)
            self.assertEqual(packet["rows"][0]["states"],{
                "master ca":"approved","grandmaster ca":"held","menaphite ornament kit":"held","dizana's quiver":"approved"})
            self.assertEqual(packet["rows"][0]["proof_states"],{})
            self.assertEqual(packet["ledger_audit"]["canonical"],4)
            self.assertEqual(packet["ledger_audit"]["excluded"],3)
            self.assertEqual(packet["ledger_audit"]["other"],1)
            self.assertEqual(packet["ledger_audit"]["integrity_issues"],0)
            self.assertEqual(before,(p/"review.sqlite3").read_bytes())


