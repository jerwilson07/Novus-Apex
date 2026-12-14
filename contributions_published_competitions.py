"""Validate and retain authenticated published weekly standings before CP review.

No polling, automatic awards, production registration, or inferred historical eligibility.
"""
import hashlib
import json
from datetime import datetime,timezone
from contributions_policy import positive_int,utc
from contributions_membership import GROUP_ID,MembershipSnapshot,MAX_AGE_SECONDS
from contributions_review_ledger import ReviewLedger,text
from contributions_wom_competition import VerifiedCompetition,queue_competition

def fetch_published_competitions(url,token):
    from contributions_dink_vetting import fetch_private_document
    return fetch_private_document(url,token,endpoint="/contributions/competitions")

def fetch_published_competitions_https(url,token,*,expected_host):
    from contributions_membership import fetch_evidence_https
    return fetch_evidence_https(url,token,expected_host=expected_host,endpoint="/contributions/competitions")

def queue_published_result(ledger,document,competition_id,snapshot,*,now,launch_at,
                           content_type,attestor_id,historical_wom_ids,historical_proof):
    """Trusted staff adapter must authenticate the attestor and individual historical proof."""
    if not isinstance(ledger,ReviewLedger) or not isinstance(snapshot,MembershipSnapshot):
        raise TypeError("Trusted ledger and membership required")
    if not positive_int(competition_id) or not positive_int(attestor_id) or not positive_int(now):
        raise ValueError("Invalid competition or attestor identity")
    if (not isinstance(document,dict) or document.get("schema_version")!=1
            or document.get("group_id")!=GROUP_ID or document.get("coverage_complete") is not True
            or type(document.get("generated_at")) is not int
            or not 0<=now-document["generated_at"]<=MAX_AGE_SECONDS
            or not 0<=now-snapshot.generated_at<=MAX_AGE_SECONDS):
        raise ValueError("Incomplete or stale authenticated weekly results")
    results=document.get("results")
    if not isinstance(results,list) or len(results)>8 or any(not isinstance(r,dict) for r in results):
        raise ValueError("Invalid weekly result list")
    matches=[r for r in results if r.get("competition_id")==competition_id]
    if len(matches)!=1:
        raise ValueError("Missing or ambiguous published competition")
    row=matches[0]
    if row.get("complete") is not True or row.get("activity") not in ("botw","rotw"):
        raise ValueError("Incomplete final standings")
    ended=utc(datetime.fromisoformat(row["ended_at"]))
    if ended.timestamp()>now:
        raise ValueError("Future competition")
    if ended<utc(launch_at):
        return {"status":"historical_excluded","queued":[],"held":[]}
    metrics=row.get("metrics")
    if (not isinstance(metrics,list) or not metrics or len(metrics)>16
            or any(not isinstance(m,str) or not m or len(m)>100 for m in metrics)
            or len(set(metrics))!=len(metrics)
            or (row["activity"]=="rotw")!=(content_type=="raid")
            or content_type not in ("standard_boss","long_or_wave_boss","raid")
            or (row["activity"]=="botw" and len(metrics)!=1)):
        raise ValueError("Verified activity classification required")
    rows=row.get("participants")
    count=row.get("participant_count")
    if (type(count) is not int or not 0<count<=10000 or not isinstance(rows,list)
            or not 1<=len(rows)<=count):
        raise ValueError("Invalid complete result counts")
    scores={}
    for entry in rows:
        if not isinstance(entry,list) or len(entry)!=2:
            raise ValueError("Invalid participant")
        wid,gain=entry
        if not positive_int(wid) or not positive_int(gain) or wid in scores:
            raise ValueError("Ambiguous positive result")
        scores[wid]=gain
    winners=row.get("winner_wom_ids")
    top=max(scores.values())
    expected=[wid for wid,gain in scores.items() if gain==top]
    if len(expected)!=1 or winners!=expected:
        raise ValueError("Published unique winner mismatch")
    if (not isinstance(historical_wom_ids,frozenset) or not historical_wom_ids
            or any(not positive_int(wid) for wid in historical_wom_ids)
            or not historical_wom_ids<=scores.keys()):
        raise ValueError("Individual historical eligibility proof required")
    proof=text(historical_proof,500,"historical eligibility evidence")
    normalized={"group_id":GROUP_ID,"competition_id":competition_id,"activity":row["activity"],
                "ended_at":ended.isoformat(),"metrics":sorted(metrics),"content_type":content_type,
                "participants":sorted(scores.items()),"winner_wom_ids":expected,"participant_count":count,
                "historical_wom_ids":sorted(historical_wom_ids),"attestor_id":attestor_id,
                "historical_proof":proof}
    raw=json.dumps(normalized,sort_keys=True,separators=(",",":"),allow_nan=False)
    ref="competition-evidence:"+hashlib.sha256(raw.encode()).hexdigest()
    with ledger.transaction() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS reviewed_competition_evidence(
            evidence_ref TEXT PRIMARY KEY,record_json TEXT NOT NULL)""")
        old=db.execute("SELECT record_json FROM reviewed_competition_evidence WHERE evidence_ref=?",(ref,)).fetchone()
        if old is None:
            db.execute("INSERT INTO reviewed_competition_evidence VALUES (?,?)",(ref,raw))
        elif old[0]!=raw:
            raise ValueError("Competition evidence integrity conflict")
    evidence=VerifiedCompetition(competition_id,row["activity"],content_type,ended,tuple(sorted(scores.items())),
                 frozenset(expected),ref,True,True,historical_wom_ids=historical_wom_ids,attestor_id=attestor_id)
    return queue_competition(ledger,evidence,snapshot,now=now,launch_at=launch_at)
