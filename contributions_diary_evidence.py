"""Read-only adapter over the existing PvM Diary verifier, not held-role inference."""
from datetime import datetime,timezone
from dataclasses import replace
from contributions_membership import MembershipSnapshot, MAX_AGE_SECONDS
from contributions_policy import positive_int, utc
from contributions_launch_preview import MemberRankEvidence

async def enrich_diary_evidence(diary_cog, snapshot, evidence, *, now=None):
    """Use approved proof-backed PB records, never provisional displayed times.

    The caller provides the existing trusted Diary cog. No role grants, proof
    refresh, or updates. Missing evidence remains unverified.
    """
    from diary import rank_ready
    now=utc(now or datetime.now(timezone.utc))
    if not isinstance(snapshot,MembershipSnapshot) or not 0<=int(now.timestamp())-snapshot.generated_at<=MAX_AGE_SECONDS:
        raise ValueError("Current verified membership required")
    if not isinstance(evidence,MemberRankEvidence) or not positive_int(evidence.discord_id):
        raise TypeError("Verified member evidence required")
    if evidence.discord_id not in snapshot.active_members:
        return evidence
    best=await diary_cog.best(evidence.discord_id,resolve_links=False)
    # Existing approved awards do not prove current evidence validity.
    if (not best.snapshot_available or not best.membership or best.verified is None
            or getattr(best,"proof_review_pending",False)):
        return evidence
    keys=("diary_4","diary_7","diary_10")
    achievements=set(evidence.verified_achievements)
    # Do not preserve caller-supplied Diary flags when the current proof fails.
    achievements.difference_update(keys)
    for tier,key in enumerate(keys):
        if rank_ready(best,tier):
            achievements.add(key)
    return replace(evidence,verified_achievements=frozenset(achievements))
