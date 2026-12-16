"""Freeze PB CP valuation inputs within the native approval transaction.

Pure builder. Caller uses the same ranking functions as the public board.
No awards, historical inference, or separate staff approval is performed.
"""
import hashlib
import json
from contributions_policy import positive_int,GUILD_ID
from contributions_ranking_preview import load_draft,preview_pb_reward

def member_ids(row):
    raw=row["member_ids"]
    if not isinstance(raw,str) or not raw:
        raise ValueError("PB participant identities missing")
    parts=raw.split(",")
    if any(not p.strip().isdigit() for p in parts):
        raise ValueError("PB participant identities invalid")
    ids=[int(p) for p in parts]
    if any(not positive_int(did) for did in ids) or len(set(ids))!=len(ids):
        raise ValueError("PB participant identities ambiguous")
    return set(ids)

def approval_snapshot(candidate,prior_rows,*,unique_results,competition_ranked):
    """Compute the actual native board placement and per-person improvement.

    Historical board entries are included in the comparison, but never earn
    CP from this snapshot. A missing historical participant list holds the
    snapshot instead of incorrectly treating a repeat as a first PB.
    """
    row=dict(candidate)
    sid=row["id"]
    if row["guild"]!=GUILD_ID or row["status"]!="approved" or not positive_int(sid):
        raise ValueError("Approved PB required")
    if not positive_int(row["ms"]) or row["ms"]%600:
        raise ValueError("Invalid candidate PB time")
    ids=member_ids(row)
    prior=[dict(r) for r in prior_rows]
    group=(row["guild"],row["category"],row["activity"],row["variant"])
    if any(r["status"]!="approved" or r["id"]==sid or
           (r["guild"],r["category"],r["activity"],r["variant"])!=group for r in prior):
        raise ValueError("Incorrect prior leaderboard scope")
    if len(prior)>10000 or any(not positive_int(r["id"]) for r in prior) or len({r["id"] for r in prior})!=len(prior):
        raise ValueError("Incomplete or ambiguous prior leaderboard")
    best={did:None for did in ids}
    for r in prior:
        other=member_ids(r)
        if not positive_int(r["ms"]) or r["ms"]%600:
            raise ValueError("Invalid prior PB time")
        for did in ids&other:
            best[did]=min(best[did],r["ms"]) if best[did] is not None else r["ms"]
    ranked=unique_results(sorted([*prior,row],key=lambda r:(r["ms"],r["id"])),5)
    placement=next((rank for rank,r in competition_ranked(ranked) if r["id"]==sid),None)
    config=load_draft()
    proposed={}
    for did in sorted(ids):
        result=preview_pb_reward(placement,row["ms"],best[did],verified_active=True,verified_evidence=True,config=config)
        if result["points"]:
            proposed[str(did)]=result["points"]
    if not positive_int(row["reviewer"]) or row["reviewer"] in ids or row["reviewer"]==row["submitter"]:
        raise ValueError("Independent PB review required for CP")
    proof=row["proof"]
    if not isinstance(proof,str) or not proof:
        raise ValueError("PB proof required")
    return {"pb_id":sid,"policy_version":config["version"],"placement":placement,
        "category":row["category"],"activity":row["activity"],"variant":row["variant"],
        "member_ids":sorted(ids),"ms":row["ms"],"pb_date":row["pb_date"],"reviewer":row["reviewer"],
        "approved_at":row["updated"],"proof_ref_digest":hashlib.sha256(proof.encode()).hexdigest(),
        "prior_best_ms":{str(did):best[did] for did in sorted(ids)},
        "proposed_cp":proposed,"status":"awaiting_historical_eligibility"}

def encoded_snapshot(record):
    raw=json.dumps(record,sort_keys=True,separators=(",",":"),allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest(),raw
