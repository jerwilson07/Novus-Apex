"""Exercise CP skill review against real committed/reversed ledger entries."""
import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as S
from unittest.mock import AsyncMock

from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID
from contributions_reports import ContributionReports
from contributions_review_ledger import ReviewLedger
from contributions_skill_review import SkillReviewPreflight, SKILL_ROLE_IDS, REVIEW_TTL
from contributions_tenure_dates import calendar_months, local_date
from diary import CHALLENGES, DiaryEvidence, threshold
from novus_roles import STAFF_IDS, MEMBER_ROLE_ID, VERIFIED_ROLE_ID, TRIAL_MEMBER_ROLE_ID


class SkillReviewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger=ReviewLedger(Path(tmp.name)/"review.sqlite3")
        self.now=datetime.now(timezone.utc)
        self.effective=date(2020,1,1)
        self.tier="grandmaster"
        self.held=[]
        self.primary=1
        self.guild=S(id=GUILD_ID)
        self.staff=S(id=99,guild=self.guild,bot=False,roles=[S(id=min(STAFF_IDS))])
        self.member=S(id=10,guild=self.guild,bot=False,
            roles=[S(id=MEMBER_ROLE_ID),S(id=VERIFIED_ROLE_ID)],add_roles=AsyncMock(),remove_roles=AsyncMock())
        async def fetch(mid):
            return {99:self.staff,10:self.member}[mid]
        self.guild.fetch_member=AsyncMock(side_effect=fetch)
        candidates={}
        for sid,c in enumerate(CHALLENGES,1):
            name,group,category,activity,variant,size,times=c
            candidates[name]={"id":sid,"guild":GUILD_ID,"category":category,"activity":activity,
                "variant":variant,"member_ids":",".join(map(str,range(10,10+size))),
                "ms":threshold(times[2]),"pb_date":"2020-06-01","proof":f"proof-{sid}","reviewer":98}
        self.best=DiaryEvidence(candidates,dict(candidates),
            {"joined":"2020-01-01","effective_joined":"2020-01-01","tenure_eligible":"2020-04-01"},True)
        self.diary=S(best=AsyncMock(return_value=self.best),membership_snapshot=AsyncMock())
        self.loader=AsyncMock(side_effect=self.snapshot)
        self.service=SkillReviewPreflight(ContributionReports(self.ledger),self.loader,self.diary,clock=lambda:self.now)

    def snapshot(self):
        now=int(self.now.timestamp())
        row={"discord_id":10,"current_rank":"duellist","completed_months":calendar_months(self.effective,local_date(self.now)),
             "effective_tenure_date":self.effective.isoformat(),"held_skill_ranks":self.held}
        if self.tier:
            row.update(ca_tier=self.tier,prestige_wom_id=self.primary)
        return MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":now,"complete":True,"roster":[{"wom_id":self.primary,"rsn":"Main"}],
            "links":[{"wom_id":self.primary,"discord_id":10,"primary":True}],
            "active_discord_ids":[10],"trial_discord_ids":[],"ineligible_wom_ids":[],"rank_evidence":[row]},now=now)

    def credit(self,points,*,key="event:1",approve=True):
        self.ledger.submit(key,10,"events",self.now,{10:points},"test-approved","fixture")
        if approve:
            self.ledger.decide(key,"approve:"+key,99,"approve",1,staff_ids={99},
                active_recipient_ids={10},approved_policy_versions={"test-approved"})

    async def review(self,rank):
        return await self.service.preview(self.guild,99,10,rank)

    async def test_all_five_ranks_use_real_net_cp_and_exact_evidence(self):
        self.credit(3500)
        for rank,expected,proof_count in (("challenger",1000,4),("vanguard",2000,7),
                ("paragon",3500,10),("master",2000,1),("grandmaster",3500,1)):
            with self.subTest(rank=rank):
                shown=await self.review(rank)
                self.assertEqual(shown.status,"review_required")
                self.assertEqual(shown.required_cp,expected)
                self.assertEqual(shown.reviewed_cp,3500)
                self.assertEqual(len(shown.proof_ids),proof_count)
                confirmed=await self.service.confirm(self.guild,99,shown)
                self.assertTrue(confirmed.confirmed)
                self.assertFalse(confirmed.authorizes_role_change)
                with self.assertRaises(PermissionError):
                    await self.service.confirm(self.guild,99,confirmed)
        self.member.add_roles.assert_not_awaited()
        self.member.remove_roles.assert_not_awaited()
        self.assertEqual(self.ledger.totals(10)["points"],3500)

    async def test_pending_cp_does_not_qualify_and_reversal_invalidates_displayed_review(self):
        self.credit(1999)
        self.credit(1,key="event:2",approve=False)
        self.assertEqual((await self.review("master")).status,"not_eligible")
        self.ledger.decide("event:2","approve:event:2",99,"approve",1,staff_ids={99},
            active_recipient_ids={10},approved_policy_versions={"test-approved"})
        shown=await self.review("master")
        self.assertEqual(shown.status,"review_required")
        self.ledger.decide("event:2","reverse:event:2",99,"reverse",1,staff_ids={99},
            active_recipient_ids={10},reason="Test reversal")
        with self.assertRaisesRegex(ValueError,"changed"):
            await self.service.confirm(self.guild,99,shown)

    async def test_reviewer_departure_self_approval_unverified_member_and_expiry(self):
        self.credit(3500)
        shown=await self.review("master")
        with self.assertRaises(PermissionError):
            await self.service.preview(self.guild,10,10,"master")
        with self.assertRaises(PermissionError):
            await self.service.confirm(self.guild,98,shown)
        saved=self.staff.roles
        self.staff.roles=[]
        with self.assertRaises(PermissionError):
            await self.service.confirm(self.guild,99,shown)
        self.staff.roles=saved
        self.member.roles.append(S(id=TRIAL_MEMBER_ROLE_ID))
        with self.assertRaises(PermissionError):
            await self.service.confirm(self.guild,99,shown)
        self.member.roles.pop()
        self.now+=timedelta(seconds=REVIEW_TTL+1)
        with self.assertRaises(PermissionError):
            await self.service.confirm(self.guild,99,shown)

    async def test_primary_and_proof_changes_even_when_requirements_still_met(self):
        self.credit(3500)
        shown=await self.review("master")
        self.primary=2
        with self.assertRaisesRegex(ValueError,"changed"):
            await self.service.confirm(self.guild,99,shown)
        shown=await self.review("paragon")
        self.best.verified["Inferno"]=dict(self.best.verified["Inferno"],proof="replacement")
        with self.assertRaisesRegex(ValueError,"changed"):
            await self.service.confirm(self.guild,99,shown)

    async def test_tier_and_verified_diary_requirements_not_inferred_from_held_roles(self):
        self.credit(3500)
        self.tier="master"
        self.assertEqual((await self.review("grandmaster")).status,"not_eligible")
        self.best.verified={}
        self.assertEqual((await self.review("challenger")).status,"not_eligible")
        self.best.verified=dict(self.best)
        self.best.proof_review_pending=True
        self.assertEqual((await self.review("paragon")).status,"not_eligible")
        self.best.proof_review_pending=False
        self.best.membership["effective_joined"]="2019-01-01"
        self.assertEqual((await self.review("paragon")).status,"not_eligible")
        self.held=["grandmaster"]
        self.member.roles.append(S(id=SKILL_ROLE_IDS["grandmaster"]))
        self.assertEqual((await self.review("master")).status,"already_held")
        self.held=[]
        with self.assertRaisesRegex(ValueError,"roles differ"):
            await self.review("master")

    async def test_missing_tenure_and_short_tenure_hold(self):
        self.credit(3500)
        self.effective=local_date(self.now)
        self.assertEqual((await self.review("master")).status,"not_eligible")

    async def test_no_forged_noneligible_card_confirmation(self):
        self.credit(1)
        shown=await self.review("master")
        with self.assertRaises(PermissionError):
            await self.service.confirm(self.guild,99,shown)
        with self.assertRaises(ValueError):
            await self.service.confirm(self.guild,99,replace(shown,status="review_required"))

    async def test_stale_snapshot_is_rejected_even_if_it_was_valid_when_created(self):
        snapshot=self.snapshot()
        self.loader.side_effect=None
        self.loader.return_value=snapshot
        self.now+=timedelta(seconds=121)
        with self.assertRaisesRegex(ValueError,"expired"):
            await self.review("master")
