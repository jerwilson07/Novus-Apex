"""Two-stage CP skill review preflight for staff; deliberately no role/CP writes.

Both stages recompute from authenticated current Sync evidence, the committed
CP ledger, and exact verified Diary proof. A confirmed draft review is NOT an
authorization to grant a Discord role. The final writer needs a separately
approved policy and an idempotent durable decision journal.
"""
import asyncio
import hashlib
import json
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone

from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID, positive_int, utc
from contributions_reports import ContributionReports
from contributions_ranking_preview import load_draft, preview_rank
from novus_roles import (
    STAFF_IDS, MEMBER_ROLE_ID, TRIAL_MEMBER_ROLE_ID, VERIFIED_ROLE_ID,
    CLAN_FRIEND_ROLE_ID, DIARY_RANK_IDS,
)

# Canonical CA IDs from Sync's novus_roles registry; never resolve by name.
SKILL_ROLE_IDS = dict(zip(("challenger","vanguard","paragon","master","grandmaster"),
    (*DIARY_RANK_IDS,1537939642366828574,1537939595977695315)))
SKILL_FAMILIES = (("challenger","vanguard","paragon"),("master","grandmaster"))
REVIEW_TTL = 120


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),
        allow_nan=False).encode()).hexdigest()


def live_role_ids(member,guild_id,member_id):
    if (getattr(member,"id",None)!=member_id or getattr(member,"bot",True)
            or getattr(getattr(member,"guild",None),"id",None)!=guild_id):
        raise PermissionError("Live member identity unavailable")
    return frozenset(role.id for role in member.roles)


@dataclass(frozen=True)
class SkillReview:
    guild_id: int
    member_id: int
    reviewer_id: int
    rank: str
    policy_version: str
    issued_at: int
    fingerprint: str
    status: str
    reviewed_cp: int
    required_cp: int
    completed_months: int
    required_months: int
    achievement_verified: bool
    primary_wom_id: int
    proof_ids: tuple
    confirmed: bool = False

    @property
    def authorizes_role_change(self):
        # Never mistake a draft-confirmed preflight for a grant.
        return False


@dataclass(frozen=True)
class SkillReviewFacts:
    """Fresh evidence shared by draft and separately approved policy reviews."""
    guild_id: int
    member_id: int
    reviewer_id: int
    rank: str
    primary_wom_id: int
    effective_date: date
    completed_months: int
    reviewed_cp: int
    held: tuple
    proof: tuple
    already_held: bool
    issued_at: int
    snapshot_generated_at: int

    def fingerprint(self,policy_digest,status):
        return digest({"guild":self.guild_id,"reviewer":self.reviewer_id,"member":self.member_id,
            "rank":self.rank,"policy":policy_digest,"status":status,"primary":self.primary_wom_id,
            "effective":self.effective_date.isoformat(),"months":self.completed_months,"cp":self.reviewed_cp,
            "held":self.held,"proof":self.proof})


async def diary_proof(diary_cog,did,rank,effective_date):
    """Return fingerprints for exactly the required, previously verified PBs."""
    from diary import DiaryEvidence, rank_ready, review_plan, record_fingerprint
    if diary_cog is None:
        return ()
    await diary_cog.membership_snapshot(force=True)
    best=await diary_cog.best(did,resolve_links=False)
    if (not best.snapshot_available or not best.membership
            or best.membership.get("effective_joined")!=effective_date.isoformat()
            or best.verified is None or getattr(best,"proof_review_pending",False)):
        return ()
    tier=SKILL_FAMILIES[0].index(rank)
    if not rank_ready(best,tier):
        return ()
    # Legacy review_plan may use displayed, provisionally eligible proofs.
    # Feed it verified records only; never use a pending staff attestation.
    verified=DiaryEvidence(best.verified,best.verified,best.membership,True)
    plan=review_plan(verified,tier)
    if not plan:
        return ()
    return tuple(sorted((name,row["id"],record_fingerprint(row)) for name,row in plan.items()))


