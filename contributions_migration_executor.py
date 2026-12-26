"""Offline, transactional historical CP migration candidate.

No command, web route, Discord, credentials, or production adapter. A future
trusted adapter must authenticate Council approval, current staff, the approved
policy bytes, fresh Sync roster, and archived positive primary-account proof.
A downloaded diagnostic manifest alone can never authorize execution.
"""
import hashlib
import json
from datetime import datetime, timezone
from contributions_policy import positive_int, stamp, utc
from contributions_review_ledger import ReviewLedger, identifier, text
from contributions_membership import MembershipSnapshot, MAX_AGE_SECONDS
from contributions_migration_ledger_audit import inventory, key_for

POLICY_COMMIT = "c966a04bc47856e9720dbc6da13c992d3cf087ba"
REWARDS = {
    "infernal cape":100, "dizana's quiver":100, "fang ornament kit":100,
    "blorva":200, "radiant oathplate":200, "master ca":500, "grandmaster ca":1000,
    "masori crafting kit":50, "menaphite ornament kit":50, "ancient remnant":75,
    "remnant of akkha":75, "remnant of ba-ba":75, "remnant of kephri":75,
    "remnant of zebak":75, "jalrek-jad":50, "ancient fabric":50,
}

def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def verified_only_launch(sim,policy):
    """The signed approval must bind the same explicit launch credit rule
    as the reviewed diagnostic. Legacy unspecific manifests remain strict.
    """
    review=sim.get("unverified_achievement_credit")
    approved=policy.get("transition",{}).get("unverified_achievement_credit")
    if review != approved or approved not in (None,"verified_only"):
        raise ValueError("Unverified achievement credit policy mismatch")
    return approved=="verified_only"


def valid_object(obj, keys):
    if not isinstance(obj,dict) or set(obj)!=set(keys):
        raise ValueError("Invalid migration record")
    return obj

