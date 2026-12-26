"""Crash/replay regressions for the dormant approved-policy skill grant writer."""
import asyncio
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as S
from unittest.mock import AsyncMock

from contributions_policy import GUILD_ID
from contributions_ranking_preview import load_draft
from contributions_skill_review import digest, SKILL_ROLE_IDS, REVIEW_TTL
from contributions_skill_grant_journal import SkillGrantIntent, SkillGrantJournal, SkillGrantExecutor
from novus_roles import STAFF_IDS, MEMBER_ROLE_ID, VERIFIED_ROLE_ID, TRIAL_MEMBER_ROLE_ID


class GrantJournalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"skill-grants.sqlite3"
        self.policy=load_draft()
        # A synthetic approved policy tests the activation boundary. No actual
        # approved document or deployment credential is committed.
        self.policy["version"]="test-approved-skill"
        self.policy["approved"]=True
        self.policy["activation"]["promote"]=True
        self.version=self.policy["version"]
        self.pin=digest(self.policy)
        self.journal=self.reopen()
        self.time=datetime.now(timezone.utc)
        self.env={"CP_MEMBERSHIP_APPROVAL_ENABLED":"true","CP_SKILL_GRANTS_ENABLED":"true"}
        self.guild=S(id=GUILD_ID,me=S(top_role=10,guild_permissions=S(manage_roles=True)),owner_id=999)
        self.staff=S(id=99,bot=False,guild=self.guild,roles=[S(id=min(STAFF_IDS))])
        self.member=S(id=10,bot=False,guild=self.guild,top_role=1,
            roles=[S(id=MEMBER_ROLE_ID),S(id=VERIFIED_ROLE_ID)],remove_roles=AsyncMock())
        self.roles={rid:S(id=rid,managed=False,is_assignable=lambda:True) for rid in SKILL_ROLE_IDS.values()}
        self.guild.get_role=self.roles.get
        async def fetch(did):
            return {10:self.member,99:self.staff}[did]
        async def add(role,**kwargs):
            self.member.roles.append(role)
        self.guild.fetch_member=AsyncMock(side_effect=fetch)
        self.member.add_roles=AsyncMock(side_effect=add)
        async def revalidate(guild,intent):
            return intent
        self.revalidate=AsyncMock(side_effect=revalidate)
        self.executor=self.writer(self.journal)

    def reopen(self):
        return SkillGrantJournal(self.path,approved_policy_digests={self.version:self.pin},
            approved_policy_documents={self.version:self.policy})

    def writer(self,journal):
        return SkillGrantExecutor(journal,self.revalidate,environ=self.env,clock=lambda:self.time)

    def now(self):
        return int(self.time.timestamp())

    def intent(self,action=100,rank="master"):
        gate=next(g for g in self.policy["skill_gates"] if g["rank"]==rank)
        n={"challenger":4,"vanguard":7,"paragon":10,"master":1,"grandmaster":1}[rank]
        return SkillGrantIntent(action,GUILD_ID,10,99,rank,self.version,self.pin,"b"*64,self.now(),
            1,4000,gate["points"],12,gate["months"],tuple(range(1,n+1)))

    async def test_recovery_scan_never_replays_or_releases_reserved(self):
        from contributions_skill_recovery import SkillGrantRecovery
        intent=self.intent()
        self.journal.reserve(intent,now=self.now())
        env={"CP_SKILL_RECOVERY_ENABLED":"true"}
        recovery=SkillGrantRecovery(SkillGrantJournal(self.path),clock=lambda:self.time,environ=env)
        self.time+=timedelta(minutes=3)
        self.assertEqual((await recovery.cycle(self.guild))["reserved"],1)
        self.assertEqual(self.journal.get(100).state,"reserved")
        self.guild.fetch_member.assert_not_awaited()
        self.assertEqual(self.journal.member_records(GUILD_ID,10)[0].intent,intent)
        self.assertEqual(self.journal.pending_recovery(),())
        self.member.add_roles.assert_not_awaited()

    async def test_recovery_scans_ambiguous_dispatch_and_observes_presence(self):
        from contributions_skill_recovery import SkillGrantRecovery
        intent=self.intent()
        self.journal.reserve(intent,now=self.now())
        self.journal.claim_dispatch(100,now=self.now())
        env={"CP_SKILL_RECOVERY_ENABLED":"true"}
        recovery=SkillGrantRecovery(SkillGrantJournal(self.path),clock=lambda:self.time,environ=env)
        self.assertEqual((await recovery.cycle(self.guild))["dispatching"],1)
        self.guild.fetch_member.assert_not_awaited()
        self.time+=timedelta(minutes=3)
        self.assertEqual((await recovery.cycle(self.guild))["uncertain"],1)
        self.assertEqual(self.journal.pending_recovery(after=99,limit=1)[0].state,"uncertain")
        self.assertEqual(self.journal.pending_recovery(after=100),())
        self.member.roles.append(self.roles[intent.role_id])
        self.time+=timedelta(minutes=3)
        self.assertEqual((await recovery.cycle(self.guild))["uncertain"],0)
        self.assertEqual(self.journal.get(100).state,"confirmed_present")
        self.member.add_roles.assert_not_awaited()
        self.member.remove_roles.assert_not_awaited()
        env["CP_SKILL_RECOVERY_ENABLED"]="false"
        self.assertIsNone(await recovery.cycle(self.guild))

    async def test_exact_approved_policy_required_and_draft_rejected(self):
        intent=self.intent()
        no_policy=SkillGrantJournal(self.path)
        with self.assertRaises(PermissionError):
            no_policy.reserve(intent,now=self.now())
        with self.assertRaises(ValueError):
            SkillGrantJournal(self.path,approved_policy_digests={self.version:self.pin})
        with self.assertRaises(ValueError):
            SkillGrantJournal(self.path,approved_policy_digests={self.version:"a"*64},
                approved_policy_documents={self.version:self.policy})
        with self.assertRaises(ValueError):
            replace(intent,policy_version="council-draft-2026-12-14")
        with self.assertRaises(PermissionError):
            self.journal.reserve(replace(intent,required_cp=1),now=self.now())
        with self.assertRaises(PermissionError):
            await self.executor.execute(self.guild,S(confirmed=True,authorizes_role_change=False))
        self.env["CP_SKILL_GRANTS_ENABLED"]="false"
        with self.assertRaises(PermissionError):
            await self.executor.execute(self.guild,intent)
        self.member.add_roles.assert_not_awaited()
        self.assertIsNone(self.journal.get(intent.action_id))

    async def test_grant_once_and_duplicate_action_or_rank_never_redispatches(self):
        intent=self.intent()
        a=await self.executor.execute(self.guild,intent)
        self.assertEqual(a.state,"confirmed_present")
        self.assertEqual((await self.executor.execute(self.guild,intent)).intent.action_id,intent.action_id)
        other=await self.executor.execute(self.guild,self.intent(action=101))
        self.assertEqual(other.intent.action_id,intent.action_id)
        self.member.add_roles.assert_awaited_once_with(self.roles[intent.role_id],
            reason="Novus approved skill review 100",atomic=True)
        self.member.remove_roles.assert_not_awaited()
        history=self.reopen().history(100)
        self.assertEqual([h["new_state"] for h in history],["reserved","dispatching","confirmed_present"])
        self.assertEqual(history[-1]["detail"],"role_observed_present")
        with self.assertRaisesRegex(ValueError,"Conflicting"):
            await self.executor.execute(self.guild,replace(intent,review_fingerprint="c"*64))

    async def test_discord_accepted_then_connection_exception_no_duplicate(self):
        intent=self.intent()
        async def ambiguous(role,**kwargs):
            self.member.roles.append(role)
            raise TimeoutError("response lost")
        self.member.add_roles.side_effect=ambiguous
        record=await self.executor.execute(self.guild,intent)
        self.assertEqual(record.state,"confirmed_present")
        self.assertEqual((await self.writer(self.reopen()).execute(self.guild,intent)).state,"confirmed_present")
        self.member.add_roles.assert_awaited_once()

    async def test_restart_after_discord_accepts_before_commit(self):
        intent=self.intent()
        async def crash(role,**kwargs):
            self.member.roles.append(role)
            raise asyncio.CancelledError()
        self.member.add_roles.side_effect=crash
        with self.assertRaises(asyncio.CancelledError):
            await self.executor.execute(self.guild,intent)
        restarted=self.reopen()
        self.assertEqual(restarted.get(100).state,"dispatching")
        executor=self.writer(restarted)
        self.env["CP_SKILL_GRANTS_ENABLED"]="false"
        recovered=await executor.reconcile(self.guild,100)
        self.assertEqual(recovered.state,"confirmed_present")
        self.env["CP_SKILL_GRANTS_ENABLED"]="true"
        self.assertEqual((await executor.execute(self.guild,intent)).state,"confirmed_present")
        self.member.add_roles.assert_awaited_once()

    async def test_restart_before_request_or_absent_after_uncertain_never_retries(self):
        intent=self.intent()
        self.journal.reserve(intent,now=self.now())
        self.journal.claim_dispatch(100,now=self.now())
        executor=self.writer(self.reopen())
        self.assertEqual((await executor.reconcile(self.guild,100)).state,"uncertain")
        self.assertEqual((await executor.execute(self.guild,intent)).state,"uncertain")
        self.assertEqual((await executor.execute(self.guild,self.intent(101,"grandmaster"))).intent.action_id,100)
        self.member.add_roles.assert_not_awaited()
        self.assertEqual([r["new_state"] for r in self.journal.history(100)],
            ["reserved","dispatching","uncertain"])
        self.member.roles.append(self.roles[intent.role_id])
        self.assertEqual((await executor.reconcile(self.guild,100)).state,"confirmed_present")
        self.member.add_roles.assert_not_awaited()

    async def test_concurrent_different_rank_reservations_only_one_writer(self):
        first=self.intent(100,"master")
        second=self.intent(101,"grandmaster")
        a,b=await asyncio.gather(asyncio.to_thread(self.journal.reserve,first,now=self.now()),
            asyncio.to_thread(self.reopen().reserve,second,now=self.now()))
        self.assertEqual(sum((a[0],b[0])),1)
        self.assertEqual(a[1].intent.action_id,b[1].intent.action_id)

    async def test_preexisting_role_not_misreported_as_bot_grant(self):
        intent=self.intent()
        self.member.roles.append(self.roles[intent.role_id])
        record=await self.executor.execute(self.guild,intent)
        self.assertEqual(record.state,"already_present")
        self.assertNotIn("dispatching",[r["new_state"] for r in self.journal.history(100)])
        self.member.add_roles.assert_not_awaited()

    async def test_fresh_revalidation_staff_trial_higher_rank_and_hierarchy(self):
        intent=self.intent(100)
        self.revalidate.side_effect=lambda guild,value:replace(value,reviewed_cp=3999)
        self.assertEqual((await self.executor.execute(self.guild,intent)).state,"cancelled")
        self.revalidate.side_effect=lambda guild,value:value
        self.staff.roles=[]
        self.assertEqual((await self.executor.execute(self.guild,self.intent(101))).state,"cancelled")
        self.staff.roles=[S(id=min(STAFF_IDS))]
        self.member.roles.append(S(id=TRIAL_MEMBER_ROLE_ID))
        self.assertEqual((await self.executor.execute(self.guild,self.intent(102))).state,"cancelled")
        self.member.roles.pop()
        self.member.roles.append(self.roles[SKILL_ROLE_IDS["grandmaster"]])
        self.assertEqual((await self.executor.execute(self.guild,self.intent(103))).state,"cancelled")
        self.member.roles.pop()
        self.member.top_role=10
        self.assertEqual((await self.executor.execute(self.guild,self.intent(104))).state,"cancelled")
        self.member.top_role=1
        self.member.add_roles.assert_not_awaited()
        self.assertEqual((await self.executor.execute(self.guild,self.intent(105))).state,"confirmed_present")

    async def test_expired_review_cannot_reserve_or_claim(self):
        intent=self.intent()
        self.time+=timedelta(seconds=REVIEW_TTL+1)
        with self.assertRaises(PermissionError):
            await self.executor.execute(self.guild,intent)
        fresh=self.intent(101)
        self.journal.reserve(fresh,now=self.now())
        self.time+=timedelta(seconds=REVIEW_TTL+1)
        with self.assertRaises(PermissionError):
            self.journal.claim_dispatch(101,now=self.now())
        self.member.add_roles.assert_not_awaited()

    async def test_dispatch_error_absent_then_readback_unavailable_is_uncertain(self):
        intent=self.intent()
        self.member.add_roles.side_effect=TimeoutError("uncertain")
        self.assertEqual((await self.executor.execute(self.guild,intent)).state,"uncertain")
        self.guild.fetch_member.side_effect=RuntimeError("not available")
        self.assertEqual((await self.executor.reconcile(self.guild,100)).state,"uncertain")
        self.member.add_roles.assert_awaited_once()

    async def test_journal_preserves_approved_receipt_across_policy_unpin(self):
        intent=self.intent()
        await self.executor.execute(self.guild,intent)
        self.assertEqual(SkillGrantJournal(self.path).get(100).intent,intent)
        self.assertEqual(SkillGrantJournal(self.path).get(100).state,"confirmed_present")
