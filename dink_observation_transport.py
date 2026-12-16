"""Private authenticated pull protocol; no webhook token or account hash exported.

Transfer one durable observation per response. Source remains unverified until
staff reviews the proof. A dedicated HMAC key, nonce and short timestamp bind
the response to the requesting Apex instance.
"""
import base64
import hashlib
import hmac
import json
import re
import time
from contextlib import closing
import sqlite3
from dink_feed_ingress import ObservationQueue,MAX_IMAGE,checked_image
from contributions_policy import positive_int
from dink_membership_protocol import encode,unique,reject

PATH="/internal/dink/observations/v1"
MAX_REQUEST=1024
MAX_RESPONSE=12*1024*1024
WINDOW=30

def sign(key,purpose,body):
    if not isinstance(key,bytes) or len(key)!=32 or purpose not in (b"request",b"response"):
        raise ValueError("Dedicated observation transport key required")
    return hmac.new(key,b"novus-dink-observations-v1\0"+purpose+b"\0"+body,hashlib.sha256).hexdigest()

def verify(key,purpose,body,signature):
    limit=MAX_REQUEST if purpose==b"request" else MAX_RESPONSE
    if not isinstance(body,bytes) or not 0<len(body)<=limit or not isinstance(signature,str) or not re.fullmatch("[a-f0-9]{64}",signature):
        raise ValueError("Invalid observation envelope")
    if not hmac.compare_digest(sign(key,purpose,body),signature):
        raise ValueError("Invalid signature")
    result=json.loads(body.decode("utf-8"),object_pairs_hook=unique,parse_constant=reject)
    if not isinstance(result,dict):
        raise ValueError("Invalid envelope")
    return result

def request_fields(data,now=None):
    now=int(time.time()) if now is None else now
    if (set(data)!={"nonce","issued_at","after"} or not isinstance(data["nonce"],str)
            or not re.fullmatch("[a-f0-9]{64}",data["nonce"])
            or type(data["issued_at"]) is not int or abs(now-data["issued_at"])>WINDOW
            or type(data["after"]) is not int or not 0<=data["after"]<=2**63-1):
        raise ValueError("Invalid observation request")
    return data["nonce"],data["after"]

def next_observation(queue,after):
    if not isinstance(queue,ObservationQueue):
        raise ValueError("Dedicated observation queue required")
    with closing(sqlite3.connect(queue.path,timeout=10)) as db:
        row=db.execute("""SELECT id,received,metadata,screenshot FROM observations
            WHERE id>? AND status='observation_only' ORDER BY id LIMIT 1""",(after,)).fetchone()
    if row is None:
        return None
    metadata=json.loads(row[2])
    # Account fingerprints are private receiver metadata, not necessary to
    # correlate an already authenticated observation in Apex.
    metadata.pop("account_fingerprint",None)
    return {"id":row[0],"received":row[1],"metadata":metadata,
            "screenshot":base64.b64encode(row[3]).decode("ascii") if row[3] is not None else None}

def response_fields(data,nonce,after,now=None):
    now=int(time.time()) if now is None else now
    if (set(data)!={"nonce","issued_at","observation"} or data["nonce"]!=nonce
            or type(data["issued_at"]) is not int or abs(now-data["issued_at"])>WINDOW):
        raise ValueError("Stale or mismatched observation response")
    row=data["observation"]
    if row is None:
        return None
    if (not isinstance(row,dict) or set(row)!={"id","received","metadata","screenshot"}
            or not positive_int(row["id"]) or row["id"]<=after or not positive_int(row["received"])
            or row["received"]>now+WINDOW or not isinstance(row["metadata"],dict)
            or row["metadata"].get("status")!="membership_matched_unverified_origin"
            or "account_fingerprint" in row["metadata"]):
        raise ValueError("Invalid observation record")
    from dink_feed_gate import ALLOWED_TYPES,rsn,DROPS_CHANNEL_ID
    meta=row["metadata"]
    if (meta.get("type") not in ALLOWED_TYPES or not positive_int(meta.get("wom_id"))
            or rsn(meta.get("rsn"))!=meta["rsn"] or meta.get("destination_id")!=DROPS_CHANNEL_ID
            or not isinstance(meta.get("extra"),dict)):
        raise ValueError("Invalid observation metadata")
    screenshot=row["screenshot"]
    if screenshot is not None:
        if not isinstance(screenshot,str) or len(screenshot)>4*((MAX_IMAGE+2)//3):
            raise ValueError("Invalid screenshot encoding")
        raw=base64.b64decode(screenshot,validate=True)
        # Validate the image but preserve the exact original transport bytes.
        checked_image(raw)
        screenshot=raw
    return dict(row,screenshot=screenshot)
