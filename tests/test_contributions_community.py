import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone, timedelta
from pathlib import Path
from contributions_community import VerifiedCommunityEvent, queue_community
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID
from contributions_review_ledger import ReviewLedger

class CommunityTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger=ReviewLedger(Path(tmp.name)/"review.sqlite3")
        self.at=datetime(2026,12,14,14,tzinfo=timezone.utc)
        self.now=int(self.at.timestamp())
        self.launch=self.at-timedelta(days=10)
        self.snapshot=MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":self.now,"complete":True,
            "roster":[{"wom_id":1,"rsn":"Main"},{"wom_id":2,"rsn":"Alt"},{"wom_id":3,"rsn":"Trial"}],
            "links":[{"wom_id":1,"discord_id":10,"primary":True},{"wom_id":2,"discord_id":10,"primary":False},
                     {"wom_id":3,"discord_id":20,"primary":True}],
            "active_discord_ids":[10],"trial_discord_ids":[20],"ineligible_wom_ids":[]},now=self.now)
        self.event=VerifiedCommunityEvent("event:1","geotw_attendance",1,self.at,"fixture:proof",True,True,attestor_id=99)

    def queue(self,event=None):
        return queue_community(self.ledger,event or self.event,self.snapshot,now=self.now,launch_at=self.launch)

    def test_canonical_attendance_replay_and_alt(self):
        result=self.queue()
        self.assertEqual(result["points"],20)
        self.assertEqual(self.queue(replace(self.event,activity="standard_event_attendance",wom_id=2)),result)
        self.assertEqual(self.ledger.totals(10)["points"],0)

    def test_bingo_and_tournament_reward_replacement(self):
        bingo=replace(self.event,activity="bingo",placement=1,mvp=True,wom_id=3)
        self.assertEqual(self.queue(bingo)["points"],650)
        tournament=replace(self.event,activity="tournament",won=True)
        self.assertEqual(self.queue(tournament)["points"],100)

    def test_monthly_boost_canonical_key_and_conflict(self):
        boost=replace(self.event,activity="server_boost")
        self.assertEqual(self.queue(boost)["points"],50)
        self.assertEqual(self.queue(replace(boost,event_id="event:2")),self.queue(boost))
        with self.assertRaises(ValueError):
            self.queue(replace(boost,evidence_ref="different"))

    def test_historical_rewards_and_self_attestation_excluded(self):
        historical=replace(self.event,occurred_at=self.launch-timedelta(days=1))
        self.assertEqual(self.queue(historical)["status"],"historical_excluded")
        with self.assertRaises(PermissionError):
            self.queue(replace(self.event,attestor_id=10))

    def test_one_referral_for_full_member_only(self):
        referral=replace(self.event,activity="successful_recruitment",event_id="recruit:10",wom_id=3)
        self.assertEqual(self.queue(referral)["points"],50)
        with self.assertRaises(ValueError):
            self.queue(replace(referral,event_id="recruit:20",wom_id=1))
        with self.assertRaises(ValueError):
            self.queue(replace(referral,wom_id=1))

    def test_unverified_and_future_fail_closed(self):
        self.assertEqual(self.queue(replace(self.event,verified_evidence=False))["status"],"needs_review")
        self.assertEqual(self.queue(replace(self.event,wom_id=99))["status"],"membership_unresolved")
        with self.assertRaises(ValueError):
            self.queue(replace(self.event,occurred_at=self.at+timedelta(seconds=1)))
