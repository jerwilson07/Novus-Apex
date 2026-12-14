"""Automatic draft CA proposals from Sync's verified current RuneProfile rank evidence.

First observation is not an achievement acquisition date. Permanent CA credit
is a one-time member-level transition exception. No role changes or awards.
"""
import hashlib
import json
from datetime import datetime,timezone
from contributions_membership import MembershipSnapshot,MAX_AGE_SECONDS
from contributions_policy import positive_int,stamp,utc
from contributions_review_ledger import ReviewLedger
from contributions_ranking_preview import load_draft,preview_fixed_reward

def observe_ca(ledger,snapshot,*,now,launch_at):
    if not isinstance(ledger,ReviewLedger) or not isinstance(snapshot,MembershipSnapshot) or snapshot.rank_evidence is None:
        raise ValueError("Authoritative RuneProfile rank evidence required")
    if not positive_int(now) or not 0<=now-snapshot.generated_at<=MAX_AGE_SECONDS:
        raise ValueError("Fresh rank evidence required")
    launch=utc(launch_at)
    observed=datetime.fromtimestamp(snapshot.generated_at,timezone.utc)
    config=load_draft()
    summary={"queued":0,"unchanged":0,"held":0}
    for did,row in sorted(snapshot.rank_evidence.items()):
        if did not in snapshot.active_members:
            continue
        tier=row["ca_tier"]
        if tier not in ("master","grandmaster"):
            continue
        wid=row["prestige_wom_id"]
        identity=snapshot.identity(wid,now=now) if positive_int(wid) else None
        if identity is None or not identity.eligible() or identity.discord_id!=did or snapshot.primary_wom_ids.get(did)!=wid:
            summary["held"]+=1
            continue
        items=("master ca","grandmaster ca") if tier=="grandmaster" else ("master ca",)
        for item in items:
            reward=preview_fixed_reward(item,historical=observed<launch,verified_active=True,verified_evidence=True,config=config)
            if reward["status"]!="preview" or not reward["points"]:
                continue
            key=f"achievement:{item.replace(' ','_')}:{did}"
            # Reserve a permanent evidence record before submission. On replay,
            # reuse the first observed timestamp rather than rewriting history.
            with ledger.transaction() as db:
                db.execute("""CREATE TABLE IF NOT EXISTS reviewed_ca_observations(
                    event_key TEXT PRIMARY KEY,record_json TEXT NOT NULL,evidence_ref TEXT NOT NULL)""")
                old=db.execute("SELECT record_json,evidence_ref FROM reviewed_ca_observations WHERE event_key=?",(key,)).fetchone()
                if old:
                    raw,ref=old
                    if ref!="ca-observation:"+hashlib.sha256(raw.encode()).hexdigest():
                        raise ValueError("CA observation integrity mismatch")
                    record=json.loads(raw)
                    if record["wom_id"]!=wid or record["policy_version"]!=config["version"] or record["points"]!=reward["points"]:
                        summary["held"]+=1
                        continue
                else:
                    record={"discord_id":did,"wom_id":wid,"item":item,"verified_tier":tier,
                            "observed_at":stamp(observed),"policy_version":config["version"],"points":reward["points"]}
                    raw=json.dumps(record,sort_keys=True,separators=(",",":"))
                    ref="ca-observation:"+hashlib.sha256(raw.encode()).hexdigest()
                    db.execute("INSERT INTO reviewed_ca_observations VALUES (?,?,?)",(key,raw,ref))
                existing=db.execute("""SELECT s.state,p.evidence_ref FROM reviewed_submissions s
                    JOIN reviewed_proposals p ON p.event_key=s.event_key AND p.revision=1 WHERE s.event_key=?""",(key,)).fetchone()
                if existing:
                    summary["unchanged" if existing["evidence_ref"]==ref else "held"]+=1
                    continue
            ledger.submit(key,did,"progression",datetime.fromisoformat(record["observed_at"]),
                          {did:record["points"]},record["policy_version"],ref)
            summary["queued"]+=1
    return summary
