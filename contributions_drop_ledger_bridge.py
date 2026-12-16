"""Offline bridge from independently verified intake to the existing CP review ledger.

Trusted staff adapters must verify actual participants, drop time, eligibility at
that time, and catalogue/quote provenance. This module stages proposals only.
The draft policy cannot award points, even if a reviewer attempts approval.
"""
from contextlib import closing
from datetime import datetime,timezone
from pathlib import Path
import hashlib
import json
import sqlite3
from contributions_policy import positive_int,normalize_rsn,utc,stamp
from contributions_drop_correlation import EventRegistry,source_ref
from contributions_drop_intake_review import IntakeReview
from contributions_membership import MembershipSnapshot
from contributions_manual_drop import verified_roster
from contributions_ranking_preview import preview_drop,load_draft
from contributions_review_ledger import ReviewLedger
from contributions_valuation import CatalogueEntry,Quote

def verified_intake(review,intake_id,attestor_id,staff_ids,expected_revision):
    if not isinstance(review,IntakeReview) or not all(positive_int(x) for x in (intake_id,attestor_id,expected_revision)) or attestor_id not in staff_ids:
        raise PermissionError("Current staff authorization required")
    evidence=review.evidence_revision(intake_id)
    if not evidence or evidence["state"]!="ready_for_ledger" or evidence["revision"]!=expected_revision:
        raise ValueError("Exact verified intake revision required")
    with closing(sqlite3.connect(review.intake.path,timeout=15)) as db:
        row=db.execute("SELECT owner_id,created_at FROM manual_intake WHERE id=?",(intake_id,)).fetchone()
        action=db.execute("""SELECT actor_id FROM manual_intake_review_actions
            WHERE intake_id=? AND evidence_revision=? AND decision='approve'""",(intake_id,expected_revision)).fetchone()
    if not row or action!=(attestor_id,):
        raise PermissionError("Original independent proof verifier required")
    digests=[evidence["digest"]]+[hashlib.sha256(p["screenshot"]).hexdigest() for p in evidence["additional_proof"]]
    digest=hashlib.sha256(json.dumps(digests,separators=(",",":")).encode()).hexdigest()
    return evidence,row[0],datetime.fromisoformat(row[1]),digest