class SkillReviewPreflight:
    """Shared CA/Diary review service, not a public command or grant writer."""
    def __init__(self,reports,load_snapshot,diary_cog=None,*,clock=None):
        if not isinstance(reports,ContributionReports) or not callable(load_snapshot):
            raise TypeError("Trusted reports and rank evidence loader required")
        self.reports=reports
        self.load_snapshot=load_snapshot
        self.diary=diary_cog
        self.clock=clock or (lambda:datetime.now(timezone.utc))

    async def _live(self,guild,reviewer_id,member_id):
        reviewer=await guild.fetch_member(reviewer_id)
        member=await guild.fetch_member(member_id)
        reviewer_roles=live_role_ids(reviewer,guild.id,reviewer_id)
        member_roles=live_role_ids(member,guild.id,member_id)
        if not reviewer_roles & STAFF_IDS:
            raise PermissionError("Current staff role required")
        if (not {MEMBER_ROLE_ID,VERIFIED_ROLE_ID}<=member_roles
                or member_roles & {TRIAL_MEMBER_ROLE_ID,CLAN_FRIEND_ROLE_ID}):
            raise PermissionError("Current verified full member required")
        return tuple(sorted(rank for rank,rid in SKILL_ROLE_IDS.items() if rid in member_roles))

    async def read_facts(self,guild,reviewer_id,member_id,rank):
        if (getattr(guild,"id",None)!=GUILD_ID or not positive_int(reviewer_id)
                or not positive_int(member_id) or reviewer_id==member_id or rank not in SKILL_ROLE_IDS):
            raise PermissionError("Novus staff review requires a separate member and known skill rank")
        held=await self._live(guild,reviewer_id,member_id)
        snapshot=await self.load_snapshot()
        now=utc(self.clock())
        # _eligible validates both the complete snapshot type and its age.
        self.reports._eligible(snapshot,now)
        if not isinstance(snapshot,MembershipSnapshot) or member_id not in snapshot.active_members:
            raise PermissionError("Current authoritative full membership required")
        row=(snapshot.rank_evidence or {}).get(member_id)
        if row is None:
            raise ValueError("Current rank evidence unavailable")
        primary=snapshot.primary_wom_ids[member_id]
        identity=snapshot.identity(primary,now=int(now.timestamp()))
        if identity is None or identity.discord_id!=member_id or not identity.eligible():
            raise PermissionError("Current verified primary required")
        months=row["completed_months"]
        effective=row.get("effective_tenure_date")
        if type(months) is not int or type(effective) is not date:
            raise ValueError("Verified effective tenure date required")
        if tuple(sorted(row["held_skill_ranks"]))!=held:
            raise ValueError("Discord and Sync skill roles differ; refresh evidence")
        family=next(f for f in SKILL_FAMILIES if rank in f)
        already_held=any(r in held for r in family[family.index(rank):])
        proof=()
        if not already_held:
            if rank in SKILL_FAMILIES[0]:
                proof=await diary_proof(self.diary,member_id,rank,effective)
            else:
                tier=row.get("ca_tier")
                if (row.get("prestige_wom_id")==primary
                        and tier in (("master","grandmaster") if rank=="master" else ("grandmaster",))):
                    proof=(("runeprofile",primary,tier),)
        now=utc(self.clock())
        profile=await asyncio.to_thread(self.reports.profile,member_id,snapshot,now=now)
        points=profile["lifetime"]
        # Fetch both members again after source and ledger IO. A departed member,
        # changed role or removed reviewer is not allowed to confirm.
        if await self._live(guild,reviewer_id,member_id)!=held:
            raise ValueError("Skill roles changed during review")
        now=utc(self.clock())
        self.reports._eligible(snapshot,now)
        if type(points) is not int or points<0:
            raise ValueError("Committed CP total unavailable")
        return SkillReviewFacts(guild.id,member_id,reviewer_id,rank,primary,effective,months,points,
            held,proof,already_held,int(now.timestamp()),snapshot.generated_at)

    async def preview(self,guild,reviewer_id,member_id,rank):
        facts=await self.read_facts(guild,reviewer_id,member_id,rank)
        config=load_draft()
        gate=next(g for g in config["skill_gates"] if g["rank"]==rank)
        decision=preview_rank(rank,facts.completed_months,facts.reviewed_cp,verified_active=True,
            achievement_verified=bool(facts.proof),config=config)
        status="already_held" if facts.already_held else decision["status"]
        fingerprint=facts.fingerprint(digest(config),status)
        return SkillReview(guild.id,member_id,reviewer_id,rank,config["version"],facts.issued_at,
            fingerprint,status,facts.reviewed_cp,gate["points"],facts.completed_months,gate["months"],
            bool(facts.proof),facts.primary_wom_id,tuple(record[1] for record in facts.proof))

    async def confirm(self,guild,reviewer_id,shown):
        """Revalidate the exact same review; return a non-authorizing draft receipt."""
        now=int(utc(self.clock()).timestamp())
        if (not isinstance(shown,SkillReview) or shown.confirmed or shown.guild_id!=getattr(guild,"id",None)
                or shown.reviewer_id!=reviewer_id or shown.status!="review_required"
                or not 0<=now-shown.issued_at<=REVIEW_TTL):
            raise PermissionError("Current eligible staff review required")
        fresh=await self.preview(guild,reviewer_id,shown.member_id,shown.rank)
        now=int(utc(self.clock()).timestamp())
        if (not 0<=now-shown.issued_at<=REVIEW_TTL or fresh.status!="review_required"
                or fresh.fingerprint!=shown.fingerprint):
            raise ValueError("Eligibility or evidence changed; refresh staff review")
        return replace(fresh,confirmed=True)
