"""Durable private receipt for a staged manual /drop claim.

The receipt keys an interaction, not an OSRS event. The screenshot and claim
are unverified evidence until independent staff establish the canonical event.
No Discord registration, publication, scoring or role changes on import.
"""
from dataclasses import asdict, dataclass
import hashlib
import io
import json
import re
from PIL import Image

from contributions_drop_intake import DropClaim, ItemChoice, queue_verified_claim
from contributions_evidence_archive import EvidenceArchive, Screenshot, image_digest, MAX_IMAGES
from contributions_policy import positive_int, normalize_rsn

MAX_PIXELS = 16_000_000
MAX_RECEIPTS = 10_000
IMAGE_FORMATS = {"image/png":"PNG","image/jpeg":"JPEG","image/webp":"WEBP"}


def verified_image(screenshot):
    """Keep the exact uploaded bytes, after signature and actual decode checks."""
    digest=image_digest(screenshot)
    try:
        with Image.open(io.BytesIO(screenshot.data)) as image:
            if (image.format!=IMAGE_FORMATS.get(screenshot.media_type)
                    or image.width*image.height>MAX_PIXELS or getattr(image,"n_frames",1)!=1):
                raise ValueError("Unsupported screenshot format or dimensions")
            image.verify()
        with Image.open(io.BytesIO(screenshot.data)) as image:
            image.load()
    except (OSError,SyntaxError,Image.DecompressionBombError) as exc:
        raise ValueError("Invalid screenshot") from exc
    return digest


def parse_party(value):
    """Commas/newlines delimit accounts; spaces inside an RSN are preserved."""
    if not isinstance(value,str) or not value.strip() or len(value)>1500:
        raise ValueError("Enter the full party, including yourself")
    names=tuple(normalize_rsn(name) for name in re.split(r"[,\r\n]+",value) if name.strip())
    if not 1<=len(names)<=100 or len(names)!=len(set(names)):
        raise ValueError("Use unique RSNs, including yourself")
    return names


@dataclass(frozen=True)
class ManualReceipt:
    receipt_key: str
    claim: DropClaim
    received_at: int
    archive_ref: str
    proof_digests: tuple


class ManualDropArchive:
    """Store the exact immutable claim and screenshot manifest on the archive volume."""
    def __init__(self,archive):
        if not isinstance(archive,EvidenceArchive):
            raise TypeError("Durable evidence archive required")
        self.archive=archive
        with archive.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS manual_drop_receipts (
                receipt_key TEXT PRIMARY KEY, metadata TEXT NOT NULL, digest TEXT NOT NULL,
                archive_ref TEXT NOT NULL UNIQUE)""")

    @staticmethod
    def _key(interaction_id):
        if not positive_int(interaction_id):
            raise ValueError("Authenticated Discord interaction required")
        return "manual-drop:"+str(interaction_id)

    def retain(self,interaction_id,claim,screenshots,*,received_at):
        key=self._key(interaction_id)
        if not isinstance(claim,DropClaim) or claim.transport!="manual" or not positive_int(received_at):
            raise ValueError("Validated manual claim and received timestamp required")
        if not isinstance(screenshots,(tuple,list)) or not 1<=len(screenshots)<=MAX_IMAGES:
            raise ValueError("One to four screenshots required")
        digests=tuple(verified_image(image) for image in screenshots)
        if len(digests)!=len(set(digests)):
            raise ValueError("Repeated screenshot")
        metadata={"schema_version":1,"receipt_key":key,"received_at":received_at,
                  "claim":asdict(claim),"proof_digests":list(digests)}
        raw=json.dumps(metadata,sort_keys=True,separators=(",",":"),allow_nan=False)
        if len(raw)>5000:
            raise ValueError("Manual claim too large")
        digest=hashlib.sha256(raw.encode()).hexdigest()
        # Commit the receipt and screenshot manifest in one archive database
        # transaction. Failure cannot leave a partial acknowledged claim.
        with self.archive.transaction() as db:
            existing=db.execute("SELECT metadata,digest,archive_ref FROM manual_drop_receipts WHERE receipt_key=?",
                                (key,)).fetchone()
            if existing is not None:
                if existing[:2]!=(raw,digest):
                    raise ValueError("Conflicting manual receipt")
            elif db.execute("SELECT COUNT(*) FROM manual_drop_receipts").fetchone()[0]>=MAX_RECEIPTS:
                raise OverflowError("Manual receipt capacity reached")
            ref=self.archive._retain_in_transaction(db,key,1,screenshots)
            if existing is None:
                db.execute("INSERT INTO manual_drop_receipts VALUES (?,?,?,?)",(key,raw,digest,ref))
            elif existing!=(raw,digest,ref):
                raise ValueError("Conflicting manual receipt")
        # Only acknowledge a submission after manifest and metadata readback.
        return self.read(key)[0]

    def read(self,key):
        """Private readback; the eventual staff adapter must authorize access."""
        if not isinstance(key,str) or not re.fullmatch(r"manual-drop:[1-9][0-9]{0,18}",key):
            raise ValueError("Invalid manual receipt key")
        with self.archive.transaction() as db:
            row=db.execute("SELECT metadata,digest,archive_ref FROM manual_drop_receipts WHERE receipt_key=?",
                           (key,)).fetchone()
        if row is None or hashlib.sha256(row[0].encode()).hexdigest()!=row[1]:
            raise ValueError("Missing or changed manual receipt")
        metadata=json.loads(row[0])
        if (metadata.get("schema_version")!=1 or metadata.get("receipt_key")!=key
                or not positive_int(metadata.get("received_at"))):
            raise ValueError("Invalid retained manual receipt")
        claim=dict(metadata["claim"])
        claim["item"]=ItemChoice(**claim["item"])
        if claim["reported_party"] is not None:
            claim["reported_party"]=tuple(claim["reported_party"])
        claim=DropClaim(**claim)
        if claim.transport!="manual":
            raise ValueError("Invalid manual claim transport")
        images=self.archive.read(key,1,row[2])
        digests=tuple(image_digest(image) for image in images)
        if list(digests)!=metadata["proof_digests"]:
            raise ValueError("Manual screenshot receipt mismatch")
        return ManualReceipt(key,claim,metadata["received_at"],row[2],digests),images

    def page(self,*,after="",limit=25):
        """Bounded private receipt discovery, never a public feed."""
        if (not isinstance(after,str) or (after and not re.fullmatch(r"manual-drop:[1-9][0-9]{0,18}",after))
                or type(limit) is not int or not 1<=limit<=100):
            raise ValueError("Invalid receipt page")
        with self.archive.transaction() as db:
            keys=[row[0] for row in db.execute("SELECT receipt_key FROM manual_drop_receipts WHERE receipt_key>? "
                         "ORDER BY receipt_key LIMIT ?",(after,limit))]
        return [self.read(key)[0] for key in keys]


def queue_attested_receipt(archive,ledger,receipt_key,evidence,snapshot,**kwargs):
    """Use the retained proof and normal shared review path after staff attestation.

    A receipt proves storage, not that an event happened. The caller supplies
    an independently authenticated staff attestor and canonical event identity.
    """
    if not isinstance(archive,ManualDropArchive):
        raise TypeError("Manual receipt archive required")
    receipt,_=archive.read(receipt_key)
    if getattr(evidence,"evidence_ref",None)!=receipt.archive_ref:
        return {"status":"needs_review","reason":"attestation does not reference retained screenshot","awards":{}}
    return queue_verified_claim(ledger,receipt.claim,evidence,snapshot,**kwargs)
