"""Offline community contribution intake; canonical evidence is supplied by trusted adapters.

No Discord or network operations, awards, role changes or automatic backfill.
The draft policy cannot be approved by the live review ledger.
"""
from dataclasses import dataclass
from datetime import datetime
from contributions_membership import MembershipSnapshot, MAX_AGE_SECONDS
from contributions_policy import positive_int, utc, ET
from contributions_review_ledger import ReviewLedger, identifier, text
from contributions_ranking_preview import load_draft, preview_community_reward, preview_bingo_reward, preview_tournament_reward, preview_fixed_reward

COMMUNITY = {
    "standard_event_attendance":"events", "geotw_attendance":"events",
    "event_host":"events", "learner_raid_teacher":"events",
    "successful_recruitment":"events", "member_of_month":"events",
    "server_boost":"events",
}

@dataclass(frozen=True)
class VerifiedCommunityEvent:
    event_id: str
    activity: str
    wom_id: int
    occurred_at: datetime
    evidence_ref: str
    verified_evidence: bool
    membership_at_event_verified: bool
    placement: int | None = None
    mvp: bool = False
    won: bool = False
    fixed_item: str | None = None
    attestor_id: int | None = None

def queue_community(ledger, event, snapshot, *, now, launch_at):
    if not isinstance(ledger, ReviewLedger) or not isinstance(event, VerifiedCommunityEvent) or not isinstance(snapshot, MembershipSnapshot):
        raise TypeError("Trusted event, membership and review ledger required")
    if not positive_int(now) or not 0<=now-snapshot.generated_at<=MAX_AGE_SECONDS:
        raise ValueError("Fresh membership required")
    event_id=identifier(event.event_id,80,"canonical event")
    occurred=utc(event.occurred_at)
    launch=utc(launch_at)
    if occurred.timestamp()>now:
        raise ValueError("Future event")
    historical=occurred<launch
    if event.verified_evidence is not True or event.membership_at_event_verified is not True:
        return {"status":"needs_review"}
    identity=snapshot.identity(event.wom_id,now=now)
    if identity is None or not identity.eligible_for_cp():
        return {"status":"membership_unresolved"}
    if type(event.mvp) is not bool or type(event.won) is not bool:
        raise ValueError("Explicit verified result required")
    proof=text(event.evidence_ref,500,"evidence reference")
    config=load_draft()
    did=identity.discord_id
    activity=event.activity
    month=occurred.astimezone(ET).strftime("%Y-%m")
    if historical and activity!="fixed_achievement":
        return {"status":"historical_excluded"}
    if activity in COMMUNITY:
        category=COMMUNITY[activity]
        # The same GEOTW attendance may also be supplied by the generic event feed.
        # Use one canonical attendance key across both adapters.
        kind="attendance" if activity in ("standard_event_attendance","geotw_attendance") else activity
        scope=month if activity in ("server_boost","member_of_month") else event_id
        key=f"community:{kind}:{scope}:{did}"
        result=preview_community_reward(activity,verified_active=True,verified_evidence=True,config=config)
    elif activity=="bingo":
        category="bingo"
        key=f"community:bingo:{event_id}:{did}"
        result=preview_bingo_reward(verified_active=True,verified_contribution=True,
                                    placement=event.placement,mvp=event.mvp,config=config)
    elif activity=="tournament":
        category="events"
        key=f"community:tournament:{event_id}:{did}"
        result=preview_tournament_reward(verified_active=True,verified_participation=True,won=event.won,config=config)
    elif activity=="fixed_achievement":
        item=event.fixed_item
        if not isinstance(item,str) or item not in config["fixed_points"]:
            raise ValueError("Unknown achievement")
        # Repeatable loot (pets/kits) must use the canonical Dink/manual drop
        # path, not a second community event identity.
        if item not in config["transition"]["retroactive_achievement_keys"]:
            raise ValueError("Use canonical loot workflow")
        # Ancient fabric is a permanent cosmetic: retain via the existing cosmetic
        # ledger category and exclude it from the qualifying trial CP gate.
        category="cosmetics" if item=="ancient fabric" else "progression"
        key=f"achievement:{item.replace(' ','_').replace(chr(39),'')}:{did}"
        result=preview_fixed_reward(item,historical=historical,verified_active=True,
                                   verified_evidence=True,config=config)
    else:
        raise ValueError("Unknown community activity")
    if result["status"]!="preview" or not result["points"]:
        return {"status":result["status"]}
    points=result["points"]
    # A canonical duplicate can never change evidence, date, points or policy.
    # Conflicts require staff reconciliation, not another award.
    state=ledger.submit(key,did,category,occurred,{did:points},config["version"],proof,attestor_id=event.attestor_id)
    return {"status":state,"event_key":key,"points":points,"discord_id":did}
