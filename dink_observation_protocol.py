"""Dedicated signed, single-account Dink observation readback protocol.

No tokens, account hash/fingerprint, raw payload, arbitrary URLs, or Discord
posts travel through this bridge. A sequence number is a transport cursor,
not a game-event identity. Requests/responses are independently signed.
"""
import base64
import binascii
import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass
from dink_feed_gate import rsn

PATH="/internal/dink/observations/v1"
MAX_REQUEST=1024
MAX_IMAGE=8*1024*1024
MAX_RESPONSE=12*1024*1024
WINDOW=30
MAX_SCAN=50


def integer(value,*,zero=False):
    return type(value) is int and (0 if zero else 1)<=value<=2**63-1


def hexstring(value,length):
    return isinstance(value,str) and re.fullmatch("[a-f0-9]{"+str(length)+"}",value) is not None


def encode(data):
    return json.dumps(data,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")


def sign(key,purpose,body):
    if not isinstance(key,bytes) or len(key)!=32 or purpose not in (b"request",b"response"):
        raise ValueError("Dedicated observation transport key and purpose required")
    return hmac.new(key,b"novus-dink-observations-v1\0"+purpose+b"\0"+body,hashlib.sha256).hexdigest()


def _unique(pairs):
    result={}
    for k,v in pairs:
        if k in result:
            raise ValueError("Duplicate envelope key")
        result[k]=v
    return result


def _reject(_):
    raise ValueError("Nonfinite envelope value")


def verify(key,purpose,body,signature,limit):
    if not isinstance(body,bytes) or not 0<len(body)<=limit or not hexstring(signature,64):
        raise ValueError("Invalid envelope")
    if not hmac.compare_digest(sign(key,purpose,body),signature):
        raise ValueError("Invalid envelope signature")
    document=json.loads(body.decode("utf-8"),object_pairs_hook=_unique,parse_constant=_reject)
    if not isinstance(document,dict):
        raise ValueError("Invalid envelope")
    return document


def request_fields(document,*,now=None):
    now=int(time.time()) if now is None else now
    if (set(document)!={"nonce","issued_at","wom_id","stream_id","cursor"}
            or not hexstring(document["nonce"],64) or not integer(document["issued_at"])
            or abs(now-document["issued_at"])>WINDOW or not integer(document["wom_id"])
            or not integer(document["cursor"],zero=True)
            or (document["stream_id"] is not None and not hexstring(document["stream_id"],32))):
        raise ValueError("Invalid or expired observation request")
    return document


def export_metadata(metadata,scope):
    """Whitelist persisted loot fields; never transfer correlation secrets or names of items supplied by clients."""
    if (not isinstance(metadata,dict) or metadata.get("type")!="LOOT"
            or metadata.get("status")!="membership_matched_unverified_origin"
            or not integer(metadata.get("wom_id")) or metadata["wom_id"]!=scope):
        raise ValueError("Observation account or type mismatch")
    extra=metadata.get("extra")
    if not isinstance(extra,dict):
        raise ValueError("Malformed observation")
    clean={}
    current_capture=type(extra.get("loot_capture_version")) is int and extra["loot_capture_version"]==2
    if current_capture:
        clean["loot_capture_version"]=2
    # Legacy captures could silently drop malformed item or party fields.
    # Retain their screenshots and metadata, but require fresh manual proof.
    invalid=not current_capture or extra.get("loot_evidence_invalid") is True
    source=extra.get("source")
    if isinstance(source,str) and 1<=len(source)<=120 and not any(ord(c)<32 or ord(c)==127 for c in source):
        clean["source"]=source
    else:
        invalid=True
    rows=extra.get("items")
    if not isinstance(rows,list) or not 1<=len(rows)<=100:
        invalid=True
        rows=[]
    clean["items"]=[]
    ids=set()
    for row in rows:
        if (not isinstance(row,dict) or not integer(row.get("id")) or not integer(row.get("quantity"))
                or row["id"]>2**31-1 or row["quantity"]>2**31-1):
            invalid=True
            continue
        item={"id":row["id"],"quantity":row["quantity"]}
        if row["id"] in ids:
            invalid=True
        ids.add(row["id"])
        price=row.get("reported_price")
        if integer(price,zero=True) and price<=2**31-1:
            item["reported_price"]=price
        clean["items"].append(item)
    if extra.get("reported_party") is not None:
        try:
            party=extra["reported_party"]
            if not isinstance(party,list) or not 1<=len(party)<=100:
                raise ValueError("Invalid report")
            names=sorted(rsn(name) for name in party)
            if len(names)!=len(set(names)):
                raise ValueError("Duplicate report")
            clean["reported_party"]=names
        except ValueError:
            invalid=True
    size=extra.get("reported_team_size")
    if size is not None:
        if integer(size) and size<=100:
            clean["reported_team_size"]=size
            if "reported_party" in clean and len(clean["reported_party"])!=size:
                invalid=True
        else:
            invalid=True
    if invalid:
        clean["loot_evidence_invalid"]=True
    return {"type":"LOOT","status":"membership_matched_unverified_origin",
            "wom_id":scope,"rsn":rsn(metadata.get("rsn")),"extra":clean}


@dataclass(frozen=True)
class ObservationPage:
    stream_id: str
    wom_id: int
    cursor: int
    next_cursor: int
    high_water: int
    status: str
    observation_id: int | None=None
    received_at: int | None=None
    metadata: dict | None=None
    screenshot: bytes | None=None


def response_fields(document,request,*,now=None):
    """Validate signed response, exact account/cursor scope and original image digest."""
    now=int(time.time()) if now is None else now
    expected={"nonce","issued_at","stream_id","wom_id","cursor","next_cursor","high_water","status","observation"}
    if (set(document)!=expected or document["nonce"]!=request["nonce"]
            or not integer(document["issued_at"]) or abs(now-document["issued_at"])>WINDOW
            or document["wom_id"]!=request["wom_id"] or not integer(document["wom_id"])
            or document["cursor"]!=request["cursor"] or not integer(document["cursor"],zero=True)
            or not hexstring(document["stream_id"],32) or not integer(document["high_water"],zero=True)
            or not integer(document["next_cursor"],zero=True)):
        raise ValueError("Mismatched observation response")
    status=document["status"]
    cursor=document["cursor"]
    next_cursor=document["next_cursor"]
    high=document["high_water"]
    stream=document["stream_id"]
    if request["stream_id"] is not None and stream!=request["stream_id"] and status!="stream_changed":
        raise ValueError("Observation stream changed unexpectedly")
    if status in ("gap","stream_changed"):
        if next_cursor!=cursor or document["observation"] is not None:
            raise ValueError("Invalid held observation page")
        return ObservationPage(stream,document["wom_id"],cursor,next_cursor,high,status)
    if status not in ("row","empty") or not cursor<=next_cursor<=high or next_cursor-cursor>MAX_SCAN:
        raise ValueError("Invalid observation cursor")
    if status=="empty":
        if document["observation"] is not None:
            raise ValueError("Unexpected empty observation")
        return ObservationPage(stream,document["wom_id"],cursor,next_cursor,high,status)
    row=document["observation"]
    if (not isinstance(row,dict) or set(row)!={"id","received_at","metadata","image_b64","image_sha256"}
            or not integer(row["id"]) or row["id"]!=next_cursor or next_cursor<=cursor
            or not integer(row["received_at"]) or row["received_at"]>now+WINDOW):
        raise ValueError("Invalid exported observation")
    metadata=export_metadata(row["metadata"],document["wom_id"])
    if metadata!=row["metadata"]:
        raise ValueError("Unexpected observation fields or unsanitized data")
    image=None
    if row["image_b64"] is not None:
        if not isinstance(row["image_b64"],str) or len(row["image_b64"])>4*((MAX_IMAGE+2)//3):
            raise ValueError("Invalid exported screenshot length")
        try:
            image=base64.b64decode(row["image_b64"],validate=True)
        except (ValueError,binascii.Error) as exc:
            raise ValueError("Invalid screenshot encoding") from exc
        if not 0<len(image)<=MAX_IMAGE or hashlib.sha256(image).hexdigest()!=row["image_sha256"]:
            raise ValueError("Exported screenshot digest mismatch")
    elif row["image_sha256"] is not None:
        raise ValueError("Unexpected screenshot digest")
    return ObservationPage(stream,document["wom_id"],cursor,next_cursor,high,status,row["id"],
                           row["received_at"],metadata,image)
