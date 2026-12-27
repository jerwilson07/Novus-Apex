"""End-to-end approved skill authority tests with real net CP and authenticated evidence objects."""
import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as S
from unittest.mock import AsyncMock

from contributions_approved_skill_authority import ApprovedSkillAuthority
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID
from contributions_ranking_preview import load_draft
from contributions_reports import ContributionReports
from contributions_review_ledger import ReviewLedger
from contributions_skill_grant_journal import SkillGrantJournal
from contributions_skill_review import SkillReviewPreflight, SKILL_ROLE_IDS, REVIEW_TTL, digest
from contributions_tenure_dates import calendar_months, local_date
from diary import CHALLENGES, DiaryEvidence, threshold
from novus_roles import STAFF_IDS, MEMBER_ROLE_ID, VERIFIED_ROLE_ID


class ApprovedAuthorityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root=Path(directory.name)
        self.ledger=ReviewLedger(self.root/"cp.sqlite3")
        self.now=datetime.now(timezone.utc)
        self.effective=date(2020,1,1)
        self.tier="grandmaster"
        self.held=[]
        self.primary=1
        self.env={"CP_MEMBERSHIP_APPROVAL_ENABLED":"true","CP_SKILL_GRANTS_ENABLED":"true"}
        self.guild=S(id=GUILD_ID,me=S(top_role=10,guild_permissions=S(manage_roles=True)),owner_id=1234)
        self.staff=S(id=99,guild=self.guild,bot=False,roles=[S(id=min(STAFF_IDS))])
        self.member=S(id=10,guild=self.guild,bot=False,top_role=1,
            roles=[S(id=MEMBER_ROLE_ID),S(id=VERIFIED_ROLE_ID)],remove_roles=AsyncMock())
        self.roles={rid:S(id=rid,managed=False,is_assignable=lambda:True) for rid in SKILL_ROLE_IDS.values()}
        self.guild.get_role=self.roles.get
        async def fetch(did):
            return {99:self.staff,10:self.member}[did]
        async def add(role,**kwargs):
            self.member.roles.append(role)
            self.held.append(next(rank for rank,rid in SKILL_ROLE_IDS.items() if rid==role.id))
        self.guild.fetch_member=AsyncMock(side_effect=fetch)
        self.member.add_roles=AsyncMock(side_effect=add)
        candidates={}
        for sid,c in enumerate(CHALLENGES,1):
            name,group,category,activity,variant,size,times=c
            candidates[name]={"id":sid,"guild":GUILD_ID,"category":category,"activity":activity,
                "variant":variant,"member_ids":",".join(map(str,range(10,10+size))),
                "ms":threshold(times[2]),"pb_date":"2020-06-01","proof":f"proof-{sid}","reviewer":98}
        self.best=DiaryEvidence(candidates,dict(candidates),
            {"joined":"2020-01-01","effective_joined":"2020-01-01","tenure_eligible":"2020-04-01"},True)
        self.diary=S(best=AsyncMock(return_value=self.best),bridge_ranking_mode=True,
            membership_snapshot=AsyncMock(return_value={"10":self.best.membership}))
        self.loader=AsyncMock(side_effect=self.snapshot)
        self.reader=SkillReviewPreflight(ContributionReports(self.ledger),self.loader,self.diary,clock=lambda:self.now)
        # A deliberately different synthetic approved policy, not the committed draft.
        self.config=load_draft()
        self.config["version"]="test-approved-skill-policy"
        self.config["approved"]=True
        self.config["activation"]["promote"]=True
        for gate in self.config["skill_gates"]:
            gate["points"]+=200
        version=self.config["version"]
        self.journal=SkillGrantJournal(self.root/"grants.sqlite3",
            approved_policy_digests={version:digest(self.config)},approved_policy_documents={version:self.config})
        self.authority=ApprovedSkillAuthority(self.reader,self.journal,version,environ=self.env)
        self.context=AsyncMock(return_value=True)

    def snapshot(self):
        now=int(self.now.timestamp())
        row={"discord_id":10,"current_rank":"duellist","completed_months":calendar_months(self.effective,local_date(self.now)),
             "effective_tenure_date":self.effective.isoformat(),"held_skill_ranks":list(self.held)}
        if self.tier:
            row.update(ca_tier=self.tier,prestige_wom_id=self.primary)
        return MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":now,"complete":True,"roster":[{"wom_id":self.primary,"rsn":"Main"}],
            "links":[{"wom_id":self.primary,"discord_id":10,"primary":True}],
            "active_discord_ids":[10],"trial_discord_ids":[],"ineligible_wom_ids":[],"rank_evidence":[row]},now=now)

    def credit(self,points,key="event:1"):
        self.ledger.submit(key,10,"events",self.now,{10:points},"test-approved","fixture")
        self.ledger.decide(key,"approve:"+key,99,"approve",1,staff_ids={99},
            active_recipient_ids={10},approved_policy_versions={"test-approved"})

    async def preview(self,rank):
        return await self.authority.preview(self.guild,99,10,rank)

    async def grant(self,shown,action=100):
        return await self.authority.confirm_and_grant(self.guild,99,shown,action_id=action,context_guard=self.context)

    async def test_all_five_skill_grants_use_pinned_policy_and_exact_journal_records(self):
        self.credit(4000)
        for idx,rank in enumerate(SKILL_ROLE_IDS):
            with self.subTest(rank=rank):
                shown=await self.preview(rank)
                self.assertEqual(shown.status,"review_required")
                self.assertFalse(shown.authorizes_role_change)
                self.assertEqual(shown.required_cp,next(g["points"] for g in self.config["skill_gates"] if g["rank"]==rank))
                record=await self.grant(shown,100+idx)
                self.assertEqual(record.state,"confirmed_present")
                self.assertEqual(record.intent.review_fingerprint,shown.fingerprint)
                self.assertEqual(record.intent.proof_ids,shown.proof_ids)
                self.assertEqual(record.intent.policy_digest,digest(self.config))
                self.assertEqual([r["new_state"] for r in self.journal.history(100+idx)],
                    ["reserved","dispatching","confirmed_present"])
                replay=await self.grant(shown,100+idx)
                self.assertEqual(replay,record)
        self.assertEqual(self.member.add_roles.await_count,5)
        self.member.remove_roles.assert_not_awaited()
        self.assertEqual(self.ledger.totals(10)["points"],4000)

    async def test_draft_and_approved_thresholds_cannot_be_confused(self):
        self.credit(2000)
        draft=await self.reader.preview(self.guild,99,10,"master")
        self.assertEqual(draft.status,"review_required")
        draft=await self.reader.confirm(self.guild,99,draft)
        approved=await self.preview("master")
        self.assertEqual(approved.required_cp,2200)
        self.assertEqual(approved.status,"not_eligible")
        for shown in (draft,approved,replace(approved,status="review_required",required_cp=2000)):
            with self.assertRaises((PermissionError,ValueError)):
                await self.grant(shown)
        self.assertIsNone(self.journal.get(100))
        self.member.add_roles.assert_not_awaited()

    async def test_remote_mode_must_be_explicit_and_both_local_switches_active(self):
        self.credit(4000)
        shown=await self.preview("master")
        for invalid in (False,None,1,"true"):
            self.diary.bridge_ranking_mode=invalid
            with self.assertRaises(PermissionError):
                await self.grant(shown)
        self.diary.bridge_ranking_mode=True
        self.diary.membership_snapshot.return_value=None
        with self.assertRaises(PermissionError):
            await self.grant(shown)
        self.diary.membership_snapshot.return_value={"10":self.best.membership}
        self.env["CP_MEMBERSHIP_APPROVAL_ENABLED"]="false"
        with self.assertRaises(PermissionError):
            await self.grant(shown)
        self.assertIsNone(self.journal.get(100))
        self.member.add_roles.assert_not_awaited()

    async def test_reversed_cp_and_changed_primary_hold_before_reservation(self):
        self.credit(2200)
        show=await self.preview("master")
        self.primary=2
        with self.assertRaises(ValueError):
            await self.grant(show)
        self.primary=1
        self.ledger.decide("event:1","rev",99,"reverse",1,staff_ids={99},
            active_recipient_ids={10},reason="test reversal")
        with self.assertRaises(PermissionError):
            await self.grant(show)
        self.assertIsNone(self.journal.get(100))
        self.member.add_roles.assert_not_awaited()

    async def test_diary_proof_change_between_confirmation_and_dispatch_cancels_reserved(self):
        self.credit(4000)
        shown=await self.preview("paragon")
        calls=0
        def changing():
            nonlocal calls
            calls+=1
            if calls==2:
                self.best.verified["Inferno"]=dict(self.best.verified["Inferno"],proof="new proof")
            return self.snapshot()
        self.loader.side_effect=changing
        record=await self.grant(shown)
        self.assertEqual(record.state,"cancelled")
        self.member.add_roles.assert_not_awaited()

    async def test_staff_context_change_after_reservation_cancels_before_dispatch(self):
        self.credit(4000)
        shown=await self.preview("master")
        self.context.side_effect=[True,True,True,False]
        record=await self.grant(shown)
        self.assertEqual(record.state,"cancelled")
        self.member.add_roles.assert_not_awaited()
        self.assertEqual([r["new_state"] for r in self.journal.history(100)],["reserved","cancelled"])

    async def test_expiry_and_staff_revocation_block_before_grant(self):
        self.credit(4000)
        shown=await self.preview("master")
        self.staff.roles=[]
        with self.assertRaises(PermissionError):
            await self.grant(shown)
        self.staff.roles=[S(id=min(STAFF_IDS))]
        self.now+=timedelta(seconds=REVIEW_TTL+1)
        with self.assertRaises(PermissionError):
            await self.grant(shown)
        self.member.add_roles.assert_not_awaited()

    async def test_forged_review_fingerprint_cannot_be_granted(self):
        self.credit(4000)
        shown=await self.preview("master")
        with self.assertRaises(ValueError):
            await self.grant(replace(shown,fingerprint="f"*64))
        self.assertIsNone(self.journal.get(100))
        self.member.add_roles.assert_not_awaited()
