"""Private staff verification for retained manual and Dink receipt proofs.

Explicitly invoked by an authorized adapter. Human attestation is not trusted
game telemetry. No points, message sends, command sync, or role changes.
"""
from dataclasses import dataclass
import hashlib
import json
import re

from contributions_dink_archive import DinkImportArchive
from contributions_dink_review import VerifiedDropEvidence, canonical_drop_key
from contributions_drop_intake import dink_claim, queue_verified_claim
from contributions_evidence_archive import EvidenceArchive, image_digest
from contributions_manual_drop import ManualDropArchive
from contributions_membership import MembershipSnapshot, MAX_AGE_SECONDS
from contributions_policy import normalize_rsn, positive_int, stamp, utc
from contributions_review_ledger import ReviewLedger, identifier

MANUAL_KEY=r"manual-drop:[1-9][0-9]{0,18}"
DINK_KEY=r"dink-observation:[a-f0-9]{32}:[1-9][0-9]{0,18}"


def transport(key):
    if isinstance(key,str):
        if re.fullmatch(MANUAL_KEY,key):
            return "manual"
        if re.fullmatch(DINK_KEY,key):
            return "dink"
    raise ValueError("Invalid retained receipt key")


def verified_party(value,snapshot,now):
    """Each guest is explicitly identified; an unresolved clan account cannot be a guest."""
    if not isinstance(value,str) or not 1<=len(value)<=1500:
        raise ValueError("Full independently verified party required")
    parts=[p.strip() for p in re.split(r"[,\r\n]+",value) if p.strip()]
    if not 1<=len(parts)<=100:
        raise ValueError("Invalid party")
    names={name:wid for wid,name in snapshot.account_names.items()}
    party={}
    for part in parts:
        guest=part.lower().startswith("guest:")
        name=normalize_rsn(part[6:] if guest else part)
        if name in party:
            raise ValueError("Duplicate party account")
        wid=names.get(name)
        if guest:
            if wid is not None:
                raise ValueError("Known roster account cannot be declared a guest")
        elif wid is None or snapshot.identity(wid,now=now) is None:
            raise ValueError("Unresolved clan account; explicitly confirm genuine guests")
        party[name]=None if guest else wid
    return tuple(sorted(party.items()))


def canonical_identity(value):
    # A staff-established identifier from an independent event record; not a
    # generated ID based on a receipt, RSN, timestamp, KC, or screenshot hash.
    value=identifier(value,120,"canonical event")
    if not re.fullmatch(r"[a-z][a-z0-9._-]{1,30}:[A-Za-z0-9._:-]{1,88}",value):
        raise ValueError("Use a stable source namespace and event identifier")
    if value.split(":",1)[0] in {"manual","manual-drop","dink","dink-observation","archive","drop","receipt","discord"}:
        raise ValueError("A transport or receipt identifier is not an independent game event")
    return value


def reference(value):
    if (not isinstance(value,str) or not 8<=len(value.strip())<=500
            or any(ord(ch)<32 or ord(ch)==127 for ch in value)):
        raise ValueError("Independent verification reference required")
    return value.strip()


@dataclass(frozen=True)
class ReceiptDetail:
    key: str
    received_at: int
    archive_ref: str | None
    rsn: str
    source: str
    items: tuple
    reported_party: tuple | None
    reported_team_size: int | None
    invalid: bool


