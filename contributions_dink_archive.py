"""Private Apex readback and durable receipt intake for the isolated Dink pilot.

No Discord commands, background jobs, score writes or auto-activation. The
fetch callback must come from the authenticated observation client. An
observation receipt is evidence storage, never proof of an in-game event.
"""
from dataclasses import dataclass
import hashlib
import json
import re

from contributions_drop_intake import dink_claim,queue_verified_claim
from contributions_evidence_archive import EvidenceArchive,Screenshot,image_digest
from contributions_manual_drop import verified_image
from contributions_policy import positive_int
from dink_observation_protocol import ObservationPage,export_metadata,hexstring,integer,encode,MAX_SCAN

MAX_RECEIPTS=10_000


@dataclass(frozen=True)
class DinkReceipt:
    receipt_key: str
    stream_id: str
    observation_id: int
    received_at: int
    metadata: dict
    archive_ref: str | None
    proof_digest: str | None


class DinkImportArchive:
    def __init__(self,archive,*,scope_wom_id,initial_cursor=0):
        if not isinstance(archive,EvidenceArchive) or not positive_int(scope_wom_id) or not integer(initial_cursor,zero=True):
            raise ValueError("Explicit existing archive, pilot account and initial cursor required")
        self.archive=archive
        self.scope_wom_id=scope_wom_id
        with archive.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS dink_import_state (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), wom_id INTEGER NOT NULL,
                stream_id TEXT, cursor INTEGER NOT NULL, blocked_reason TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS dink_observation_receipts (
                receipt_key TEXT PRIMARY KEY, metadata TEXT NOT NULL, digest TEXT NOT NULL,
                archive_ref TEXT UNIQUE)""")
            db.execute("INSERT OR IGNORE INTO dink_import_state VALUES (1,?,NULL,?,NULL)",
                       (scope_wom_id,initial_cursor))
            if db.execute("SELECT wom_id FROM dink_import_state WHERE singleton=1").fetchone()!=(scope_wom_id,):
                raise ValueError("Existing import cursor belongs to another pilot account")

    def position(self):
        with self.archive.transaction() as db:
            row=db.execute("SELECT stream_id,cursor,blocked_reason FROM dink_import_state WHERE singleton=1").fetchone()
        return {"stream_id":row[0],"cursor":row[1],"blocked_reason":row[2]}

    def accept(self,page):
        if (not isinstance(page,ObservationPage) or not positive_int(page.wom_id) or page.wom_id!=self.scope_wom_id
                or not hexstring(page.stream_id,32) or not integer(page.cursor,zero=True)
                or not integer(page.high_water,zero=True) or not integer(page.next_cursor,zero=True)):
            raise ValueError("Authenticated scoped observation page required")
        # Validate proof outside the write lock; no source position advances
        # until every retained proof byte and metadata row commit together.
        key=raw=digest=proof_digest=None
        images=()
        if page.status=="row":
            if (not positive_int(page.observation_id) or page.observation_id!=page.next_cursor
                    or not positive_int(page.received_at) or page.next_cursor<=page.cursor
                    or export_metadata(page.metadata,self.scope_wom_id)!=page.metadata):
                raise ValueError("Invalid import receipt metadata")
            key=f"dink-observation:{page.stream_id}:{page.observation_id}"
            if page.screenshot is not None:
                image=Screenshot("image/png",page.screenshot)
                proof_digest=verified_image(image)
                images=(image,)
            record={"schema_version":1,"receipt_key":key,"stream_id":page.stream_id,
                    "observation_id":page.observation_id,"received_at":page.received_at,
                    "metadata":page.metadata,"proof_digest":proof_digest}
            raw=encode(record).decode("utf-8")
            digest=hashlib.sha256(raw.encode()).hexdigest()
        elif page.status not in ("empty","gap","stream_changed"):
            raise ValueError("Unknown observation status")
        elif any(value is not None for value in (page.observation_id,page.received_at,page.metadata,page.screenshot)):
            raise ValueError("Unexpected observation in non-row response")
        if page.status in ("empty","row") and not page.cursor<=page.next_cursor<=page.high_water:
            raise ValueError("Invalid import cursor range")
        if page.status in ("empty","row") and page.next_cursor-page.cursor>MAX_SCAN:
            raise ValueError("Unbounded import advance")
        if page.status in ("gap","stream_changed") and page.next_cursor!=page.cursor:
            raise ValueError("A gap cannot advance the import cursor")
        with self.archive.transaction() as db:
            stream,cursor,blocked=db.execute("SELECT stream_id,cursor,blocked_reason FROM dink_import_state "
                                             "WHERE singleton=1").fetchone()
            if blocked is not None:
                return {"status":"blocked","reason":blocked,"cursor":cursor}
            if page.cursor!=cursor:
                # A retry of a committed page is harmless only when the
                # exact immutable receipt already exists, including the proof.
                if stream==page.stream_id and key is not None and page.next_cursor<=cursor:
                    old=db.execute("SELECT metadata,digest,archive_ref FROM dink_observation_receipts WHERE receipt_key=?",(key,)).fetchone()
                    if old is not None and old[:2]==(raw,digest):
                        ref=self.archive._retain_in_transaction(db,key,1,images) if images else None
                        if ref==old[2]:
                            return {"status":"already_retained","receipt_key":key,"cursor":cursor}
                raise ValueError("Stale or conflicting observation cursor")
            reason=("stream_changed" if stream is not None and page.stream_id!=stream else
                    page.status if page.status in ("gap","stream_changed") else None)
            if reason is not None:
                db.execute("UPDATE dink_import_state SET blocked_reason=? WHERE singleton=1",(reason,))
                return {"status":"blocked","reason":reason,"cursor":cursor}
            if key is not None:
                old=db.execute("SELECT metadata,digest,archive_ref FROM dink_observation_receipts WHERE receipt_key=?",(key,)).fetchone()
                if old is not None and old[:2]!=(raw,digest):
                    raise ValueError("Conflicting observation receipt")
                if old is None and db.execute("SELECT COUNT(*) FROM dink_observation_receipts").fetchone()[0]>=MAX_RECEIPTS:
                    raise OverflowError("Observation archive capacity reached")
                ref=self.archive._retain_in_transaction(db,key,1,images) if images else None
                if old is None:
                    db.execute("INSERT INTO dink_observation_receipts VALUES (?,?,?,?)",(key,raw,digest,ref))
                elif old[2]!=ref:
                    raise ValueError("Conflicting retained screenshot")
            db.execute("UPDATE dink_import_state SET stream_id=?,cursor=? WHERE singleton=1",
                       (page.stream_id,page.next_cursor))
        if key is not None:
            self.read(key)
        return {"status":"retained" if key else "empty","receipt_key":key,"cursor":page.next_cursor}

    def read(self,key):
        if not isinstance(key,str) or not re.fullmatch("dink-observation:[a-f0-9]{32}:[1-9][0-9]{0,18}",key):
            raise ValueError("Invalid observation receipt key")
        with self.archive.transaction() as db:
            row=db.execute("SELECT metadata,digest,archive_ref FROM dink_observation_receipts WHERE receipt_key=?",(key,)).fetchone()
        if row is None or hashlib.sha256(row[0].encode()).hexdigest()!=row[1]:
            raise ValueError("Missing or changed observation receipt")
        record=json.loads(row[0])
        if (record.get("schema_version")!=1 or record.get("receipt_key")!=key
                or not hexstring(record["stream_id"],32) or not positive_int(record["observation_id"])
                or not positive_int(record["received_at"])
                or key!=f"dink-observation:{record['stream_id']}:{record['observation_id']}"
                or export_metadata(record["metadata"],self.scope_wom_id)!=record["metadata"]):
            raise ValueError("Invalid retained observation metadata")
        images=self.archive.read(key,1,row[2]) if row[2] is not None else ()
        proof=record["proof_digest"]
        if ((proof is None and images) or (proof is not None and
                (len(images)!=1 or image_digest(images[0])!=proof))):
            raise ValueError("Observation proof receipt mismatch")
        return DinkReceipt(key,record["stream_id"],record["observation_id"],record["received_at"],
                           record["metadata"],row[2],proof),images

    def poll_once(self,loader):
        """One authenticated read and local archive transaction; no periodic task started."""
        position=self.position()
        if position["blocked_reason"] is not None:
            return {"status":"blocked","reason":position["blocked_reason"],"cursor":position["cursor"]}
        page=loader(stream_id=position["stream_id"],cursor=position["cursor"])
        return self.accept(page)


def queue_attested_observation(archive,ledger,receipt_key,item_id,evidence,snapshot,**kwargs):
    """Pass a retained Dink screenshot and independent staff verification to the shared review."""
    if not isinstance(archive,DinkImportArchive):
        raise TypeError("Durable Dink observation archive required")
    receipt,images=archive.read(receipt_key)
    if receipt.metadata.get("extra",{}).get("loot_capture_version")!=2:
        return {"status":"needs_review","reason":"legacy observation requires independent manual proof","awards":{}}
    if not images or getattr(evidence,"evidence_ref",None)!=receipt.archive_ref:
        return {"status":"needs_review","reason":"verified retained screenshot required","awards":{}}
    try:
        claim=dink_claim(snapshot,receipt.metadata,item_id=item_id,now=kwargs["now"])
    except (KeyError,ValueError,TypeError):
        return {"status":"needs_review","reason":"observation item or current membership unresolved","awards":{}}
    return queue_verified_claim(ledger,claim,evidence,snapshot,**kwargs)
