"""Offline bridge for authenticated, durable Dink observations.
No client payload may supply CP or independently authorize an award.
A trusted staff adapter must verify actual party, drop and acquisition time.
"""
import hashlib
import json
from contextlib import closing
from datetime import datetime,timezone
from pathlib import Path
import sqlite3
from contributions_policy import positive_int,normalize_rsn,utc
from contributions_drop_correlation import EventRegistry,source_ref
from contributions_drop_ledger_bridge import stage_canonical_drop
from contributions_membership import MembershipSnapshot
from contributions_manual_drop import verified_roster
from contributions_review_ledger import ReviewLedger
from contributions_valuation import CatalogueEntry
from dink_feed_ingress import ObservationQueue

def observation_digest(metadata,received,screenshot):
    row=(None,metadata,received,screenshot)
    # Same historical digest format as read_observation.
    return hashlib.sha256(row[1].encode()+b"\\0"+str(row[2]).encode()+b"\\0"+row[3]).hexdigest()

def verify_archived_observation(row,expected_digest):
    """Verify the full archived payload, not just its stored digest label."""
    digest,metadata,received,screenshot=row
    canonical=json.dumps(json.loads(metadata),sort_keys=True,separators=(",",":"))
    when=utc(datetime.fromisoformat(received))
    if (digest!=expected_digest or when.microsecond or not isinstance(screenshot,bytes)
            or observation_digest(canonical,int(when.timestamp()),screenshot)!=digest):
        raise ValueError("Archived Dink evidence integrity mismatch")
    return screenshot

def read_observation(queue,record_id):
    if not isinstance(queue,ObservationQueue) or not positive_int(record_id):
        raise ValueError("Durable observation required")
    with closing(sqlite3.connect(queue.path,timeout=15)) as db:
        row=db.execute("SELECT received,metadata,screenshot,status FROM observations WHERE id=?",(record_id,)).fetchone()
    if not row or row[3]!="observation_only" or row[2] is None:
        raise ValueError("Archived Dink screenshot required")
    metadata=json.loads(row[1])
    if metadata.get("status")!="membership_matched_unverified_origin":
        raise ValueError("Authenticated intake record required")
    digest=observation_digest(row[1],row[0],row[2])
    return {"received":datetime.fromtimestamp(row[0],timezone.utc),"metadata":metadata,
            "screenshot":row[2],"digest":digest}

def archive_observation(ledger,record_id,observation):
    """Preserve exact reviewed evidence beyond the pilot queue retention window.
    Local observation IDs are never silently reused for different evidence.
    """
    with ledger.transaction() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS dink_review_archive (
            record_id INTEGER PRIMARY KEY,digest TEXT NOT NULL UNIQUE,
            metadata TEXT NOT NULL,received TEXT NOT NULL,screenshot BLOB NOT NULL)""")
        old=db.execute("SELECT digest,metadata,received,screenshot FROM dink_review_archive WHERE record_id=?",(record_id,)).fetchone()
        if old:
            verify_archived_observation(old,observation["digest"])
        if not old:
            db.execute("INSERT INTO dink_review_archive VALUES (?,?,?,?,?)",
                (record_id,observation["digest"],json.dumps(observation["metadata"],sort_keys=True),
                 observation["received"].isoformat(),observation["screenshot"]))
    return f"dink-drop:{record_id}:{observation['digest']}"

def stage_verified_dink_drop(queue,ledger,registry,record_id,*,snapshot,entry,quote,clan,guests=(),
                             attestor_id,staff_ids,occurred_at,program_started_at,expected_digest,
                             distinct_reviewed=False,same_event_key=None):
    if not isinstance(ledger,ReviewLedger) or not isinstance(registry,EventRegistry) or Path(ledger.path).resolve()!=registry.path.resolve():
        raise ValueError("Shared canonical review database required")
    if not isinstance(snapshot,MembershipSnapshot) or not positive_int(attestor_id) or attestor_id not in staff_ids:
        raise PermissionError("Current membership and staff attestation required")
    observation=read_observation(queue,record_id)
    if observation["digest"]!=expected_digest:
        raise ValueError("Observation changed after review")
    meta=observation["metadata"]
    if meta.get("type")!="LOOT" or not isinstance(entry,CatalogueEntry) or entry.fixed_points is not None:
        raise ValueError("GP-valued loot observation required")
    matches=[r for r in meta.get("extra",{}).get("items",[]) if r.get("id")==entry.item_id]
    if len(matches)!=1 or matches[0].get("quantity")!=1:
        raise ValueError("Single verified drop required")
    occurred=utc(occurred_at)
    if not utc(program_started_at)<=occurred<=observation["received"]:
        raise ValueError("Drop must occur during program and before receipt")
    identity=snapshot.identity(meta["wom_id"])
    recipient_name=normalize_rsn(meta["rsn"])
    if identity is None or not identity.eligible_for_cp() or snapshot.account_names.get(identity.wom_id)!=recipient_name:
        raise PermissionError("Dink recipient no longer verified")
    party=verified_roster(clan,guests)
    for p in party:
        if p.identity is not None:
            if snapshot.identity(p.identity.wom_id)!=p.identity or snapshot.account_names.get(p.identity.wom_id)!=normalize_rsn(p.rsn):
                raise PermissionError("Participant identity changed")
            if p.identity.discord_id==attestor_id:
                raise PermissionError("Staff cannot verify own party")
        elif normalize_rsn(p.rsn) in snapshot.account_names.values():
            raise ValueError("Known clan account cannot be treated as a guest")
    recipient=next((p for p in party if p.identity==identity and normalize_rsn(p.rsn)==recipient_name),None)
    if recipient is None:
        raise ValueError("Actual recipient missing from verified party")
    # A client roster is advisory only. Staff must resolve the actual active party.
    # Retain the complete evidence digest, not the reported price or CP.
    evidence_ref=archive_observation(ledger,record_id,observation)
    return stage_canonical_drop(ledger,registry,source_ref("dink",record_id,entry.item_id),
        owner=identity.discord_id,entry=entry,quote=quote,recipient_record=recipient,
        recipient_name=recipient_name,party=party,occurred=occurred,attestor_id=attestor_id,
        staff_ids=staff_ids,evidence_ref=evidence_ref,
        distinct_reviewed=distinct_reviewed,same_event_key=same_event_key)
