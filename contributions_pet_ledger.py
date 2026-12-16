"""Pet acquisitions are repeatable, but historical ownership never earns CP.

Trusted adapters must attest each actual new acquisition, not an existing
collection-log entry, a reclaimed pet, or a metamorphosis. No live awards.
"""
from datetime import datetime,timezone
import re
import uuid
from contributions_policy import VerifiedIdentity,positive_int,utc,stamp
from contributions_pet_registry import resolve_pet,pet_points
from contributions_ranking_preview import load_draft
from contributions_review_ledger import ReviewLedger
from contributions_drop_ledger_bridge import verified_intake
from contributions_membership import MembershipSnapshot

SOURCE_RE=re.compile(r"(manual|dink):[1-9][0-9]{0,18}\Z")
EVENT_RE=re.compile(r"pet-acquisition:[a-f0-9]{32}\Z")

class PetLedger:
    def __init__(self,ledger):
        if not isinstance(ledger,ReviewLedger):
            raise TypeError("Existing review ledger required")
        self.ledger=ledger
        with ledger.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS pet_acquisitions (
                event_key TEXT PRIMARY KEY, pet_key TEXT NOT NULL,
                discord_id INTEGER NOT NULL,wom_id INTEGER NOT NULL,
                acquired_at TEXT NOT NULL,attestor_id INTEGER NOT NULL,
                evidence_ref TEXT NOT NULL,policy_version TEXT NOT NULL,
                points INTEGER NOT NULL CHECK(points>0))""")
            db.execute("""CREATE TABLE IF NOT EXISTS pet_acquisition_sources (
                source_ref TEXT PRIMARY KEY,event_key TEXT NOT NULL REFERENCES pet_acquisitions(event_key),
                evidence_ref TEXT NOT NULL,attestor_id INTEGER NOT NULL)""")

    def stage(self,identity,key,*,source,attestor_id,staff_ids,evidence_ref,
              acquired_at,observed_at,program_started_at,proof_kind,
              distinct_reviewed=False,same_event_key=None):
        if not isinstance(identity,VerifiedIdentity) or not identity.eligible_for_cp():
            raise PermissionError("Verified member or trial required")
        if not positive_int(attestor_id) or attestor_id not in staff_ids or attestor_id==identity.discord_id:
            raise PermissionError("Independent staff attestation required")
        if resolve_pet(key) is None or not isinstance(source,str) or not SOURCE_RE.fullmatch(source):
            raise ValueError("Named pet and durable source required")
        if proof_kind!="new_acquisition":
            raise ValueError("New acquisition evidence required")
        if not isinstance(evidence_ref,str) or not evidence_ref.startswith("pet-proof:") or len(evidence_ref)>500 or len(evidence_ref)<=len("pet-proof:"):
            raise ValueError("Archived acquisition evidence required")
        acquired,observed,start=map(utc,(acquired_at,observed_at,program_started_at))
        if acquired>observed or observed>datetime.now(timezone.utc):
            raise ValueError("Invalid acquisition or observation time")
        if acquired<start:
            return {"status":"historical_excluded","points":0}
        if type(distinct_reviewed) is not bool or (same_event_key is not None and
                (not isinstance(same_event_key,str) or not EVENT_RE.fullmatch(same_event_key) or distinct_reviewed)):
            raise ValueError("Choose distinct acquisition or existing event")
        at=stamp(acquired)
        config=load_draft()
        if config["transition"]["prior_pets"] is not False or config["transition"]["repeat_pets_kits"]["pets"] is not True:
            raise ValueError("Unexpected pet policy")
        with self.ledger.transaction() as db:
            prior=db.execute("""SELECT a.*,s.evidence_ref AS source_evidence,s.attestor_id AS source_attestor
                FROM pet_acquisition_sources s JOIN pet_acquisitions a USING(event_key)
                WHERE s.source_ref=?""",(source,)).fetchone()
            if prior:
                if (prior["pet_key"],prior["discord_id"],prior["wom_id"],prior["acquired_at"],prior["source_evidence"],prior["source_attestor"])!=(key,identity.discord_id,identity.wom_id,at,evidence_ref,attestor_id) or (same_event_key and prior["event_key"]!=same_event_key):
                    raise ValueError("Conflicting source replay")
                event=prior
            elif same_event_key is not None:
                event=db.execute("SELECT * FROM pet_acquisitions WHERE event_key=?",(same_event_key,)).fetchone()
                if event is None or (event["pet_key"],event["discord_id"],event["wom_id"])!=(key,identity.discord_id,identity.wom_id):
                    raise ValueError("Existing event does not match pet and account")
                if event["acquired_at"]!=at:
                    raise ValueError("Use the verified canonical acquisition timestamp")
                db.execute("INSERT INTO pet_acquisition_sources VALUES (?,?,?,?)",
                           (source,event["event_key"],evidence_ref,attestor_id))
            else:
                if not distinct_reviewed:
                    raise ValueError("Review possible duplicate evidence first")
                if db.execute("SELECT 1 FROM pet_acquisitions WHERE pet_key=? AND wom_id=? AND acquired_at=?",
                              (key,identity.wom_id,at)).fetchone():
                    raise ValueError("Acquisition already reserved; link existing event")
                event_key="pet-acquisition:"+uuid.uuid4().hex
                db.execute("INSERT INTO pet_acquisitions VALUES (?,?,?,?,?,?,?,?,?)",
                    (event_key,key,identity.discord_id,identity.wom_id,at,attestor_id,evidence_ref,
                     config["version"],pet_points(key)))
                db.execute("INSERT INTO pet_acquisition_sources VALUES (?,?,?,?)",(source,event_key,evidence_ref,attestor_id))
                event=db.execute("SELECT * FROM pet_acquisitions WHERE event_key=?",(event_key,)).fetchone()
            event_key=event["event_key"]
            existing=db.execute("SELECT state FROM reviewed_submissions WHERE event_key=?",(event_key,)).fetchone()
            original=db.execute("SELECT source_ref FROM pet_acquisition_sources WHERE event_key=? ORDER BY rowid LIMIT 1",(event_key,)).fetchone()
        if existing:
            return {"status":"existing_review","event_key":event_key,"state":existing["state"],"points":0}
        if original is None or original[0]!=source:
            return {"status":"awaiting_original_proposal","event_key":event_key,"points":0}
        state=self.ledger.submit(event_key,event["discord_id"],"pets",datetime.fromisoformat(event["acquired_at"]),
            {event["discord_id"]:event["points"]},event["policy_version"],event["evidence_ref"],
            attestor_id=event["attestor_id"])
        return {"status":"review_staged","event_key":event_key,"state":state,"points":event["points"]}

def stage_manual_pet(review,pet_ledger,intake_id,*,snapshot,attestor_id,staff_ids,
                     expected_revision,acquired_at,program_started_at,proof_kind,
                     distinct_reviewed=False,same_event_key=None):
    if not isinstance(pet_ledger,PetLedger) or not isinstance(snapshot,MembershipSnapshot):
        raise ValueError("Pet ledger and current membership required")
    evidence,owner,received,digest=verified_intake(review,intake_id,attestor_id,staff_ids,expected_revision)
    claim=evidence["claim"]
    if resolve_pet(claim["item_key"]) is None or claim["party_size"]!=1 or claim["guest_count"]!=0 or len(claim["participants"])!=1:
        raise ValueError("Personal pet acquisition required")
    participant=claim["participants"][0]
    wid=snapshot.primary_wom_ids.get(owner)
    if wid is None or participant["discord_id"]!=owner or participant["wom_id"]!=wid:
        raise PermissionError("Verified primary identity changed")
    identity=snapshot.identity(wid)
    source=f"manual:{intake_id}"
    from contextlib import closing
    import sqlite3
    with closing(sqlite3.connect(review.intake.path,timeout=15)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dink_personal_sources'").fetchone():
            row=db.execute("SELECT record_id,reward_key FROM dink_personal_sources WHERE intake_id=? AND state='staged'",(intake_id,)).fetchall()
            if row:
                if len(row)!=1 or row[0][1]!=claim["item_key"]:
                    raise ValueError("Conflicting automatic pet source")
                source=f"dink:{row[0][0]}"
    return pet_ledger.stage(identity,claim["item_key"],source=source,
        attestor_id=attestor_id,staff_ids=staff_ids,evidence_ref=f"pet-proof:manual:{intake_id}:{expected_revision}:{digest}",
        acquired_at=acquired_at,observed_at=received,program_started_at=program_started_at,
        proof_kind=proof_kind,distinct_reviewed=distinct_reviewed,same_event_key=same_event_key)
