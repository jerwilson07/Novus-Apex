"""Offline shared event reservation. Similar observations are NOT proof of duplication.

A future trusted staff adapter supplies authenticated, durable source references
and independently verifies whether matching claims are the same in-game drop.
Neither this registry nor a Dink client claim can award CP.
"""
from contextlib import closing
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
import hashlib
import re
import sqlite3
import struct
import uuid
import warnings
from PIL import Image
from contributions_policy import positive_int, utc

SOURCE_REF=re.compile(r"(manual|dink):[1-9][0-9]{0,18}:[1-9][0-9]{0,18}\Z")
EVENT_REF=re.compile(r"drop:[a-f0-9]{32}\Z")

def pixel_digest(data):
    """Match identical decoded pixels across metadata stripping / PNG re-encoding."""
    if not isinstance(data,bytes) or not 0<len(data)<=20*1024*1024:
        raise ValueError("Invalid screenshot")
    with warnings.catch_warnings():
        warnings.simplefilter("error",Image.DecompressionBombWarning)
        with Image.open(BytesIO(data)) as im:
            if im.format not in ("PNG","JPEG","WEBP") or im.width*im.height>25_000_000 or getattr(im,"is_animated",False):
                raise ValueError("Invalid screenshot")
            im.load()
            rgb=im.convert("RGB")
            return hashlib.sha256(struct.pack(">II",*rgb.size)+rgb.tobytes()).hexdigest()

def source_ref(source,record_id,item_id):
    if source not in ("manual","dink") or not positive_int(record_id) or not positive_int(item_id):
        raise ValueError("Durable source and item identity required")
    return f"{source}:{record_id}:{item_id}"

def candidate_matches(manual,dink,*,max_seconds=86400):
    """Compare normalized, unverified claims from trusted storage, not raw webhooks.

    Same item + member and nearby observation times are weak leads only.
    An identical screenshot is stronger evidence but still requires staff review.
    No match does not establish that a drop is unique.
    """
    if not positive_int(max_seconds) or max_seconds>7*86400:
        raise ValueError("Invalid correlation window")
    if manual["item_id"]!=dink["item_id"] or dink["wom_id"] not in manual["member_wom_ids"]:
        return None
    if not positive_int(manual["item_id"]) or not positive_int(dink["wom_id"]):
        raise ValueError("Invalid item or account")
    if manual.get("screenshot") is not None and dink.get("screenshot") is not None:
        if pixel_digest(manual["screenshot"])==pixel_digest(dink["screenshot"]):
            return "matching_pixels"
    if abs((utc(manual["received_at"])-utc(dink["received_at"])).total_seconds())<=max_seconds:
        return "possible_same_drop"
    return None

class EventRegistry:
    """One canonical event key across independent source references.

    Calls must follow independent staff verification of the actual drop.
    The caller must re-use the canonical key when staging the review ledger.
    Replays cannot silently remap a source. Distinct drops remain distinct.
    """
    def __init__(self,path):
        self.path=Path(path)
        with closing(sqlite3.connect(self.path,timeout=15)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS canonical_drop_events (
                event_key TEXT PRIMARY KEY,item_id INTEGER NOT NULL,recipient_wom_id INTEGER NOT NULL,
                attestor_id INTEGER NOT NULL,created_at TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS canonical_drop_sources (
                source_ref TEXT PRIMARY KEY,event_key TEXT NOT NULL REFERENCES canonical_drop_events(event_key),
                attestor_id INTEGER NOT NULL)""")
    def reserve(self,ref,*,item_id,recipient_wom_id,attestor_id,staff_ids,recipient_discord_id,
                same_event_key=None,distinct_reviewed=False):
        if (not isinstance(ref,str) or not SOURCE_REF.fullmatch(ref)
                or not positive_int(item_id) or int(ref.rsplit(":",1)[1])!=item_id
                or not positive_int(recipient_wom_id) or not positive_int(recipient_discord_id)
                or not positive_int(attestor_id) or attestor_id not in staff_ids
                or attestor_id==recipient_discord_id or type(distinct_reviewed) is not bool):
            raise ValueError("Independent verified source and staff attestation required")
        if same_event_key is not None and (not isinstance(same_event_key,str) or not EVENT_REF.fullmatch(same_event_key) or distinct_reviewed):
            raise ValueError("Choose an existing event or attest a distinct event")
        with closing(sqlite3.connect(self.path,timeout=15)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            existing=db.execute("""SELECT e.event_key,e.item_id,e.recipient_wom_id
                FROM canonical_drop_sources s JOIN canonical_drop_events e ON e.event_key=s.event_key
                WHERE s.source_ref=?""",(ref,)).fetchone()
            if existing:
                if existing[1:]!=(item_id,recipient_wom_id) or (same_event_key and existing[0]!=same_event_key):
                    raise ValueError("Conflicting source mapping")
                return {"event_key":existing[0],"status":"already_reserved"}
            if same_event_key:
                event=db.execute("SELECT item_id,recipient_wom_id FROM canonical_drop_events WHERE event_key=?",(same_event_key,)).fetchone()
                if event!=(item_id,recipient_wom_id):
                    raise ValueError("Existing event does not match verified item and recipient")
                key=same_event_key
                status="linked_existing"
            else:
                if not distinct_reviewed:
                    raise ValueError("Review possible duplicates before reserving a distinct drop")
                key="drop:"+uuid.uuid4().hex
                db.execute("INSERT INTO canonical_drop_events VALUES (?,?,?,?,?)",
                           (key,item_id,recipient_wom_id,attestor_id,datetime.now(timezone.utc).isoformat()))
                status="new_event"
            db.execute("INSERT INTO canonical_drop_sources VALUES (?,?,?)",(ref,key,attestor_id))
            return {"event_key":key,"status":status}
