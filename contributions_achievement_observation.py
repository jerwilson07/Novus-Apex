"""Stage historical CA evidence from an authenticated same-primary rank snapshot.

No RuneProfile date inference, live awards, Discord posting, or promotion.
A trusted staff adapter must independently verify the retained evidence.
"""
import hashlib
import json
from datetime import datetime,timezone
from contributions_membership import MembershipSnapshot,MAX_AGE_SECONDS
from contributions_policy import positive_int
from contributions_achievement_review import preview_proposal,existing_reward
from contributions_review_ledger import ReviewLedger

def stage_ca_snapshot(ledger,snapshot,discord_id,*,now,attestor_id,staff_ids,verified_evidence):
    if not isinstance(ledger,ReviewLedger) or not isinstance(snapshot,MembershipSnapshot):
        raise TypeError("Trusted membership and ledger required")
    if not positive_int(now) or not 0<=now-snapshot.generated_at<=MAX_AGE_SECONDS:
        raise ValueError("Fresh rank evidence required")
    if (not positive_int(discord_id) or not positive_int(attestor_id) or attestor_id not in staff_ids
            or attestor_id==discord_id or verified_evidence is not True):
        raise PermissionError("Independent staff verification required")
    wid=snapshot.primary_wom_ids.get(discord_id)
    identity=snapshot.identity(wid,now=now) if wid is not None else None
    row=(snapshot.rank_evidence or {}).get(discord_id,{})
    if identity is None or not identity.eligible_for_cp() or row.get("prestige_wom_id")!=wid:
        return {"status":"membership_or_evidence_unresolved","queued":[]}
    tier=row.get("ca_tier")
    names={"master":("master ca",),"grandmaster":("master ca","grandmaster ca")}.get(tier,())
    if not names:
        return {"status":"no_eligible_achievement","queued":[]}
    evidence={"discord_id":discord_id,"wom_id":wid,"ca_tier":tier,
              "membership_observed_at":snapshot.generated_at,"attestor_id":attestor_id,
              "classification":"historical_ownership_only"}
    raw=json.dumps(evidence,sort_keys=True,separators=(",",":"),allow_nan=False)
    ref="achievement-proof:rank-snapshot:"+hashlib.sha256(raw.encode()).hexdigest()
    with ledger.transaction() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS reviewed_achievement_observations(
            evidence_ref TEXT PRIMARY KEY,record_json TEXT NOT NULL)""")
        old=db.execute("SELECT record_json FROM reviewed_achievement_observations WHERE evidence_ref=?",(ref,)).fetchone()
        if old is not None and old[0]!=raw:
            raise ValueError("Stored achievement evidence conflict")
        db.execute("INSERT OR IGNORE INTO reviewed_achievement_observations VALUES (?,?)",(ref,raw))
    queued=[]
    for name in names:
        prior=existing_reward(ledger,identity,name)
        if prior["state"] is not None:
            queued.append({**prior,"points":0,"status":"existing_review"})
            continue
        proposal=preview_proposal(identity,name,source="runeprofile",verified_evidence=True,
                                  historical=True,evidence_ref=ref)
        if proposal["status"]!="preview":
            continue
        try:
            state=ledger.submit(proposal["event_key"],discord_id,proposal["category"],
                datetime.fromtimestamp(snapshot.generated_at,timezone.utc),{discord_id:proposal["points"]},
                proposal["policy_version"],ref,attestor_id=attestor_id,
                verified_unlock_acquisition=False)
        except ValueError:
            prior=existing_reward(ledger,identity,name)
            if prior["state"] is None:
                raise
            queued.append({**prior,"points":0,"status":"existing_review"})
            continue
        queued.append({"event_key":proposal["event_key"],"points":proposal["points"],
                       "state":state,"status":"review_staged"})
    return {"status":"preview","queued":queued}
