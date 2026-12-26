import datetime as dt
import unittest
from unittest.mock import patch
from contributions_policy import GUILD_ID,stamp
from contributions_rejoin_transport import validate_document
from cp_rejoin_probe import settings,summarize,probe

class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.now=dt.datetime(2026,12,22,tzinfo=dt.timezone.utc)
        self.at=int(self.now.timestamp())
        self.left=dt.datetime(2026,12,18,6,tzinfo=dt.timezone.utc)
        self.nonce="a"*32
        self.document={"schema_version":3,"guild_id":GUILD_ID,"group_id":25802,
            "nonce":self.nonce,"generated_at":self.at,"captured_at":stamp(self.now-dt.timedelta(seconds=30)),
            "complete":True,"held_members":1,"hold_reasons":{"ambiguous_link_ownership":1},
            "recorded_bindings":4,"departures":[],"episodes":[self.row(10,101,0,48),self.row(10,101,49,1),self.row(20,102,0,49)]}
    def row(self,did,wid,offset,gap):
        left=self.left+dt.timedelta(hours=offset)
        return {"discord_id":did,"wom_id":wid,"departed_at":stamp(left),
                "rejoined_at":stamp(left+dt.timedelta(hours=gap)),
                "evidence_ref":f"sync:wom-rejoin:{GUILD_ID}:{did}:{wid}:{stamp(left)}"}
    def test_read_only_summary_and_exact_grace(self):
        histories=validate_document(self.document,self.nonce,self.at)
        result=summarize(histories,self.document)
        self.assertEqual((result["first_grace"],result["first_over_48h"],result["repeat_rejoins"]),(1,1,1))
        self.assertEqual((result["verified_members"],result["verified_episodes"],result["balance_writes"]),(2,3,0))
        self.assertEqual(result["recorded_bindings"],4)
    def departure(self,did,wid,offset,verified_gap):
        left=self.left+dt.timedelta(hours=offset)
        return {"discord_id":did,"wom_id":wid,"departed_at":stamp(left),
                "verified_at":stamp(left+dt.timedelta(hours=verified_gap)),
                "account_ids":[wid],"account_events":[[wid,stamp(left)]],
                "evidence_ref":f"sync:wom-departure:{GUILD_ID}:{did}:{wid}:{stamp(left)}"}
    def test_departures_are_historical_not_current_absence_or_writes(self):
        d=dict(self.document,departures=[self.departure(10,101,0,1),self.departure(10,101,51,1),
                  self.departure(30,103,0,48),self.departure(40,104,0,49)])
        result=summarize(validate_document(d,self.nonce,self.at),d)
        self.assertEqual((result["completed_departure_receipts"],result["unmatched_departure_receipts"]),(1,3))
        self.assertEqual((result["first_awaiting_grace_evidence"],result["first_grace_expiry_candidates"],
                          result["repeat_departure_candidates"]),(1,1,1))
        self.assertFalse(result["current_absence_inferred"])
        self.assertEqual(result["balance_writes"],0)
        d["departures"].append(self.departure(40,104,60,1))
        result=summarize(validate_document(d,self.nonce,self.at),d)
        self.assertEqual(result["departure_history_conflicts"],1)
        self.assertEqual(result["first_grace_expiry_candidates"],0)
    def test_reject_inconsistent_aggregate_and_freshness(self):
        for bad in (dict(self.document,held_members=2),dict(self.document,hold_reasons={"unexpected":1}),
                    dict(self.document,recorded_bindings=True),dict(self.document,nonce="b"*32),
                    dict(self.document,generated_at=self.at-31),dict(self.document,captured_at=stamp(self.now-dt.timedelta(hours=3)))):
            with self.assertRaises(ValueError):
                validate_document(bad,self.nonce,self.at)
    def test_legacy_transport_compatible_but_probe_requires_diagnostics(self):
        old={key:value for key,value in self.document.items() if key not in {"recorded_bindings","hold_reasons","departures"}}
        old["schema_version"]=1
        histories=validate_document(old,self.nonce,self.at)
        with self.assertRaises(ValueError):
            summarize(histories,old)
        v2={k:v for k,v in self.document.items() if k!="departures"}
        v2["schema_version"]=2
        with self.assertRaises(ValueError):summarize(validate_document(v2,self.nonce,self.at),v2)
    def test_off_by_default_and_import_guard(self):
        self.assertIsNone(settings({}))
        with self.assertRaises(ValueError):
            settings({"CP_REJOIN_PROBE_ENABLED":"true","CP_REJOIN_IMPORT_ENABLED":"true"})
        with self.assertRaises(ValueError):
            settings({"CP_REJOIN_PROBE_ENABLED":"true"})
    def test_probe_checks_both_negative_cases_before_read(self):
        histories=validate_document(self.document,self.nonce,self.at)
        with patch("cp_rejoin_probe.check_rejection") as reject,patch("cp_rejoin_probe.fetch_document_details",return_value=(histories,self.document)) as fetch:
            self.assertEqual(probe("https://example.invalid","test")["balance_writes"],0)
            self.assertEqual([call.args[2] for call in reject.call_args_list],[404,400])
            fetch.assert_called_once_with("https://example.invalid","test",version=3)
        with patch("cp_rejoin_probe.check_rejection",side_effect=ValueError),patch("cp_rejoin_probe.fetch_document_details") as fetch:
            with self.assertRaises(ValueError):
                probe("https://example.invalid","test")
            fetch.assert_not_called()
