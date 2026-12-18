"""Approved skill authority: re-read evidence, validate a pinned policy, journal one grant.

No approved policy is bundled and no command or runtime is registered here.
The existing draft review remains non-authorizing; only a separate review
from this service can create a durable skill-grant intent.
"""
import os
from dataclasses import dataclass, replace

from contributions_membership import MAX_AGE_SECONDS
from contributions_policy import GUILD_ID, positive_int, utc
from contributions_skill_review import SkillReview, SkillReviewPreflight, REVIEW_TTL, SKILL_ROLE_IDS
from contributions_skill_grant_journal import SkillGrantIntent, SkillGrantJournal, SkillGrantExecutor


@dataclass(frozen=True)
class ApprovedSkillReview(SkillReview):
    policy_digest: str = ""

    # Inherited authorizes_role_change stays False. Only the service can
    # convert a revalidated approved-policy preview into an internal intent.


class ApprovedSkillAuthority:
    def __init__(self,reader,journal,policy_version,*,environ=None):
        if (type(reader) is not SkillReviewPreflight or not isinstance(journal,SkillGrantJournal)
                or policy_version not in journal.pins or policy_version not in journal.gates):
            raise PermissionError("Trusted evidence reader and pinned approved policy required")
        self.reader,self.journal,self.version=reader,journal,policy_version
        self.env=os.environ if environ is None else environ
        self.executor=SkillGrantExecutor(journal,self.revalidate,environ=self.env,clock=reader.clock)

    def now(self):
        return int(utc(self.reader.clock()).timestamp())

    def require_enabled(self):
        if (self.env.get("CP_MEMBERSHIP_APPROVAL_ENABLED")!="true"
                or self.env.get("CP_SKILL_GRANTS_ENABLED")!="true"):
            raise PermissionError("Approved skill grants are disabled")

    async def require_sync_mode(self):
        """Use the independently authenticated private Sync bridge, not an inferred local switch."""
        self.require_enabled()
        diary=self.reader.diary
        if diary is None:
            raise PermissionError("Authoritative Sync mode unavailable")
        members=await diary.membership_snapshot(force=True)
        if not isinstance(members,dict) or getattr(diary,"bridge_ranking_mode",None) is not True:
            raise PermissionError("Sync CP ranking mode not confirmed")
        self.require_enabled()

    async def preview(self,guild,reviewer_id,member_id,rank):
        if getattr(guild,"id",None)!=GUILD_ID or rank not in SKILL_ROLE_IDS:
            raise PermissionError("Novus skill review required")
        await self.require_sync_mode()
        facts=await self.reader.read_facts(guild,reviewer_id,member_id,rank)
        # Re-read mode after proof and CP IO; this also blocks a missing or old bridge.
        await self.require_sync_mode()
        now=self.now()
        if not 0<=now-facts.snapshot_generated_at<=MAX_AGE_SECONDS:
            raise ValueError("Skill evidence expired during review")
        points,months=self.journal.gates[self.version][rank]
        status=("already_held" if facts.already_held else
                "review_required" if (facts.reviewed_cp>=points and facts.completed_months>=months and facts.proof)
                else "not_eligible")
        policy_digest=self.journal.pins[self.version]
        fingerprint=facts.fingerprint(policy_digest,status)
        return ApprovedSkillReview(facts.guild_id,facts.member_id,facts.reviewer_id,rank,self.version,now,
            fingerprint,status,facts.reviewed_cp,points,facts.completed_months,months,bool(facts.proof),
            facts.primary_wom_id,tuple(record[1] for record in facts.proof),policy_digest=policy_digest)

    def _intent(self,shown,action_id,*,issued_at):
        if (type(shown) is not ApprovedSkillReview or shown.policy_version!=self.version
                or shown.policy_digest!=self.journal.pins[self.version] or shown.status!="review_required"
                or shown.confirmed or shown.achievement_verified is not True):
            raise PermissionError("Current approved-policy skill review required; drafts cannot authorize")
        intent=SkillGrantIntent(action_id,shown.guild_id,shown.member_id,shown.reviewer_id,shown.rank,
            shown.policy_version,shown.policy_digest,shown.fingerprint,issued_at,shown.primary_wom_id,
            shown.reviewed_cp,shown.required_cp,shown.completed_months,shown.required_months,shown.proof_ids)
        self.journal.require_policy(intent)
        return intent

    async def revalidate(self,guild,intent):
        """Executor callback: recompute every input; do not extend the original staff review TTL."""
        self.journal.require_policy(intent)
        self.require_enabled()
        if (intent.policy_version!=self.version or getattr(guild,"id",None)!=intent.guild_id
                or not 0<=self.now()-intent.issued_at<=REVIEW_TTL):
            raise PermissionError("Expired or wrong-policy grant intent")
        fresh=await self.preview(guild,intent.reviewer_id,intent.member_id,intent.rank)
        current=self._intent(fresh,intent.action_id,issued_at=intent.issued_at)
        if current!=intent or not 0<=self.now()-intent.issued_at<=REVIEW_TTL:
            raise ValueError("Approved skill evidence changed; refresh staff review")
        return current

    async def confirm_and_grant(self,guild,reviewer_id,shown,*,action_id,context_guard):
        """Confirm the original private staff review and pass it to the journalled executor.

        The calling staff surface must supply a live context guard (for example,
        the original private Diary ticket with the same verified owner). This
        is checked before confirmation, after source IO and before dispatch.
        """
        self.require_enabled()
        if (not positive_int(action_id) or not positive_int(reviewer_id) or not callable(context_guard)
                or type(shown) is not ApprovedSkillReview or shown.reviewer_id!=reviewer_id
                or shown.guild_id!=getattr(guild,"id",None)):
            raise PermissionError("Original approved staff review required")
        intent=self._intent(shown,action_id,issued_at=shown.issued_at)
        if await context_guard() is not True:
            raise PermissionError("Staff review context no longer authorized")
        prior=self.journal.get(action_id)
        if prior is not None:
            if prior.intent!=intent:
                raise ValueError("Conflicting approved review interaction replay")
            # Returning the journal state is observation only. No second request.
            await self.reader._live(guild,reviewer_id,shown.member_id)
            return prior
        await self.revalidate(guild,intent)
        if await context_guard() is not True:
            raise PermissionError("Staff review context changed")
        return await self.executor.execute(guild,intent,authorize_context=context_guard)
