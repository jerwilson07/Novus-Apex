"""Stage verified native PB observations without retroactive awards or live activation."""
from datetime import datetime,date,timezone
import hashlib
import json
from contributions_membership import MembershipSnapshot,MAX_AGE_SECONDS
from contributions_policy import positive_int,utc
from contributions_review_ledger import ReviewLedger
from contributions_ranking_preview import load_draft,preview_pb_reward

def stage_pb(ledger,pb_id,expected_digest,snapshot,*,now,launch_at,acquired_at,
             historical_member_ids,attestor_id,staff_ids,verified_evidence):
    """Require an independently verified acquisition time and historical roster.

    Native placement is frozen at approval; never recompute using today's board.
    The trusted adapter must confirm the source remains approved and the
    retained observation is current before supplying verified_evidence=True.
    """
    if not isinstance(ledger,ReviewLedger) or not isinstance(snapshot,MembershipSnapshot):
        raise TypeError("Trusted PB ledger and membership required")
    if not positive_int(pb_id) or not positive_int(now) or not 0<=now-snapshot.generated_at<=MAX_AGE_SECONDS:
        raise ValueError("Fresh membership and canonical PB ID required")
    if verified_evidence is not True or not positive_int(attestor_id) or attestor_id not in staff_ids:
        raise PermissionError("Verified source and current staff attestation required")
    if not isinstance(historical_member_ids,frozenset) or any(not positive_int(d) for d in historical_member_ids):
        raise ValueError("Verified historical eligibility required")
    acquired=utc(acquired_at)
    if acquired<utc(launch_at):
        return {"status":"historical_excluded","queued":[],"held":[]}
    if acquired.timestamp()>now:
        raise ValueError("Future acquisition")
    with ledger.transaction() as db:
        rows=db.execute("SELECT evidence_digest,record_json FROM reviewed_pb_observations WHERE pb_id=?",(pb_id,)).fetchall()
    if len(rows)!=1 or rows[0][0]!=expected_digest or hashlib.sha256(rows[0][1].encode()).hexdigest()!=expected_digest:
        raise ValueError("Missing, changed or conflicting PB observation")
    row=json.loads(rows[0][1])
    capture=row.get("approval_snapshot")
    if row.get("status")!="approved" or not isinstance(capture,dict):
        raise ValueError("Native approval snapshot required")
    raw=json.dumps(capture,sort_keys=True,separators=(",",":"),allow_nan=False)
    if hashlib.sha256(raw.encode()).hexdigest()!=row.get("approval_digest"):
        raise ValueError("Native approval integrity mismatch")
    config=load_draft()
    if capture.get("status")!="awaiting_historical_eligibility" or capture.get("policy_version")!=config["version"]:
        raise ValueError("PB policy requires reconciliation")
    if any(capture.get(k)!=row.get(k) for k in ("pb_id","member_ids","ms","pb_date","reviewer","category","activity","variant","proof_ref_digest")):
        raise ValueError("PB evidence mismatch")
    if acquired.date()!=date.fromisoformat(row["pb_date"]) or acquired>utc(datetime.fromisoformat(capture["approved_at"])):
        raise ValueError("Acquisition date does not match verified PB")
    ids=row["member_ids"]
    if not isinstance(ids,list) or not ids or len(set(ids))!=len(ids) or any(not positive_int(d) for d in ids):
        raise ValueError("Invalid participant roster")
    if not historical_member_ids<=set(ids) or attestor_id in ids:
        raise PermissionError("Independent historical attestation required")
    if set(capture["prior_best_ms"])!={str(d) for d in ids}:
        raise ValueError("Incomplete prior PB evidence")
    proposed={}
    for did in ids:
        result=preview_pb_reward(capture["placement"],row["ms"],capture["prior_best_ms"][str(did)],
                                 verified_active=True,verified_evidence=True,config=config)
        if result["points"]:
            proposed[str(did)]=result["points"]
    if capture["proposed_cp"]!=proposed:
        raise ValueError("PB allocation mismatch")
    queued=[]
    held=[]
    for did in sorted(ids):
        if str(did) not in proposed:
            continue
        wid=snapshot.primary_wom_ids.get(did)
        identity=snapshot.identity(wid,now=now) if wid is not None else None
        if did not in historical_member_ids or identity is None or identity.discord_id!=did or not identity.eligible_for_cp():
            held.append(did)
            continue
        key=f"pb:{pb_id}:{did}"
        points=proposed[str(did)]
        state=ledger.submit(key,did,"competitions",acquired,{did:points},config["version"],
                            "pb-evidence:"+expected_digest,attestor_id=attestor_id)
        queued.append({"event_key":key,"discord_id":did,"points":points,"state":state})
    return {"status":"preview","queued":queued,"held":held}
