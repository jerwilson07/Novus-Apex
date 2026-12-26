import datetime as dt
import tempfile
import unittest
from pathlib import Path
from contributions_policy import GUILD_ID,stamp
from contributions_membership import MembershipSnapshot
from contributions_review_ledger import ReviewLedger
from contributions_rejoin_import import validate_document,ingest,ingest_v3,settings
from contributions_rejoin_transport import validate_departures

class RejoinTransportTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger=ReviewLedger(Path(tmp.name)/"review.sqlite3")
        self.left=dt.datetime(2026,12,18,6,tzinfo=dt.timezone.utc)
        self.now=self.left+dt.timedelta(days=3)
        self.at=int(self.now.timestamp())
        self.nonce="a"*32
        self.snapshot=MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":self.at,"complete":True,"roster":[{"wom_id":101,"rsn":"Main"}],
            "links":[{"wom_id":101,"discord_id":10,"primary":True}],
            "active_discord_ids":[10],"trial_discord_ids":[],"ineligible_wom_ids":[]},now=self.at)
        self.ledger.submit("drop",10,"drops",self.left-dt.timedelta(hours=1),{10:100},"test-policy","fixture")
        self.ledger.decide("drop","approval",99,"approve",1,staff_ids={99},
            active_recipient_ids={10},approved_policy_versions={"test-policy"})
    def row(self,offset,gap,did=10,wid=101):
        left=self.left+dt.timedelta(hours=offset)
        return {"discord_id":did,"wom_id":wid,"departed_at":stamp(left),
                "rejoined_at":stamp(left+dt.timedelta(hours=gap)),
                "evidence_ref":f"sync:wom-rejoin:{GUILD_ID}:{did}:{wid}:{stamp(left)}"}
    def doc(self,rows):
        return {"schema_version":1,"guild_id":GUILD_ID,"group_id":25802,"nonce":self.nonce,
            "generated_at":self.at,"captured_at":stamp(self.now-dt.timedelta(seconds=1)),
            "complete":True,"held_members":2,"episodes":rows}
    def apply(self,rows):
        histories=validate_document(self.doc(rows),self.nonce,self.at)
        return ingest(self.ledger,histories,2,self.snapshot,now=self.now)
    def test_first_grace_repeat_and_replay(self):
        first,repeat=self.row(0,1),self.row(2,1)
        self.assertEqual(self.apply([first])["grace"],1)
        self.assertEqual(self.ledger.totals(10)["points"],100)
        self.assertEqual(self.apply([first,repeat])["reset"],1)
        self.assertEqual(self.ledger.totals(10)["points"],0)
        result=self.apply([first,repeat])
        self.assertEqual((result["duplicate"],result["source_holds"]),(2,2))
        self.assertEqual(self.apply([repeat])["conflicts"],1)
    def test_bad_nonce_stale_and_false_source_never_import(self):
        for bad in (dict(self.doc([self.row(0,1)]),nonce="b"*32),
                    dict(self.doc([self.row(0,1)]),generated_at=self.at-31),
                    dict(self.doc([self.row(0,1)]),complete=False),
                    self.doc([dict(self.row(0,1),evidence_ref="untrusted")]),
                    self.doc([self.row(3,1),self.row(0,1)])):
            with self.assertRaises(ValueError):
                validate_document(bad,self.nonce,self.at)
        self.assertEqual(self.ledger.totals(10)["points"],100)
    def test_ambiguous_identity_and_batch_conflict_hold(self):
        self.assertEqual(self.apply([self.row(0,1,wid=102)])["identity_holds"],1)
        first=self.row(4,1)
        self.apply([first])
        result=self.apply([self.row(0,1),first,self.row(10,1)])
        self.assertEqual(result["conflicts"],1)
        self.assertEqual(self.ledger.totals(10)["points"],100)
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_rejoin_episodes").fetchone()[0],1)
    def test_default_off_and_approval_required(self):
        self.assertIsNone(settings({}))
        with self.assertRaises(ValueError):
            settings({"CP_REJOIN_IMPORT_ENABLED":"true"})
        env={"CP_REJOIN_IMPORT_ENABLED":"true","CP_REJOIN_POLICY_APPROVED":"true",
            "CP_REJOIN_EXPORT_HTTPS_HOST":"sync.up.railway.app",
            "CP_REJOIN_EXPORT_HTTPS_URL":"https://sync.up.railway.app/contributions/rejoin-evidence",
            "CP_REJOIN_EXPORT_TOKEN":"a"*64}
        self.assertEqual(settings(env),(env["CP_REJOIN_EXPORT_HTTPS_URL"],env["CP_REJOIN_EXPORT_TOKEN"]))
        env["CP_COHORT_PILOT_TOKEN"]="a"*64
        with self.assertRaises(ValueError):
            settings(env)

    def departure(self,offset,*,did=10,wid=101):
        left=self.left+dt.timedelta(hours=offset)
        return {"discord_id":did,"wom_id":wid,"departed_at":stamp(left),
            "verified_at":stamp(left+dt.timedelta(minutes=10)),"account_ids":[wid],
            "account_events":[[wid,stamp(left)]],
            "evidence_ref":f"sync:wom-departure:{GUILD_ID}:{did}:{wid}:{stamp(left)}"}
    def doc_v3(self,episodes,departures):
        return dict(self.doc(episodes),schema_version=3,held_members=0,hold_reasons={},
                    recorded_bindings=1,departures=departures)
    def test_departures_validated_separately_from_completed_episodes(self):
        first,second=self.departure(0),self.departure(4)
        document=self.doc_v3([self.row(0,1)],[first,second])
        histories=validate_document(document,self.nonce,self.at)
        receipts=validate_departures(document,self.at,histories)
        self.assertEqual(len(histories[10]),1)
        self.assertEqual(len(receipts[10]),2)
        self.assertEqual(receipts[10][1]["departed_at"],self.left+dt.timedelta(hours=4))
        self.assertEqual(self.ledger.totals(10)["points"],100)
    def test_last_member_account_departure_required(self):
        receipt=self.departure(4)
        receipt["account_ids"]=[101,102]
        receipt["account_events"]=[[101,stamp(self.left)],[102,receipt["departed_at"]]]
        doc=self.doc_v3([],[receipt])
        self.assertEqual(validate_departures(doc,self.at,validate_document(doc,self.nonce,self.at))[10][0]["account_ids"],(101,102))
        receipt["account_events"][1][1]=stamp(self.left)
        with self.assertRaises(ValueError):
            validate_document(doc,self.nonce,self.at)
    def test_malformed_or_conflicting_departures_rejected(self):
        r=self.departure(4)
        for rows in ([r,r],[dict(r,evidence_ref="untrusted")],[dict(r,account_ids=[101,102])],
                     [dict(r,verified_at=stamp(self.now+dt.timedelta(seconds=1)))],
                     [self.departure(4),self.departure(2)],[dict(r,account_ids=[True,101])],
                     [self.departure(4),self.departure(5,wid=102)]):
            with self.subTest(rows=rows),self.assertRaises(ValueError):
                validate_document(self.doc_v3([],rows),self.nonce,self.at)
        with self.assertRaises(ValueError):
            validate_document(self.doc_v3([self.row(0,6)],[r]),self.nonce,self.at)
        self.assertEqual(self.ledger.totals(10)["points"],100)

    def absent_snapshot(self):
        return MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":self.at,"complete":True,"roster":[],"links":[],
            "active_discord_ids":[],"trial_discord_ids":[],"ineligible_wom_ids":[]},now=self.at)
    def apply_v3(self,episodes,departures,snapshot=None):
        document=self.doc_v3(episodes,departures)
        histories=validate_document(document,self.nonce,self.at)
        return ingest_v3(self.ledger,histories,document,snapshot or self.absent_snapshot(),now=self.now)
    def approved(self,key,category,points,at=None):
        self.ledger.submit(key,10,category,at or self.left-dt.timedelta(minutes=1),{10:points},"test-policy","fixture")
        self.ledger.decide(key,"approve:"+key,99,"approve",1,staff_ids={99},
            active_recipient_ids={10},approved_policy_versions={"test-policy"})
    def test_second_departure_resets_while_absent_and_retains_achievements(self):
        self.approved("pet","pets",75)
        self.approved("kit","cosmetics",50)
        self.approved("achievement:infernal_cape:10","progression",100)
        self.approved("pb:old","progression",20)
        first,second=self.departure(0),self.departure(4)
        self.assertEqual(self.apply_v3([self.row(0,1)],[first,second])["reset"],1)
        self.assertEqual(self.ledger.totals(10)["points"],150)
        self.assertEqual(self.apply_v3([self.row(0,1)],[first,second])["duplicate"],2)
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_departure_resets").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],5)
        # Completing the return advances the cutoff to the verified join;
        # a new award at rejoin is retained, never a pre-return award.
        self.approved("during","drops",30,self.left+dt.timedelta(hours=4,minutes=30))
        self.assertEqual(self.apply_v3([self.row(0,1),self.row(4,1)],[first,second],self.snapshot)["reset"],1)
        self.approved("after","drops",40,self.left+dt.timedelta(hours=5))
        self.assertEqual(self.ledger.totals(10)["points"],190)
    def test_grace_expiry_requires_proven_absence_not_wall_clock(self):
        first=self.departure(0)
        self.assertEqual(self.apply_v3([],[first])["awaiting_grace_evidence"],1)
        self.assertEqual(self.ledger.totals(10)["points"],100)
        exactly=dict(first,verified_at=stamp(self.left+dt.timedelta(hours=48)))
        self.assertEqual(self.apply_v3([],[exactly])["awaiting_grace_evidence"],1)
        expired=dict(first,verified_at=stamp(self.left+dt.timedelta(hours=48,seconds=1)))
        self.assertEqual(self.apply_v3([],[expired])["reset"],1)
        self.assertEqual(self.ledger.totals(10)["points"],0)
    def test_first_return_at_48_hours_retains_then_repeat_resets(self):
        first=self.departure(0)
        self.assertEqual(self.apply_v3([self.row(0,48)],[first],self.snapshot)["grace"],1)
        self.assertEqual(self.ledger.totals(10)["points"],100)
        second=self.departure(50)
        self.assertEqual(self.apply_v3([self.row(0,48)],[first,second])["reset"],1)
        self.assertEqual(self.ledger.totals(10)["points"],0)
    def test_missing_return_history_or_identity_conflict_holds_without_writing(self):
        first,second=self.departure(0),self.departure(4)
        self.assertEqual(self.apply_v3([],[first,second])["conflicts"],1)
        self.assertEqual(self.ledger.totals(10)["points"],100)
        wrong=MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":self.at,"complete":True,"roster":[{"wom_id":101,"rsn":"Main"}],
            "links":[{"wom_id":101,"discord_id":20,"primary":True}],
            "active_discord_ids":[20],"trial_discord_ids":[],"ineligible_wom_ids":[]},now=self.at)
        self.assertEqual(self.apply_v3([self.row(0,1)],[first,second],wrong)["conflicts"],1)
        self.assertEqual(self.ledger.totals(10)["points"],100)
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_rejoin_episodes").fetchone()[0],0)
    def test_truncated_history_does_not_reinstate_forfeited_points(self):
        first,second=self.departure(0),self.departure(4)
        self.apply_v3([self.row(0,1)],[first,second])
        self.assertEqual(self.apply_v3([],[second])["conflicts"],1)
        self.assertEqual(self.ledger.totals(10)["points"],0)
