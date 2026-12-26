import unittest
import tempfile
from pathlib import Path
from datetime import datetime,timezone
from copy import deepcopy
from contributions_review_ledger import ReviewLedger
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID
from contributions_published_competitions import queue_published_result

class PublishedCompetitionTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger=ReviewLedger(Path(tmp.name)/"review.sqlite3")
        self.now=2000
        self.snapshot=MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":2000,"complete":True,"roster":[{"wom_id":1,"rsn":"Main"},
            {"wom_id":2,"rsn":"Trial"},{"wom_id":3,"rsn":"Other"}],
            "links":[{"wom_id":1,"discord_id":10,"primary":True},
            {"wom_id":2,"discord_id":20,"primary":True},{"wom_id":3,"discord_id":30,"primary":True}],
            "active_discord_ids":[10,30],"trial_discord_ids":[20],"ineligible_wom_ids":[]},now=2000)
        self.document={"schema_version":1,"group_id":25802,"generated_at":2000,"coverage_complete":True,
            "results":[{"competition_id":42,"activity":"botw","ended_at":datetime.fromtimestamp(1900,timezone.utc).isoformat(),
            "metrics":["zulrah"],"participants":[[1,50],[2,25],[3,25]],"winner_wom_ids":[1],
            "participant_count":4,"complete":True}]}

    def queue(self,**kwargs):
        args={"ledger":self.ledger,"document":self.document,"competition_id":42,"snapshot":self.snapshot,
            "now":self.now,"launch_at":datetime.fromtimestamp(1800,timezone.utc),"content_type":"standard_boss",
            "attestor_id":99,"historical_wom_ids":frozenset({1,2}),"historical_proof":"staff:verified-history"}
        args.update(kwargs)
        return queue_published_result(**args)

    def test_retained_results_and_individual_eligibility(self):
        result=self.queue()
        self.assertEqual([(r["discord_id"],r["points"]) for r in result["queued"]],[(10,50),(20,25)])
        self.assertEqual(result["held"],[{"discord_id":30,"reason":"independent historical eligibility required"}])
        self.assertEqual(self.queue(),result)
        self.assertEqual(self.ledger.totals(10)["points"],0)
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_competition_evidence").fetchone()[0],1)
        with self.assertRaises(PermissionError):
            self.ledger.decide("competition:42:10","attestor:deny",99,"deny",1,
                              staff_ids={99},active_recipient_ids={10},reason="Self review")

    def test_published_minimums_and_review_rederive_exact_kc(self):
        from contributions_published_competitions import pending_competition_proposals,verify_competition_proposal
        for cid,activity,kind,minimum,metrics in (
                (43,"botw","standard_boss",10,["zulrah"]),
                (44,"botw","long_or_wave_boss",10,["sol_heredit"]),
                (45,"rotw","raid",5,["chambers_of_xeric"])):
            with self.subTest(activity=activity,kind=kind):
                doc=deepcopy(self.document)
                doc["results"][0].update(competition_id=cid,activity=activity,metrics=metrics,
                    participants=[[1,minimum+1],[2,minimum],[3,minimum-1]])
                args={"document":doc,"competition_id":cid,"content_type":kind,
                      "historical_wom_ids":frozenset({1,2})}
                result=self.queue(**args)
                self.assertEqual([(r["discord_id"],r["points"]) for r in result["queued"]],
                                 [(10,50),(20,25)])
                self.assertEqual(result["held"],[])
                self.assertEqual(self.queue(**args),result)
                self.assertEqual(pending_competition_proposals(self.ledger,event_key=f"competition:{cid}:30"),[])
                row=pending_competition_proposals(self.ledger,event_key=f"competition:{cid}:20")[0]
                detail=verify_competition_proposal(self.ledger,row,self.snapshot,now=self.now)
                self.assertEqual((detail["gain"],detail["points"],detail["winner"]),(minimum,25,False))
                self.assertEqual(self.ledger.totals(20)["points"],0)

    def test_changed_result_stale_coverage_and_prelaunch(self):
        for field,value in (("coverage_complete",False),("generated_at",1800)):
            doc=deepcopy(self.document)
            doc[field]=value
            with self.assertRaises(ValueError):
                self.queue(document=doc)
        doc=deepcopy(self.document)
        doc["results"][0]["participants"][1][1]=50
        with self.assertRaises(ValueError):
            self.queue(document=doc)
        self.assertEqual(self.queue(launch_at=datetime.fromtimestamp(1950,timezone.utc))["status"],"historical_excluded")
        self.assertEqual(self.ledger.totals(10)["points"],0)

    def test_attestor_recipient_held(self):
        result=self.queue(attestor_id=10)
        self.assertEqual([r["discord_id"] for r in result["queued"]],[20])
        self.assertIn({"discord_id":10,"reason":"independent historical eligibility required"},result["held"])


    def test_review_rederives_reward_and_verifies_integrity(self):
        from contributions_published_competitions import pending_competition_proposals,verify_competition_proposal
        self.queue()
        rows=pending_competition_proposals(self.ledger)
        self.assertEqual(len(rows),2)
        winner=verify_competition_proposal(self.ledger,rows[0],self.snapshot,now=self.now)
        self.assertEqual((winner["gain"],winner["points"],winner["winner"]),(50,50,True))
        forged=dict(rows[0],allocation={10:500})
        with self.assertRaises(ValueError):
            verify_competition_proposal(self.ledger,forged,self.snapshot,now=self.now)
        with self.ledger.transaction() as db:
            db.execute("UPDATE reviewed_competition_evidence SET record_json='{}'")
        with self.assertRaises(ValueError):
            verify_competition_proposal(self.ledger,rows[0],self.snapshot,now=self.now)


    def test_automatic_weekly_capture_retains_changes_without_awarding(self):
        from contributions_published_competitions import observe_published_results
        args={"now":self.now,"launch_at":datetime.fromtimestamp(1800,timezone.utc)}
        result=observe_published_results(self.ledger,self.document,**args)
        self.assertEqual(result["observed"],1)
        self.assertEqual(observe_published_results(self.ledger,self.document,**args)["unchanged"],1)
        changed=deepcopy(self.document)
        changed["results"][0]["participants"][0][1]=51
        self.assertEqual(observe_published_results(self.ledger,changed,**args)["conflicts"],1)
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_weekly_observations").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],0)
        self.assertEqual(self.ledger.totals(10)["points"],0)
        self.assertEqual(observe_published_results(self.ledger,self.document,now=self.now,
            launch_at=datetime.fromtimestamp(1950,timezone.utc))["historical_excluded"],1)