def stage_verified_drop(review,ledger,registry,intake_id,*,attestor_id,staff_ids,
                        expected_revision,snapshot,entry,quote,recipient,clan,guests=(),
                        occurred_at,program_started_at,distinct_reviewed=False,same_event_key=None):
    """Keep the original price/allocation on replay; linked evidence cannot award twice."""
    if not isinstance(ledger,ReviewLedger) or not isinstance(registry,EventRegistry) or Path(ledger.path).resolve()!=registry.path.resolve():
        raise ValueError("Shared canonical registry and review ledger database required")
    if not isinstance(snapshot,MembershipSnapshot):
        raise ValueError("Current verified membership required")
    evidence,owner,received,digest=verified_intake(review,intake_id,attestor_id,staff_ids,expected_revision)
    claim=evidence["claim"]
    if not isinstance(entry,CatalogueEntry) or entry.fixed_points is not None or claim["item_key"]!=f"item:{entry.item_id}":
        raise ValueError("Verified GP-valued catalogue entry required")
    occurred=utc(occurred_at)
    if not utc(program_started_at)<=occurred<=utc(received):
        raise ValueError("Drop must occur during the program and before submission")
    party=verified_roster(clan,guests)
    claimed={(p["discord_id"],p["wom_id"]) for p in claim["participants"]}
    members=[p for p in party if p.identity is not None]
    actual={(p.identity.discord_id,p.identity.wom_id) for p in members}
    if claimed!=actual or len(party)!=claim["party_size"] or sum(p.confirmed_guest for p in party)!=claim["guest_count"]:
        raise ValueError("Verified party differs from claim; correction required")
    for p in members:
        identity=snapshot.identity(p.identity.wom_id)
        if identity!=p.identity or snapshot.account_names.get(p.identity.wom_id)!=normalize_rsn(p.rsn):
            raise PermissionError("Current participant identity changed")
    if owner not in {p.identity.discord_id for p in members} or attestor_id in {p.identity.discord_id for p in members}:
        raise PermissionError("Independent staff attestation required")
    recipient_name=normalize_rsn(recipient)
    recipient_record=next((p for p in members if normalize_rsn(p.rsn)==recipient_name),None)
    if recipient_record is None:
        raise ValueError("Verified eligible drop recipient required")
    source=source_ref("manual",intake_id,entry.item_id)
    # Automatic observations routed into the shared proof review keep their
    # original canonical Dink source identity, not a second manual event.
    with closing(sqlite3.connect(review.intake.path,timeout=15)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dink_intake_sources'").fetchone():
            routed=db.execute("SELECT record_id,item_id FROM dink_intake_sources WHERE intake_id=? AND state='staged'",(intake_id,)).fetchall()
            if routed:
                if len(routed)!=1 or routed[0][1]!=entry.item_id or recipient_record.identity.discord_id!=owner:
                    raise ValueError("Automatic source identity changed")
                source=source_ref("dink",routed[0][0],entry.item_id)
    return stage_canonical_drop(ledger,registry,source,
        owner=owner,entry=entry,quote=quote,recipient_record=recipient_record,recipient_name=recipient_name,
        party=party,occurred=occurred,attestor_id=attestor_id,staff_ids=staff_ids,
        evidence_ref=f"manual-drop:{intake_id}:{expected_revision}:{digest}",
        distinct_reviewed=distinct_reviewed,same_event_key=same_event_key)

def stage_canonical_drop(ledger,registry,source,*,owner,entry,quote,recipient_record,recipient_name,
                         party,occurred,attestor_id,staff_ids,evidence_ref,
                         distinct_reviewed=False,same_event_key=None,quantity=1):
    """Common scoring implementation; callers MUST independently verify source,
    membership, actual participants, acquisition time and canonical item first.
    """
    if not positive_int(quantity) or quantity!=1:
        raise ValueError("One independently verified drop per canonical event")
    with ledger.transaction() as db:
        prior=db.execute("SELECT event_key FROM canonical_drop_sources WHERE source_ref=?",(source,)).fetchone()
        existing=db.execute("SELECT state FROM reviewed_submissions WHERE event_key=?",(prior[0],)).fetchone() if prior else None
    # Replaying a staged source never needs a new price, and a linked source
    # cannot replace the canonical proposal even if it was verified by the same staff member.
    if same_event_key is None and not existing:
        now=int(datetime.now(timezone.utc).timestamp())
        if not isinstance(quote,Quote) or any(not positive_int(t) or not 0<=now-t<=86400 for t in (quote.high_time,quote.low_time)):
            raise ValueError("Fresh independent Wiki quote required")
        allocation=preview_drop(entry,quote,quantity,recipient_name,party,verified_party=True)
        if allocation["status"]!="preview" or not allocation["awards"]:
            raise ValueError("Drop has no eligible CP allocation")
    reservation=registry.reserve(source,item_id=entry.item_id,recipient_wom_id=recipient_record.identity.wom_id,
        recipient_discord_id=recipient_record.identity.discord_id,attestor_id=attestor_id,staff_ids=staff_ids,
        same_event_key=same_event_key,distinct_reviewed=distinct_reviewed)
    key=reservation["event_key"]
    with ledger.transaction() as db:
        existing=db.execute("SELECT state FROM reviewed_submissions WHERE event_key=?",(key,)).fetchone()
        original=db.execute("SELECT source_ref,attestor_id FROM canonical_drop_sources WHERE event_key=? ORDER BY rowid LIMIT 1",(key,)).fetchone()
    if existing:
        return {"event_key":key,"status":"existing_review","state":existing[0],"awards":{}}
    if same_event_key is not None or original is None or tuple(original)!=(source,attestor_id):
        return {"event_key":key,"status":"awaiting_original_proposal","awards":{}}
    config=load_draft()
    policy=config["version"]
    awards=allocation["awards"]
    record={"policy_version":policy,"evidence_ref":evidence_ref,"item_id":entry.item_id,
            "effective_gp":allocation["effective_gp"],"point_pool":allocation["point_pool"],
            "team_size":allocation["team_size"],"per_person_cap":allocation["per_person_cap"],
            "awards":sorted([did,cp] for did,cp in awards.items()),
            "party":[[normalize_rsn(p.rsn),p.identity.discord_id if p.identity else None,
                      p.identity.wom_id if p.identity else None] for p in party],
            "recipient_wom_id":recipient_record.identity.wom_id,"occurred_at":stamp(occurred),
            "quote":{"item_id":quote.item_id,"gp":quote.gp,"high_time":quote.high_time,"low_time":quote.low_time},
            "valuation":{"source":entry.source,"minimum_gp":entry.minimum_gp,"completed_item_id":entry.completed_item_id,
                         "component_share":[entry.component_share.numerator,entry.component_share.denominator],
                         "component_deduction_gp":entry.component_deduction_gp}}
    try:
        state=ledger.submit(key,owner,"drops",occurred,awards,policy,evidence_ref,
                            attestor_id=attestor_id,drop_valuation=record)
    except ValueError:
        # Concurrent replay cannot replace the immutable first proposal.
        with ledger.transaction() as db:
            existing=db.execute("SELECT state FROM reviewed_submissions WHERE event_key=?",(key,)).fetchone()
        if existing:
            return {"event_key":key,"status":"existing_review","state":existing[0],"awards":{}}
        raise
    return {"event_key":key,"status":"review_staged","state":state,"awards":awards}


def stage_verified_achievement(review,ledger,intake_id,*,attestor_id,staff_ids,expected_revision,
                               snapshot,proof_kind,historical,acquired_at=None,program_started_at=None):
    """Connect archived personal unlock intake to the existing stable member reward key."""
    from contributions_achievement_review import stage_manual_proof,canonical_achievement
    if not isinstance(ledger,ReviewLedger) or not isinstance(snapshot,MembershipSnapshot):
        raise ValueError("Review ledger and current membership required")
    evidence,owner,received,digest=verified_intake(review,intake_id,attestor_id,staff_ids,expected_revision)
    claim=evidence["claim"]
    key=claim["item_key"]
    if not key.startswith("reward:") or claim["party_size"]!=1 or claim["guest_count"]!=0 or len(claim["participants"])!=1:
        raise ValueError("Personal unlock intake required")
    name=canonical_achievement(key.removeprefix("reward:"))
    participant=claim["participants"][0]
    wid=snapshot.primary_wom_ids.get(owner)
    if wid is None or participant["discord_id"]!=owner or participant["wom_id"]!=wid:
        raise PermissionError("Verified primary identity changed")
    identity=snapshot.identity(wid)
    if identity is None or identity.discord_id!=owner or not identity.eligible_for_cp():
        raise PermissionError("Current eligible member or trial required")
    ref=f"achievement-proof:manual:{intake_id}:{expected_revision}:{digest}"
    return stage_manual_proof(ledger,identity,name,attestor_id=attestor_id,staff_ids=staff_ids,
        archived_evidence_ref=ref,proof_kind=proof_kind,historical=historical,
        observed_at=received,acquired_at=acquired_at,program_started_at=program_started_at)