def _setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS reviewed_migration_batches (
        batch_id TEXT PRIMARY KEY, approval_json TEXT NOT NULL, state TEXT NOT NULL
        CHECK(state IN ('applied','reversed')), applied_at TEXT NOT NULL,
        reversal_json TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS reviewed_migration_receipts (
        batch_id TEXT NOT NULL REFERENCES reviewed_migration_batches(batch_id),
        event_key TEXT NOT NULL UNIQUE REFERENCES reviewed_submissions(event_key),
        discord_id INTEGER NOT NULL, points INTEGER NOT NULL,
        evidence_ref TEXT NOT NULL, reviewer INTEGER NOT NULL,
        PRIMARY KEY(batch_id,event_key))""")

def _approval(manifest, approval, policy, staff_ids, council_ids):
    # Deliberately not a signature verifier: adapter must provide authenticated
    # approval and approved policy, not arbitrary Discord/HTTP/file input.
    valid_object(approval, ("fingerprint","policy_digest","policy_version",
                            "cutoff","approval_ref","council_actor",
                            "reviewers","deferred_placement_ids"))
    if (not isinstance(manifest,dict) or manifest.get("kind")!="council_migration_review"
            or manifest.get("schema_version")!=1 or manifest.get("approved") is not False
            or manifest.get("executable") is not False):
        raise ValueError("Expected diagnostic review manifest")
    sim=manifest.get("simulation")
    if (not isinstance(sim,dict) or digest(sim)!=manifest.get("fingerprint")
            or approval["fingerprint"]!=manifest["fingerprint"]
            or sim.get("diagnostic_only") is not True or sim.get("policy_commit")!=POLICY_COMMIT):
        raise ValueError("Review fingerprint mismatch")
    if (not isinstance(policy,dict) or policy.get("approved") is not True
            or policy.get("activation",{}).get("award") is not True
            or policy.get("version")!=approval["policy_version"]
            or digest(policy)!=approval["policy_digest"]):
        raise ValueError("Approved award policy required")
    verified_only_launch(sim,policy)
    version=identifier(approval["policy_version"],80,"policy version")
    if version.startswith(("draft-","council-draft-")):
        raise ValueError("Draft policy cannot execute")
    keys=policy.get("transition",{}).get("retroactive_achievement_keys",[])
    if len(keys)!=len(REWARDS) or set(keys)!=set(REWARDS) or any(
            policy.get("fixed_points",{}).get(k)!=v for k,v in REWARDS.items()):
        raise ValueError("Migration whitelist or CP values changed")
    actor=approval["council_actor"]
    if not positive_int(actor) or actor not in staff_ids or actor not in council_ids:
        raise PermissionError("Current Council authorizer required")
    text(approval["approval_ref"],200,"Council approval reference")
    cutoff=utc(datetime.fromisoformat(approval["cutoff"]))
    if approval["cutoff"]!=stamp(cutoff):
        raise ValueError("Use canonical frozen cutoff")
    review=sim.get("receipt_plan",{})
    if (review.get("policy_commit")!=POLICY_COMMIT or review.get("diagnostic_only") is not True
            or review.get("authorized_awards")!=0):
        raise ValueError("Invalid reviewed receipt plan")
    recs=review.get("receipts")
    members=sim.get("members")
    if not isinstance(recs,list) or not 1<=len(recs)<=5000 or not isinstance(members,list):
        raise ValueError("Invalid batch size")
    by_member={}
    for row in members:
        did=row["discord_id"]
        if not positive_int(did) or did in by_member or not isinstance(row["holds"],list):
            raise ValueError("Invalid reviewed roster")
        by_member[did]=row
    held={did for did,row in by_member.items() if row["holds"]}
    deferred=approval["deferred_placement_ids"]
    if not isinstance(deferred,list) or len(deferred)!=len(set(deferred)) or set(deferred)!=held:
        raise ValueError("Council must explicitly defer all held placements")
    reviewers=approval["reviewers"]
    if not isinstance(reviewers,dict):
        raise ValueError("Receipt reviewers required")
    seen=set(); by_recipient={}
    for rec in recs:
        valid_object(rec,("event_key","discord_id","primary_wom_id","achievement","points","evidence"))
        key,did,wid,item,points=(rec[k] for k in ("event_key","discord_id","primary_wom_id","achievement","points"))
        if (not positive_int(did) or not positive_int(wid) or not positive_int(points)
                or REWARDS.get(item)!=points or key!=key_for(did,item) or key in seen
                or did not in by_member or by_member[did]["primary_wom_id"]!=wid
                or rec["evidence"] not in ("provider","manual","both")):
            raise ValueError("Invalid primary achievement receipt")
        reviewer=reviewers.get(key)
        if not positive_int(reviewer) or reviewer not in staff_ids or reviewer==did:
            raise PermissionError("Independent current staff review required for each receipt")
        seen.add(key); by_recipient[did]=by_recipient.get(did,0)+points
    if set(reviewers)!=seen:
        raise ValueError("Reviewer scope mismatch")
    if any(row["proposed_cp"]!=by_recipient.get(did,0) for did,row in by_member.items()):
        raise ValueError("Member proposal totals differ from reviewed plan")
    summary=sim["summary"]
    if (summary["authorized_awards"]!=0 or summary["authorized_role_changes"]!=0
            or summary["receipt_count"]!=len(recs) or summary["receipt_members"]!=len(by_recipient)
            or summary["proposed_cp"]!=sum(by_recipient.values())):
        raise ValueError("Reviewed summary mismatch")
    return sim, recs, by_member, cutoff, version

def apply_batch(ledger, manifest, *, approval, approved_policy, staff_ids, council_ids, snapshot,
                fresh_proofs, now=None):
    """Apply the approved *whole* receipt plan in one SQLite transaction.

    fresh_proofs is trusted current positive evidence, one entry per receipt:
    (primary_wom_id, achievement, points, evidence_ref, verified_at_epoch). The provider/manual
    validation and approval authentication belong to the future trusted adapter.
    No role changes or trial-acquisition markers are possible here.
    """
    if type(ledger) is not ReviewLedger or not isinstance(snapshot,MembershipSnapshot):
        raise TypeError("Verified ledger and membership snapshot required")
    now=utc(now or datetime.now(timezone.utc))
    sim,recs,members,cutoff,version=_approval(manifest,approval,approved_policy,staff_ids,council_ids)
    if cutoff>now or not 0<=now.timestamp()-snapshot.generated_at<=MAX_AGE_SECONDS:
        raise ValueError("Fresh current roster and past cutoff required")
    linked={did:row["primary_wom_id"] for did,row in members.items() if row["primary_wom_id"] is not None}
    if set(linked)!=snapshot.active_members or any(snapshot.primary_wom_ids.get(did)!=wid for did,wid in linked.items()):
        raise ValueError("Reviewed and current primary roster differ")
    if not isinstance(fresh_proofs,dict) or set(fresh_proofs)!={r["event_key"] for r in recs}:
        raise ValueError("Fresh evidence must cover exact reviewed receipts")
    refs={}
    for rec in recs:
        key=rec["event_key"]
        proof=fresh_proofs[key]
        if (not isinstance(proof,(list,tuple)) or len(proof)!=5 or type(proof[4]) is not int
                or not 0<=now.timestamp()-proof[4]<=MAX_AGE_SECONDS or tuple(proof[:3])!=(
                rec["primary_wom_id"],rec["achievement"],rec["points"])):
            raise ValueError("Fresh evidence does not match receipt")
        raw=text(proof[3],300,"retained evidence reference")
        refs[key]=f"migration:{manifest['fingerprint']}:{raw}"
    # Approval is immutable. A retry after a rollback is never a new grant.
    auth=dict(approval); batch_id=digest(auth)
    raw=json.dumps(auth,sort_keys=True,separators=(",",":"))
    with ledger.transaction() as db:
        _setup(db)
        old=db.execute("SELECT * FROM reviewed_migration_batches WHERE batch_id=?",(batch_id,)).fetchone()
        if old:
            if old["approval_json"]!=raw or old["state"]!="applied":
                raise ValueError("Batch changed or already reversed")
            saved=db.execute("""SELECT r.event_key,r.evidence_ref,s.state
                FROM reviewed_migration_receipts r JOIN reviewed_submissions s USING(event_key)
                WHERE batch_id=?""",(batch_id,)).fetchall()
            if {r["event_key"]:r["evidence_ref"] for r in saved}!=refs or any(r["state"]!="approved" for r in saved):
                raise ValueError("Applied batch no longer matches retained evidence")
            return {"batch_id":batch_id,"state":"already_applied","receipts":len(recs)}
        actual,holds=inventory(db,set(linked),REWARDS,approved_policy["fixed_points"])
        if actual!=sim["ledger_inventory"] or actual["integrity_issues"]:
            raise ValueError("Ledger changed since Council review")
        if any(holds.get(r["discord_id"]) for r in recs):
            raise ValueError("Noncanonical historical credits require reconciliation")
        if any(db.execute("SELECT 1 FROM reviewed_submissions WHERE event_key=?",(r["event_key"],)).fetchone() for r in recs):
            raise ValueError("Existing receipt cannot be imported")
        db.execute("INSERT INTO reviewed_migration_batches VALUES (?,?,'applied',?,NULL)",(batch_id,raw,stamp(now)))
        for rec in recs:
            key,did,points=rec["event_key"],rec["discord_id"],rec["points"]
            reviewer=approval["reviewers"][key]
            cat="progression" if rec["achievement"] in ("master ca","grandmaster ca") else "cosmetics"
            ledger._submit_in_transaction(db,key,did,cat,cutoff,{did:points},version,refs[key],retroactive_unlock=True)
            action="migration-approve:"+digest([batch_id,key])
            ledger._decide_in_transaction(db,key,action,reviewer,"approve",1,staff_ids=staff_ids,
                active_recipient_ids=snapshot.active_members,approved_policy_versions={version},
                reason="Council migration "+batch_id,expected_evidence_ref=refs[key],require_unbound=True)
            db.execute("INSERT INTO reviewed_migration_receipts VALUES (?,?,?,?,?,?)",
                       (batch_id,key,did,points,refs[key],reviewer))
        return {"batch_id":batch_id,"state":"applied","receipts":len(recs)}

def reverse_batch(ledger,batch_id,*,staff_ids,council_ids,reversal):
    """Compensating reversal of only this batch, all-or-nothing and auditable.
    The future trusted adapter must authenticate the separate Council decision.
    """
    if type(ledger) is not ReviewLedger:
        raise TypeError("Verified ledger required")
    identifier(batch_id,64,"batch ID")
    valid_object(reversal,("approval_ref","council_actor","reviewers","reason"))
    actor=reversal["council_actor"]
    if not positive_int(actor) or actor not in staff_ids or actor not in council_ids:
        raise PermissionError("Current Council authorizer required")
    text(reversal["approval_ref"],200,"reversal approval reference")
    reason=text(reversal["reason"],300,"reversal reason")
    raw=json.dumps(reversal,sort_keys=True,separators=(",",":"))
    with ledger.transaction() as db:
        _setup(db)
        old=db.execute("SELECT * FROM reviewed_migration_batches WHERE batch_id=?",(batch_id,)).fetchone()
        if not old:
            raise ValueError("Unknown migration batch")
        rows=db.execute("SELECT * FROM reviewed_migration_receipts WHERE batch_id=? ORDER BY event_key",(batch_id,)).fetchall()
        reviewers=reversal["reviewers"]
        if not rows or not isinstance(reviewers,dict) or set(reviewers)!={r["event_key"] for r in rows}:
            raise ValueError("Reversal must cover exactly the original batch")
        if any(not positive_int(reviewers[r["event_key"]]) or reviewers[r["event_key"]] not in staff_ids
               or reviewers[r["event_key"]]==r["discord_id"] for r in rows):
            raise PermissionError("Independent reviewer required")
        if old["state"]=="reversed":
            if old["reversal_json"]!=raw:
                raise ValueError("Conflicting reversal")
            return {"batch_id":batch_id,"state":"already_reversed","receipts":len(rows)}
        for row in rows:
            key=row["event_key"]
            ledger._decide_in_transaction(db,key,"migration-reverse:"+digest([batch_id,key]),
                reviewers[key],"reverse",1,staff_ids=staff_ids,active_recipient_ids=set(),
                reason="Migration "+batch_id+": "+reason,expected_evidence_ref=row["evidence_ref"],require_unbound=True)
        db.execute("UPDATE reviewed_migration_batches SET state='reversed',reversal_json=? WHERE batch_id=?",(raw,batch_id))
        return {"batch_id":batch_id,"state":"reversed","receipts":len(rows)}
