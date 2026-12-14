"""Validate and retain authenticated published weekly standings before CP review.

No automatic awards, production registration, or inferred historical eligibility.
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

def normalized_published_result(document,competition_id,*,now,launch_at):
    """Validate the shared published result envelope, without claiming historical eligibility."""
    if not positive_int(now) or not positive_int(competition_id):
        raise ValueError("Invalid weekly result identity")
    if (not isinstance(document,dict) or document.get("schema_version")!=1
            or document.get("group_id")!=GROUP_ID or document.get("coverage_complete") is not True
            or type(document.get("generated_at")) is not int
            or not 0<=now-document["generated_at"]<=MAX_AGE_SECONDS):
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
        return None
    metrics=row.get("metrics")
    if (not isinstance(metrics,list) or not metrics or len(metrics)>16
            or any(not isinstance(m,str) or not m or len(m)>100 for m in metrics)
            or len(set(metrics))!=len(metrics)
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
    return {"group_id":GROUP_ID,"competition_id":competition_id,"activity":row["activity"],
            "ended_at":ended.isoformat(),"metrics":sorted(metrics),"participants":sorted(scores.items()),
            "winner_wom_ids":expected,"participant_count":count}


def queue_published_result(ledger,document,competition_id,snapshot,*,now,launch_at,
                           content_type,attestor_id,historical_wom_ids,historical_proof):
    """Trusted staff adapter must authenticate the attestor and individual historical proof."""
    if not isinstance(ledger,ReviewLedger) or not isinstance(snapshot,MembershipSnapshot):
        raise TypeError("Trusted ledger and membership required")
    if not positive_int(competition_id) or not positive_int(attestor_id) or not positive_int(now):
        raise ValueError("Invalid competition or attestor identity")
    if not 0<=now-snapshot.generated_at<=MAX_AGE_SECONDS:
        raise ValueError("Stale membership evidence")
    base=normalized_published_result(document,competition_id,now=now,launch_at=launch_at)
    if base is None:
        return {"status":"historical_excluded","queued":[],"held":[]}
    if content_type not in ("standard_boss","long_or_wave_boss","raid") or (base["activity"]=="rotw")!=(content_type=="raid"):
        raise ValueError("Verified activity classification required")
    scores=dict(base["participants"])
    expected=base["winner_wom_ids"]
    ended=utc(datetime.fromisoformat(base["ended_at"]))
    if (not isinstance(historical_wom_ids,frozenset) or not historical_wom_ids
            or any(not positive_int(wid) for wid in historical_wom_ids)
            or not historical_wom_ids<=scores.keys()):
        raise ValueError("Individual historical eligibility proof required")
    proof=text(historical_proof,500,"historical eligibility evidence")
    normalized={**base,"content_type":content_type,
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
    evidence=VerifiedCompetition(competition_id,base["activity"],content_type,ended,tuple(sorted(scores.items())),
                 frozenset(expected),ref,True,True,historical_wom_ids=historical_wom_ids,attestor_id=attestor_id)
    return queue_competition(ledger,evidence,snapshot,now=now,launch_at=launch_at)


def read_competition_evidence(ledger,evidence_ref):
    """Verify retained result integrity before private staff review."""
    import re
    if not isinstance(ledger,ReviewLedger) or not isinstance(evidence_ref,str) or not re.fullmatch(r"competition-evidence:[0-9a-f]{64}",evidence_ref):
        raise ValueError("Invalid competition evidence reference")
    with ledger.transaction() as db:
        row=db.execute("SELECT record_json FROM reviewed_competition_evidence WHERE evidence_ref=?",(evidence_ref,)).fetchone()
    if row is None or evidence_ref!="competition-evidence:"+hashlib.sha256(row[0].encode()).hexdigest():
        raise ValueError("Missing or changed competition evidence")
    record=json.loads(row[0])
    if record.get("group_id")!=GROUP_ID:
        raise ValueError("Wrong competition group")
    return record


def pending_competition_proposals(ledger,*,after="",limit=10,event_key=None):
    from contributions_review_ledger import identifier
    if not isinstance(ledger,ReviewLedger) or type(limit) is not int or not 1<=limit<=25:
        raise ValueError("Invalid competition review page")
    if after:
        identifier(after,160,"cursor")
    if event_key is not None:
        identifier(event_key,160,"event key")
    with ledger.transaction() as db:
        rows=db.execute("""SELECT s.event_key,s.revision,s.submitter,s.occurred_at,p.allocation,
            p.policy_version,p.evidence_ref,a.attestor_id
            FROM reviewed_submissions s JOIN reviewed_proposals p
            ON s.event_key=p.event_key AND s.revision=p.revision
            JOIN reviewed_source_attestors a ON a.event_key=s.event_key
            LEFT JOIN reviewed_message_bindings b ON b.event_key=s.event_key AND b.revision=s.revision
            WHERE s.state='pending' AND s.category='competitions' AND b.message_id IS NULL
            AND p.evidence_ref LIKE 'competition-evidence:%'
            AND s.event_key>? AND (? IS NULL OR s.event_key=?)
            ORDER BY s.event_key LIMIT ?""",(after,event_key,event_key,limit)).fetchall()
        result=[]
        for row in rows:
            record=dict(row)
            record["allocation"]=dict(json.loads(record["allocation"]))
            result.append(record)
        return result


def verify_competition_proposal(ledger,row,snapshot,*,now):
    """Resolve the exact positive historical account to the current Discord owner.

    No cross-account aggregation. Recompute the draft reward from retained
    standings rather than trusting a displayed point value.
    """
    from contributions_policy import stamp
    from contributions_ranking_preview import load_draft,preview_community_reward
    if not isinstance(snapshot,MembershipSnapshot) or not positive_int(now) or not 0<=now-snapshot.generated_at<=MAX_AGE_SECONDS:
        raise ValueError("Current verified membership required")
    record=read_competition_evidence(ledger,row["evidence_ref"])
    did=row["submitter"]
    if (row["event_key"]!=f"competition:{record['competition_id']}:{did}"
            or stamp(datetime.fromisoformat(record["ended_at"]))!=row["occurred_at"]
            or record["attestor_id"]!=row["attestor_id"]
            or did==row["attestor_id"] or set(row["allocation"])!={did}):
        raise ValueError("Competition proposal and evidence disagree")
    linked=[]
    for wid,gain in record["participants"]:
        identity=snapshot.identity(wid,now=now)
        if identity is not None and identity.eligible_for_cp() and identity.discord_id==did and gain>0:
            linked.append((wid,gain))
    if len(linked)!=1:
        raise ValueError("Ambiguous or unavailable current competition identity")
    wid,gain=linked[0]
    if wid not in record["historical_wom_ids"]:
        raise ValueError("Historical eligibility not verified")
    draft=load_draft()
    if row["policy_version"]!=draft["version"]:
        raise ValueError("Competition policy requires separate approval and revaluation")
    reward=preview_community_reward(record["activity"],verified_active=True,verified_evidence=True,
            won=wid in record["winner_wom_ids"],kc_gained=gain,content_type=record["content_type"],config=draft)
    if reward["status"]!="preview" or reward["points"]!=row["allocation"][did]:
        raise ValueError("Competition award does not match retained result")
    return {"competition_id":record["competition_id"],"discord_id":did,"wom_id":wid,
            "gain":gain,"winner":wid in record["winner_wom_ids"],"points":reward["points"],
            "activity":record["activity"],"content_type":record["content_type"],
            "attestor_id":record["attestor_id"],"historical_proof":record["historical_proof"]}


def observe_published_results(ledger,document,*,now,launch_at):
    """Automatically retain final standings; unresolved eligibility never awards CP.

    Repeated identical results are idempotent. A changed published result
    is retained as a conflict and does not overwrite prior evidence.
    """
    if not isinstance(ledger,ReviewLedger) or not positive_int(now):
        raise ValueError("Trusted ledger and time required")
    if (not isinstance(document,dict) or document.get("schema_version")!=1
            or document.get("group_id")!=GROUP_ID or document.get("coverage_complete") is not True
            or type(document.get("generated_at")) is not int
            or not 0<=now-document["generated_at"]<=MAX_AGE_SECONDS):
        raise ValueError("Incomplete or stale published results")
    rows=document.get("results")
    if not isinstance(rows,list) or len(rows)>8 or any(not isinstance(r,dict) for r in rows):
        raise ValueError("Invalid weekly result list")
    ids=[r.get("competition_id") for r in rows]
    if any(not positive_int(cid) for cid in ids) or len(ids)!=len(set(ids)):
        raise ValueError("Ambiguous competition identity")
    records=[normalized_published_result(document,cid,now=now,launch_at=launch_at) for cid in ids]
    summary={"observed":0,"unchanged":0,"conflicts":0,"historical_excluded":0}
    with ledger.transaction() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS reviewed_weekly_observations(
            competition_id INTEGER NOT NULL,evidence_digest TEXT NOT NULL,record_json TEXT NOT NULL,
            first_seen INTEGER NOT NULL,PRIMARY KEY(competition_id,evidence_digest))""")
        for record in records:
            if record is None:
                summary["historical_excluded"]+=1
                continue
            raw=json.dumps(record,sort_keys=True,separators=(",",":"),allow_nan=False)
            digest=hashlib.sha256(raw.encode()).hexdigest()
            cid=record["competition_id"]
            previous=db.execute("SELECT evidence_digest,record_json FROM reviewed_weekly_observations WHERE competition_id=?",(cid,)).fetchall()
            if any(hashlib.sha256(r[1].encode()).hexdigest()!=r[0] for r in previous):
                raise ValueError("Stored weekly observation integrity mismatch")
            if any(r[0]==digest for r in previous):
                summary["unchanged"]+=1
                continue
            db.execute("INSERT INTO reviewed_weekly_observations VALUES (?,?,?,?)",(cid,digest,raw,now))
            summary["conflicts" if previous else "observed"]+=1
    return summary
