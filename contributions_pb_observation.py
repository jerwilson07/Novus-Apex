"""Observation-only PB contribution source using Apex's existing approved records.

No CP valuation, awards, role changes, or new commands. Approval remains in the
existing PB workflow. Records are retained for later policy and eligibility review.
"""
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime,date,timezone
from pathlib import Path
from contributions_policy import GUILD_ID,positive_int,utc
from contributions_membership import MembershipSnapshot,MAX_AGE_SECONDS
from contributions_review_ledger import ReviewLedger

def read_pb_rows(db_path,*,launch_at,limit=10000):
    """Read a bounded consistent snapshot, never mutate the PB database."""
    if type(limit) is not int or not 1<=limit<=10000:
        raise ValueError("Invalid PB source bound")
    launch=utc(launch_at)
    uri=Path(db_path).resolve().as_uri()+"?mode=ro"
    with closing(sqlite3.connect(uri,uri=True,timeout=5)) as db:
        db.row_factory=sqlite3.Row
        db.execute("BEGIN")
        rows=db.execute("""SELECT id,guild,submitter,category,activity,variant,member_ids,
            ms,pb_date,proof,status,reviewer,updated FROM submissions
            WHERE guild=? AND pb_date>=? ORDER BY id LIMIT ?""",
            (GUILD_ID,launch.date().isoformat(),limit+1)).fetchall()
        if len(rows)>limit:
            raise ValueError("PB coverage exceeds observation bound")
        records=[dict(r) for r in rows]
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pb_cp_approval_snapshots'").fetchone():
            for record in records:
                snapshots=db.execute("SELECT digest,record_json FROM pb_cp_approval_snapshots WHERE pb_id=? ORDER BY digest LIMIT 2",(record["id"],)).fetchall()
                if snapshots:
                    record["approval_snapshots"]=[dict(v) for v in snapshots]
        return records

def observe_pb(ledger,rows,snapshot,*,now,launch_at,validate_record):
    """Capture staff-approved runs and retain changes as conflicts.

    validate_record is the trusted Apex catalog/team/proof validator.
    Current eligibility is recorded separately, not inferred at run time.
    """
    if not isinstance(ledger,ReviewLedger) or not isinstance(snapshot,MembershipSnapshot) or not callable(validate_record):
        raise TypeError("Trusted PB services required")
    if not positive_int(now) or not 0<=now-snapshot.generated_at<=MAX_AGE_SECONDS:
        raise ValueError("Fresh membership required")
    launch=utc(launch_at)
    today=datetime.fromtimestamp(now,timezone.utc).date()
    if not isinstance(rows,list) or len(rows)>10000:
        raise ValueError("Bounded complete PB records required")
    ids=[r.get("id") for r in rows if isinstance(r,dict)]
    if len(ids)!=len(rows) or any(not positive_int(v) for v in ids) or len(ids)!=len(set(ids)):
        raise ValueError("Ambiguous PB record identities")
    summary={"observed":0,"unchanged":0,"conflicts":0,"held":0,"historical_excluded":0}
    with ledger.transaction() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS reviewed_pb_observations(
            pb_id INTEGER NOT NULL,evidence_digest TEXT NOT NULL,record_json TEXT NOT NULL,
            first_seen INTEGER NOT NULL,PRIMARY KEY(pb_id,evidence_digest))""")
        observed_ids={r[0] for r in db.execute("SELECT DISTINCT pb_id FROM reviewed_pb_observations")}
        for row in rows:
            sid=row["id"]
            if row.get("guild")!=GUILD_ID:
                raise ValueError("Wrong PB source guild")
            prior=db.execute("SELECT evidence_digest,record_json FROM reviewed_pb_observations WHERE pb_id=?",(sid,)).fetchall()
            if any(hashlib.sha256(r[1].encode()).hexdigest()!=r[0] for r in prior):
                raise ValueError("Stored PB observation integrity mismatch")
            if row.get("status")!="approved":
                if not prior:
                    continue
                record={"pb_id":sid,"status":"source_not_approved"}
            else:
                try:
                    run_date=date.fromisoformat(row["pb_date"])
                    updated=utc(datetime.fromisoformat(row["updated"]))
                    member_ids=[int(v.strip()) for v in row["member_ids"].split(",") if v.strip().isdigit()]
                    if (len(member_ids)!=len(row["member_ids"].split(",")) or not member_ids
                            or len(set(member_ids))!=len(member_ids) or any(not positive_int(did) for did in member_ids)
                            or not positive_int(row["reviewer"]) or row["reviewer"] in member_ids
                            or row["reviewer"]==row["submitter"] or not positive_int(row["ms"]) or row["ms"]%600
                            or updated.timestamp()>now or run_date>today):
                        raise ValueError("Unverified PB record")
                    if run_date<launch.date() or updated<launch:
                        summary["historical_excluded"]+=1
                        continue
                    # Date-only evidence cannot distinguish a prelaunch run on
                    # the same day as a non-midnight UTC activation.
                    if run_date==launch.date() and (launch.hour,launch.minute,launch.second,launch.microsecond)!=(0,0,0,0):
                        raise ValueError("Launch-day run time unresolved")
                    variant=validate_record(row,member_ids)
                    if not isinstance(variant,str) or not variant:
                        raise ValueError("PB catalog or archived proof unresolved")
                    if not set(member_ids)<=snapshot.active_members|snapshot.active_trials:
                        raise ValueError("Current participant eligibility unresolved")
                    record={"pb_id":sid,"status":"approved","category":row["category"],
                            "activity":row["activity"],"variant":variant,"member_ids":sorted(member_ids),
                            "ms":row["ms"],"pb_date":run_date.isoformat(),"reviewer":row["reviewer"],
                            "proof_ref_digest":hashlib.sha256(row["proof"].encode()).hexdigest()}
                    captures=row.get("approval_snapshots",[])
                    if captures:
                        if len(captures)!=1:
                            raise ValueError("Multiple PB approvals require reconciliation")
                        raw=captures[0]["record_json"]
                        digest=captures[0]["digest"]
                        if hashlib.sha256(raw.encode()).hexdigest()!=digest:
                            raise ValueError("PB approval snapshot integrity mismatch")
                        capture=json.loads(raw)
                        if (capture.get("status")!="awaiting_historical_eligibility"
                                or capture.get("approved_at")!=row["updated"]
                                or any(capture.get(k)!=record[k] for k in ("pb_id","category","activity","variant","member_ids","ms","pb_date","reviewer","proof_ref_digest"))):
                            raise ValueError("PB approval snapshot differs from source")
                        record["approval_snapshot"]=capture
                        record["approval_digest"]=digest

                except (ValueError,TypeError,KeyError,AttributeError):
                    summary["held"]+=1
                    if not prior:
                        continue
                    record={"pb_id":sid,"status":"source_requires_review"}
            raw=json.dumps(record,sort_keys=True,separators=(",",":"),allow_nan=False)
            digest=hashlib.sha256(raw.encode()).hexdigest()
            if any(r[0]==digest for r in prior):
                summary["unchanged"]+=1
                continue
            db.execute("INSERT INTO reviewed_pb_observations VALUES (?,?,?,?)",(sid,digest,raw,now))
            summary["conflicts" if prior else "observed"]+=1
        # Missing source records require reconciliation, never automatic recredit.
        summary["held"]+=len(observed_ids-set(ids))
    return summary
