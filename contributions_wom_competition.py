"""Offline WOM competition result adapter; no network, awards or Discord posts.

The caller must independently verify the final WOM result, event classification,
winner resolution and membership at the event. Client claims are not evidence.
"""
from dataclasses import dataclass
from datetime import datetime
from contributions_membership import MembershipSnapshot, MAX_AGE_SECONDS
from contributions_policy import positive_int, utc
from contributions_ranking_preview import load_draft, preview_community_reward
from contributions_review_ledger import ReviewLedger, text

@dataclass(frozen=True)
class VerifiedCompetition:
    competition_id: int
    activity: str
    content_type: str
    ended_at: datetime
    # Each row is (stable WOM player ID, final KC gained).
    participants: tuple
    winner_wom_ids: frozenset
    evidence_ref: str
    complete: bool
    membership_at_event_verified: bool
    historical_wom_ids: frozenset | None = None
    attestor_id: int | None = None

def queue_competition(ledger, evidence, snapshot, *, now, launch_at):
    """Propose one reviewed reward per eligible Discord member and event."""
    if not isinstance(ledger,ReviewLedger) or not isinstance(evidence,VerifiedCompetition) or not isinstance(snapshot,MembershipSnapshot):
        raise TypeError("Verified competition, membership and review ledger required")
    if not positive_int(now) or not positive_int(evidence.competition_id):
        raise ValueError("Invalid event identity")
    ended=utc(evidence.ended_at)
    if ended.timestamp()>now or not 0<=now-snapshot.generated_at<=MAX_AGE_SECONDS:
        raise ValueError("Future event or stale roster")
    if ended < utc(launch_at):
        return {"status":"historical_excluded","queued":[],"held":[]}
    if evidence.complete is not True or evidence.membership_at_event_verified is not True:
        return {"status":"needs_review","reason":"incomplete result or historical eligibility","queued":[],"held":[]}
    if evidence.activity not in ("botw","rotw") or evidence.content_type not in ("standard_boss","long_or_wave_boss","raid") or (evidence.activity=="rotw")!=(evidence.content_type=="raid"):
        raise ValueError("Competition classification must be verified")
    proof=text(evidence.evidence_ref,500,"final result reference")
    if not isinstance(evidence.participants,tuple) or len(evidence.participants)>10000 or not isinstance(evidence.winner_wom_ids,frozenset):
        raise ValueError("Complete canonical result required")
    scores={}
    for row in evidence.participants:
        if not isinstance(row,tuple) or len(row)!=2:
            raise ValueError("Invalid participant row")
        wid,kc=row
        if not positive_int(wid) or type(kc) is not int or kc<0 or wid in scores:
            raise ValueError("Ambiguous competition participant")
        scores[wid]=kc
    if any(not positive_int(wid) or scores.get(wid,0)<=0 for wid in evidence.winner_wom_ids):
        raise ValueError("Winner must have verified positive score")
    if evidence.historical_wom_ids is not None and (not isinstance(evidence.historical_wom_ids,frozenset) or not evidence.historical_wom_ids<=scores.keys()):
        raise ValueError("Invalid historical membership coverage")
    if evidence.attestor_id is not None and not positive_int(evidence.attestor_id):
        raise ValueError("Invalid competition attestor")
    config=load_draft()
    qualifying={}
    for wid,kc in scores.items():
        result=preview_community_reward(evidence.activity,verified_active=True,verified_evidence=True,
            won=wid in evidence.winner_wom_ids,kc_gained=kc,content_type=evidence.content_type,config=config)
        if result["status"]=="preview" and result["points"]:
            qualifying[wid]=result["points"]
    by_owner={}
    held=[]
    for wid,kc in sorted(scores.items()):
        identity=snapshot.identity(wid,now=now)
        if identity is None:
            # Below-minimum ordinary participants cannot earn CP, so they do
            # not require staff to reconcile an otherwise unresolved account.
            if wid in qualifying and wid in snapshot.roster and wid not in snapshot.ineligible:
                held.append({"wom_id":wid,"reason":"unresolved roster identity"})
            continue
        if identity.eligible_for_cp():
            by_owner.setdefault(identity.discord_id,[]).append((wid,kc))
    queued=[]
    for did,rows in sorted(by_owner.items()):
        # Multiple positive accounts need an explicit non-stacking resolution.
        # Never silently select, sum or award both main and alt results.
        positive=[r for r in rows if r[1]>0]
        if not any(wid in qualifying for wid,_ in positive):
            continue
        if len(positive)>1:
            held.append({"discord_id":did,"reason":"multiple participating accounts"})
            continue
        if not positive:
            continue
        wid,kc=positive[0]
        if (evidence.historical_wom_ids is not None and wid not in evidence.historical_wom_ids) or did==evidence.attestor_id:
            held.append({"discord_id":did,"reason":"independent historical eligibility required"})
            continue
        key=f"competition:{evidence.competition_id}:{did}"
        points=qualifying[wid]
        state=ledger.submit(key,did,"competitions",ended,{did:points},config["version"],proof,attestor_id=evidence.attestor_id)
        queued.append({"event_key":key,"discord_id":did,"points":points,"state":state})
    return {"status":"preview","queued":queued,"held":held}