class DropVerification:
    def __init__(self,ledger,archive,*,dink=None):
        if not isinstance(ledger,ReviewLedger) or not isinstance(archive,EvidenceArchive):
            raise TypeError("Shared review ledger and proof archive required")
        if dink is not None and (not isinstance(dink,DinkImportArchive) or dink.archive is not archive):
            raise TypeError("Dink import must use the same proof archive")
        self.ledger,self.archive,self.dink=ledger,archive,dink
        self.manual=ManualDropArchive(archive)
        with archive.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS drop_staff_attestations (
                event_key TEXT PRIMARY KEY, receipt_key TEXT NOT NULL, item_id INTEGER NOT NULL,
                metadata TEXT NOT NULL, digest TEXT NOT NULL, event_archive_ref TEXT NOT NULL UNIQUE,
                UNIQUE(receipt_key,item_id))""")
            db.execute("""CREATE INDEX IF NOT EXISTS drop_attestation_acquisition
                ON drop_staff_attestations(item_id,
                    json_extract(metadata,'$.recipient_wom_id'),
                    json_extract(metadata,'$.occurred_at'))""")
            db.execute("""CREATE TABLE IF NOT EXISTS drop_attestation_images (
                item_id INTEGER NOT NULL, image_digest TEXT NOT NULL, event_key TEXT NOT NULL,
                PRIMARY KEY(item_id,image_digest))""")

    def page(self,kind,*,after="",limit=10):
        if kind not in ("manual","dink") or (kind=="dink" and self.dink is None):
            raise ValueError("Receipt source unavailable")
        if (after and transport(after)!=kind) or type(limit) is not int or not 1<=limit<=25:
            raise ValueError("Invalid receipt page")
        table={"manual":"manual_drop_receipts","dink":"dink_observation_receipts"}[kind]
        with self.archive.transaction() as db:
            return tuple(row[0] for row in db.execute(
                "SELECT receipt_key FROM "+table+" WHERE receipt_key>? ORDER BY receipt_key LIMIT ?",(after,limit)))

    def inspect(self,key):
        """Only an authorized staff adapter may expose this private proof."""
        if transport(key)=="manual":
            receipt,images=self.manual.read(key)
            c=receipt.claim
            return ReceiptDetail(key,receipt.received_at,receipt.archive_ref,c.rsn,c.source,
                ((c.item.item_id,c.quantity),),c.reported_party,c.reported_team_size,False),images
        if self.dink is None:
            raise ValueError("Dink receipt scope is unavailable")
        receipt,images=self.dink.read(key)
        metadata=receipt.metadata
        extra=metadata["extra"]
        party=extra.get("reported_party")
        return ReceiptDetail(key,receipt.received_at,receipt.archive_ref,metadata["rsn"],extra.get("source","Unknown"),
            tuple((row["id"],row["quantity"]) for row in extra["items"]),
            tuple(party) if party is not None else None,extra.get("reported_team_size"),
            extra.get("loot_evidence_invalid") is True),images

    def item_state(self,receipt_key,item_id):
        """Expose only private workflow state, not an approval decision."""
        transport(receipt_key)
        if not positive_int(item_id):
            raise ValueError("Valid item required")
        with self.archive.transaction() as db:
            row=db.execute("SELECT event_key FROM drop_staff_attestations WHERE receipt_key=? AND item_id=?",
                           (receipt_key,item_id)).fetchone()
        if row is None:
            return None
        record,_=self.retained(row[0])
        result=self._existing_result(row[0],{k:v for k,v in record.items()
                             if k not in ("proof_digests","event_archive_ref")})
        return {"event_key":row[0],"attestor_id":record["attestor_id"],
                "state":result["state"] if result else "prepared"}

    def retained(self,event_key):
        """Read back the immutable attestation AND the original/canonical proof."""
        identifier(event_key,160,"event key")
        with self.archive.transaction() as db:
            row=db.execute("""SELECT receipt_key,item_id,metadata,digest,event_archive_ref
                          FROM drop_staff_attestations WHERE event_key=?""",(event_key,)).fetchone()
        if row is None:
            return None
        receipt_key,item_id,raw,digest,event_ref=row
        if hashlib.sha256(raw.encode()).hexdigest()!=digest:
            raise ValueError("Staff attestation changed")
        record=json.loads(raw)
        if (record["event_key"]!=event_key or record["receipt_key"]!=receipt_key
                or record["item_id"]!=item_id or record["event_archive_ref"]!=event_ref
                or canonical_drop_key(record["canonical_event"],item_id)!=event_key):
            raise ValueError("Staff attestation identity mismatch")
        detail,original=self.inspect(receipt_key)
        images=self.archive.read(event_key,1,event_ref)
        if (detail.archive_ref!=record["receipt_archive_ref"]
                or tuple(record["proof_digests"])!=tuple(image_digest(i) for i in images)
                or (item_id,record["quantity"]) not in detail.items or detail.source!=record["source"]
                or images!=original):
            raise ValueError("Staff attestation and retained proof disagree")
        return record,images

    def _prepare(self,key,record,images,valuation):
        """Reserve the canonical item and screenshot aliases before ledger submission."""
        item=record["item_id"]
        digests=tuple(image_digest(i) for i in images)
        if not images or valuation["evidence_ref"]!=record["receipt_archive_ref"] or valuation["item_id"]!=item:
            raise ValueError("Missing attestation proof")
        # Reject a legacy pending item without matching retained attestation.
        with self.ledger.transaction() as db:
            old=db.execute("SELECT 1 FROM reviewed_submissions WHERE event_key=?",(key,)).fetchone()
        if old is not None and self.retained(key) is None:
            raise ValueError("Existing legacy event requires reconciliation")
        with self.archive.transaction() as db:
            # A differently encoded screenshot or independently named event
            # can describe the same acquisition. Hold, never silently merge.
            possible_duplicate=db.execute("""SELECT event_key FROM drop_staff_attestations
                WHERE item_id=? AND json_extract(metadata,'$.recipient_wom_id')=?
                    AND json_extract(metadata,'$.occurred_at')=? AND event_key<>? LIMIT 1""",
                (item,record["recipient_wom_id"],record["occurred_at"],key)).fetchone()
            if possible_duplicate is not None:
                raise ValueError("Possible duplicate acquisition; independent staff reconciliation required")
            event_ref=self.archive._retain_in_transaction(db,key,1,images)
            record=dict(record,event_archive_ref=event_ref,proof_digests=list(digests),
                        prepared_valuation=valuation)
            raw=json.dumps(record,sort_keys=True,separators=(",",":"),allow_nan=False)
            digest=hashlib.sha256(raw.encode()).hexdigest()
            prior=db.execute("SELECT metadata,digest,event_archive_ref FROM drop_staff_attestations WHERE event_key=?",(key,)).fetchone()
            if prior is not None and prior!=(raw,digest,event_ref):
                raise ValueError("Canonical event already has a different staff attestation")
            by_receipt=db.execute("SELECT event_key FROM drop_staff_attestations WHERE receipt_key=? AND item_id=?",
                               (record["receipt_key"],item)).fetchone()
            if by_receipt is not None and by_receipt!=(key,):
                raise ValueError("Receipt item already assigned to another canonical event")
            for proof_digest in digests:
                owner=db.execute("SELECT event_key FROM drop_attestation_images WHERE item_id=? AND image_digest=?",
                                 (item,proof_digest)).fetchone()
                if owner is not None and owner!=(key,):
                    raise ValueError("Same item screenshot already assigned to another event")
            if prior is None:
                db.execute("INSERT INTO drop_staff_attestations VALUES (?,?,?,?,?,?)",
                           (key,record["receipt_key"],item,raw,digest,event_ref))
                db.executemany("INSERT INTO drop_attestation_images VALUES (?,?,?)",
                               [(item,d,key) for d in digests])
        saved,_=self.retained(key)
        if saved!=record:
            raise ValueError("Staff attestation readback failed")

    def _existing_result(self,key,record):
        """Retry without revaluing a previously committed proposal."""
        stored=self.retained(key)
        if stored is None:
            return None
        previous,_=stored
        # An interrupted prepare is safe to retry, but no different attestor,
        # claim, proof or event identity can overwrite it.
        if any(previous.get(k)!=v for k,v in record.items()):
            raise ValueError("Canonical event already has different verification")
        with self.ledger.transaction() as db:
            row=db.execute("""SELECT s.state,s.submitter,s.category,s.occurred_at,
                          p.evidence_ref,p.allocation,a.attestor_id
                          FROM reviewed_submissions s JOIN reviewed_proposals p ON s.event_key=p.event_key AND p.revision=1
                          JOIN reviewed_source_attestors a ON s.event_key=a.event_key
                          WHERE s.event_key=?""",(key,)).fetchone()
        if row is None:
            return None
        valuation=self.ledger.drop_valuation(key)
        if (row["submitter"]!=record["submitter_id"] or row["category"]!="drops"
                or row["occurred_at"]!=record["occurred_at"] or row["attestor_id"]!=record["attestor_id"]
                or row["evidence_ref"]!=record["receipt_archive_ref"] or valuation is None
                or valuation["evidence_ref"]!=row["evidence_ref"] or valuation["item_id"]!=record["item_id"]
                or valuation["awards"]!=json.loads(row["allocation"])
                or ("prepared_valuation" in previous and previous["prepared_valuation"]!=valuation)):
            raise ValueError("Existing proposal and attestation disagree")
        return {"status":"already_recorded","state":row["state"],"event_key":key,
                "awards":dict(valuation["awards"])}

    def attest(self,receipt_key,item_id,*,canonical_event,occurred_at,party,source_reference,confirmed,
               attestor_id,staff_ids,snapshot,latest_prices,now,launch_at):
        if (confirmed is not True or not positive_int(item_id) or not positive_int(attestor_id) or attestor_id not in staff_ids
                or not isinstance(snapshot,MembershipSnapshot) or not positive_int(now)
                or not 0<=now-snapshot.generated_at<=MAX_AGE_SECONDS):
            raise PermissionError("Independent current staff and explicit confirmation required")
        detail,images=self.inspect(receipt_key)
        if detail.invalid or not images or not detail.archive_ref:
            raise ValueError("Unusable or missing retained screenshot")
        event=canonical_identity(canonical_event)
        source_ref=reference(source_reference)
        occurred=utc(occurred_at)
        if occurred.timestamp()>min(now,detail.received_at):
            raise ValueError("Event must have occurred before receipt")
        if occurred<utc(launch_at):
            return {"status":"historical_excluded","awards":{}}
        if transport(receipt_key)=="manual":
            claim,_=self.manual.read(receipt_key)
            claim=claim.claim
            if item_id!=claim.item.item_id:
                raise ValueError("Selected item does not match manual receipt")
        else:
            receipt,_=self.dink.read(receipt_key)
            claim=dink_claim(snapshot,receipt.metadata,item_id=item_id,now=now)
        actual=verified_party(party,snapshot,now)
        owners={snapshot.identity(wid,now=now).discord_id for _,wid in actual if wid is not None}
        if attestor_id==claim.submitter_id or attestor_id in owners:
            raise PermissionError("Staff participant cannot attest own party")
        if claim.wom_id not in {wid for _,wid in actual}:
            raise ValueError("Recipient absent from verified party")
        evidence=VerifiedDropEvidence(event,claim.wom_id,claim.source,item_id,claim.quantity,occurred,
                                      actual,detail.archive_ref,True,True)
        key=canonical_drop_key(event,item_id)
        record={"schema_version":1,"event_key":key,"canonical_event":event,"receipt_key":receipt_key,
                "receipt_archive_ref":detail.archive_ref,"item_id":item_id,"quantity":claim.quantity,
                "source":claim.source,"occurred_at":stamp(occurred),"party":[list(row) for row in actual],
                "recipient_wom_id":claim.wom_id,"submitter_id":claim.submitter_id,
                "attestor_id":attestor_id,"source_reference":source_ref,"human_attested":True,
                "claimed_reward":True,"historical_membership_verified":True,"verified_encounter":True}
        existing=self._existing_result(key,record)
        if existing is not None:
            return existing
        # Recovery after the archive transaction but before ledger submission:
        # reuse the exact independently quoted values, not a new market price.
        # The ordinary queue still rechecks quote freshness, identity, policy
        # and the complete allocation. Old prepared records without a frozen
        # valuation cannot safely be recovered automatically.
        prepared=self.retained(key)
        if prepared is not None:
            valuation=prepared[0].get("prepared_valuation")
            if not isinstance(valuation,dict):
                raise ValueError("Legacy prepared valuation requires private reconciliation")
            quotes=[valuation["quote"]]
            conversion=valuation.get("component_conversion")
            if conversion and "deduction_quote" in conversion:
                quotes.append(conversion["deduction_quote"])
            latest_prices={"data":{str(q["item_id"]):{
                "high":q["gp"],"low":q["gp"],
                "highTime":q["high_time"],"lowTime":q["low_time"]} for q in quotes}}
        def retain(event_key,valuation):
            if event_key!=key:
                raise ValueError("Canonical event mismatch")
            self._prepare(event_key,record,images,valuation)
        return queue_verified_claim(self.ledger,claim,evidence,snapshot,verified_encounter=True,
            attestor_id=attestor_id,staff_ids=staff_ids,latest_prices=latest_prices,now=now,
            launch_at=launch_at,before_submit=retain)

