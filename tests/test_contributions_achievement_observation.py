import unittest
from datetime import datetime,timezone
from cp_vecs_profile_pilot import FixtureLedger
from contributions_membership import MembershipSnapshot,GROUP_ID
from contributions_policy import GUILD_ID
from contributions_achievement_observation import stage_ca_snapshot

class CAObservationTests(unittest.TestCase):
    def setUp(self):
        self.now=int(datetime.now(timezone.utc).timestamp())
        self.ledger=FixtureLedger()
        self.addCleanup(self.ledger.close)
        self.doc={"schema_version":2,"guild_id":GUILD_ID,"group_id":GROUP_ID,
            "complete":True,"generated_at":self.now,"active_discord_ids":[10],
            "trial_discord_ids":[],"ineligible_wom_ids":[],
            "roster":[{"wom_id":1,"rsn":"Main"}],
            "links":[{"wom_id":1,"discord_id":10,"primary":True}],
            "rank_evidence":[{"discord_id":10,"current_rank":"duellist",
                "completed_months":1,"held_skill_ranks":[],"ca_tier":"grandmaster","prestige_wom_id":1}]}
    def stage(self,**kwargs):
        args=dict(now=self.now,attestor_id=99,staff_ids={99},verified_evidence=True)
        return stage_ca_snapshot(self.ledger,MembershipSnapshot(self.doc,now=self.now),10,**(args|kwargs))
    def test_stacked_ca_staged_once_without_acquisition_marker(self):
        result=self.stage()
        self.assertEqual([r["points"] for r in result["queued"]],[500,1000])
        self.assertEqual([r["points"] for r in self.stage()["queued"]],[0,0])
        self.assertEqual(self.ledger.totals(10)["points"],0)
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_unlock_acquisitions").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_achievement_observations").fetchone()[0],1)
    def test_master_then_grandmaster_only_stages_increment(self):
        self.doc["rank_evidence"][0]["ca_tier"]="master"
        self.assertEqual([r["points"] for r in self.stage()["queued"]],[500])
        self.doc["rank_evidence"][0]["ca_tier"]="grandmaster"
        self.assertEqual([r["points"] for r in self.stage()["queued"]],[0,1000])
    def test_stale_or_self_attested_evidence_rejected(self):
        with self.assertRaises(PermissionError):
            self.stage(attestor_id=10,staff_ids={10})
        with self.assertRaises(ValueError):
            self.stage(now=self.now+121)
        with self.assertRaises(PermissionError):
            self.stage(verified_evidence=False)
