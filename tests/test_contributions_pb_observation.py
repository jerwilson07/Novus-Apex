import tempfile
import unittest
import sqlite3
from pathlib import Path
from datetime import datetime,timezone
from copy import deepcopy
from contributions_policy import GUILD_ID
from contributions_membership import MembershipSnapshot
from contributions_review_ledger import ReviewLedger
from contributions_pb_observation import observe_pb,read_pb_rows

class PBObservationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.ledger=ReviewLedger(self.root/"cp.sqlite3")
        self.now=datetime(2026,12,15,12,tzinfo=timezone.utc)
        self.launch=datetime(2026,12,14,tzinfo=timezone.utc)
        self.snapshot=MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":int(self.now.timestamp()),"complete":True,
            "roster":[{"wom_id":1,"rsn":"Main"},{"wom_id":2,"rsn":"Other"}],
            "links":[{"wom_id":1,"discord_id":10,"primary":True},{"wom_id":2,"discord_id":20,"primary":True}],
            "active_discord_ids":[10],"trial_discord_ids":[20],"ineligible_wom_ids":[]},now=int(self.now.timestamp()))
        self.row={"id":42,"guild":GUILD_ID,"submitter":30,"category":"Raids","activity":"Chambers of Xeric",
            "variant":"Duo","member_ids":"10,20","ms":600000,"pb_date":"2026-12-14","proof":"archive:fixture",
            "status":"approved","reviewer":99,"updated":self.now.isoformat()}

    def observe(self,rows,**kwargs):
        args={"now":int(self.now.timestamp()),"launch_at":self.launch,
              "validate_record":lambda row,ids:"Duo" if len(ids)==2 else None}
        args.update(kwargs)
        return observe_pb(self.ledger,rows,self.snapshot,**args)

    def test_team_observation_and_conflict_never_award_points(self):
        self.assertEqual(self.observe([self.row])["observed"],1)
        self.assertEqual(self.observe([self.row])["unchanged"],1)
        changed=dict(self.row,proof="archive:replacement")
        self.assertEqual(self.observe([changed])["conflicts"],1)
        self.assertEqual(self.observe([dict(changed,status="denied")])["conflicts"],1)
        self.assertEqual(self.observe([])["held"],1)
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_pb_observations").fetchone()[0],3)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],0)
        self.assertEqual(self.ledger.totals(10)["points"],0)

    def test_reject_self_review_unknown_participant_and_unverified_date(self):
        for row in (dict(self.row,reviewer=10),dict(self.row,member_ids="10,999"),
                    dict(self.row,member_ids="10,10"),dict(self.row,ms=1234)):
            self.assertEqual(self.observe([row])["held"],1)
        self.assertEqual(self.observe([dict(self.row,pb_date="2026-12-13")])["historical_excluded"],1)
        self.assertEqual(self.observe([self.row],launch_at=self.launch.replace(hour=12))["held"],1)
        self.assertEqual(self.observe([self.row],validate_record=lambda *_:None)["held"],1)

    def test_source_read_only_and_bounded(self):
        path=self.root/"pb.sqlite3"
        cols=tuple(self.row)
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE submissions("+",".join(cols)+")")
            db.execute("INSERT INTO submissions VALUES ("+",".join("?" for _ in cols)+")",tuple(self.row.values()))
        self.assertEqual(read_pb_rows(path,launch_at=self.launch),[self.row])
        with self.assertRaises(sqlite3.OperationalError):
            read_pb_rows(self.root/"missing.sqlite3",launch_at=self.launch)
