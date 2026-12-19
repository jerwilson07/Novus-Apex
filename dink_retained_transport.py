"""Scoped recovery of an already-retained Dink screenshot, never an observation cursor.

The old retained archive does not establish stream ID, source encounter, party
or game-event identity. Do not synthesize any of them from this transport.
"""
import asyncio
import base64
import hashlib
import logging
import re
import secrets
import time
from dataclasses import dataclass
from urllib.request import Request,build_opener,HTTPRedirectHandler,ProxyHandler
from aiohttp import web
from dink_observation_protocol import (MAX_REQUEST,MAX_RESPONSE,MAX_IMAGE,WINDOW,
    integer,hexstring,encode,sign,verify)
from dink_receipt_hold import archive_path,read_archive,authorized_scope
from dink_receipt_readback import validate_image

PATH="/internal/dink/retained-receipt/v1"
log=logging.getLogger("novus.dink.pilot")


@dataclass(frozen=True)
class RetainedProof:
    wom_id: int
    received_at: int
    item_id: int
    quantity: int
    reported_unit_gp: int | None
    sha256: str
    image: bytes


def checked_scope(account,received_at,item_id):
    if (account!="vecs" or not integer(received_at) or not integer(item_id)
            or item_id>2**31-1):
        raise ValueError("Exact retained proof scope required")
    return account,received_at,item_id


def request_fields(doc,scope,*,now=None):
    now=int(time.time()) if now is None else now
    if (not isinstance(doc,dict) or set(doc)!={"nonce","issued_at","account","received_at","item_id"}
            or not hexstring(doc["nonce"],64) or not integer(doc["issued_at"])
            or abs(now-doc["issued_at"])>WINDOW):
        raise ValueError("Invalid or stale retained proof request")
    if checked_scope(doc["account"],doc["received_at"],doc["item_id"])!=scope or doc["received_at"]>now:
        raise ValueError("Retained proof scope mismatch")
    return doc


def validate_proof(proof,scope):
    if (not isinstance(proof,RetainedProof)
            or not integer(proof.wom_id) or checked_scope("vecs",proof.received_at,proof.item_id)!=scope
            or not integer(proof.quantity) or proof.quantity>2**31-1
            or (proof.reported_unit_gp is not None and
                (not integer(proof.reported_unit_gp,zero=True) or proof.reported_unit_gp>2**31-1))
            or not hexstring(proof.sha256,64) or not validate_image(proof.image)
            or hashlib.sha256(proof.image).hexdigest()!=proof.sha256):
        raise ValueError("Invalid retained proof")
    return proof


def read_selected(root,registry_loader,scope):
    """Read one exact retained archive, with current pilot membership authorization."""
    now=int(time.time())
    wid=authorized_scope(root,registry_loader(),now)
    row=read_archive(archive_path(root,scope[1],scope[2]))
    if row[0]!=wid:
        raise ValueError("Pilot authorization changed")
    return validate_proof(RetainedProof(*row),scope)


def response_document(proof,request,*,now=None):
    validate_proof(proof,(request["account"],request["received_at"],request["item_id"]))
    return {"nonce":request["nonce"],"issued_at":int(time.time()) if now is None else now,
            "account":"vecs","wom_id":proof.wom_id,"received_at":proof.received_at,"item_id":proof.item_id,
            "quantity":proof.quantity,"reported_unit_gp":proof.reported_unit_gp,
            "sha256":proof.sha256,"image_b64":base64.b64encode(proof.image).decode("ascii")}


def response_fields(doc,request,*,now=None):
    now=int(time.time()) if now is None else now
    if (not isinstance(doc,dict) or set(doc)!={"nonce","issued_at","account","wom_id","received_at",
            "item_id","quantity","reported_unit_gp","sha256","image_b64"}
            or doc["account"]!=request["account"] or doc["nonce"]!=request["nonce"] or not integer(doc["issued_at"])
            or abs(now-doc["issued_at"])>WINDOW or not isinstance(doc["image_b64"],str)
            or len(doc["image_b64"])>4*((MAX_IMAGE+2)//3)):
        raise ValueError("Invalid retained proof response")
    image=base64.b64decode(doc["image_b64"],validate=True)
    return validate_proof(RetainedProof(doc["wom_id"],doc["received_at"],doc["item_id"],
        doc["quantity"],doc["reported_unit_gp"],doc["sha256"],image),
        (request["account"],request["received_at"],request["item_id"]))


def attach_retained_export(app,root,registry_loader,*,key,scope,expected_digest,expires_at):
    """Explicit one-receipt signed endpoint, separate from streaming import."""
    sign(key,b"request",b"")
    scope=checked_scope(*scope)
    if not hexstring(expected_digest,64) or not integer(expires_at):
        raise ValueError("Exact retained digest and transfer expiration required")
    nonces={}
    lock=asyncio.Lock()
    async def serve(request):
        headers={"Cache-Control":"no-store"}
        if (int(time.time())>=expires_at or request.query or request.content_type!="application/json" or request.content_length is None
                or not 0<request.content_length<=MAX_REQUEST):
            return web.Response(status=404,headers=headers)
        try:
            raw=await request.read()
            doc=request_fields(verify(key,b"request",raw,request.headers.get("X-Novus-Observation-Signature"),MAX_REQUEST),scope)
        except (ValueError,TypeError,UnicodeError,RecursionError):
            return web.Response(status=404,headers=headers)
        now=time.monotonic()
        for nonce in tuple(nonces):
            if now-nonces[nonce]>2*WINDOW:
                del nonces[nonce]
        if doc["nonce"] in nonces:
            return web.Response(status=404,headers=headers)
        if lock.locked() or len(nonces)>=10:
            return web.Response(status=503,headers=headers)
        nonces[doc["nonce"]]=now
        try:
            async with lock:
                proof=await asyncio.to_thread(read_selected,root,registry_loader,scope)
                if proof.sha256!=expected_digest or int(time.time())>=expires_at:
                    raise ValueError("Retained proof digest or transfer window mismatch")
                body=encode(response_document(proof,doc))
                if len(body)>MAX_RESPONSE:
                    raise ValueError("Retained response exceeds bound")
                return web.Response(body=body,content_type="application/json",
                    headers={**headers,"X-Novus-Observation-Signature":sign(key,b"response",body)})
        except Exception as exc:
            log.warning("Dink retained proof export withheld reason=%s",type(exc).__name__)
            return web.Response(status=503,headers=headers)
    app.router.add_post(PATH,serve)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def retained_loader(origin,key,*,expected_host,scope):
    if not isinstance(expected_host,str) or not re.fullmatch(r"[a-z0-9-]+\.up\.railway\.app",expected_host) or origin!="https://"+expected_host:
        raise ValueError("Exact Railway HTTPS origin required")
    scope=checked_scope(*scope)
    sign(key,b"request",b"")
    opener=build_opener(ProxyHandler({}),NoRedirect())
    def load():
        doc=request_fields({"nonce":secrets.token_hex(32),"issued_at":int(time.time()),
            "account":scope[0],"received_at":scope[1],"item_id":scope[2]},scope)
        body=encode(doc)
        request=Request(origin+PATH,data=body,method="POST",headers={
            "Content-Type":"application/json","Accept":"application/json","Cache-Control":"no-store",
            "X-Novus-Observation-Signature":sign(key,b"request",body)})
        with opener.open(request,timeout=15) as response:
            if response.status!=200 or response.headers.get_content_type()!="application/json":
                raise ValueError("Retained proof export unavailable")
            raw=response.read(MAX_RESPONSE+1)
            return response_fields(verify(key,b"response",raw,response.headers.get("X-Novus-Observation-Signature"),MAX_RESPONSE),doc)
    return load

def temporary_config(env,flag):
    """Shared exact tuple/digest/expiry; only enabled by explicit service flag."""
    if env.get(flag)!="true":
        return None
    raw=env.get("DINK_RETAINED_TRANSFER_KEY","")
    values=[env.get(name,"") for name in ("DINK_RETAINED_TRANSFER_AT","DINK_RETAINED_TRANSFER_ITEM","DINK_RETAINED_TRANSFER_EXPIRES_AT")]
    digest=env.get("DINK_RETAINED_TRANSFER_SHA256","")
    if not hexstring(raw,64) or not hexstring(digest,64) or not all(re.fullmatch(r"[1-9][0-9]{0,10}",v) for v in values):
        raise ValueError("Explicit single-retained-proof transfer configuration required")
    at,item,expiry=map(int,values)
    now=int(time.time())
    if expiry<=now:
        return None
    if not at<=now or expiry-now>3600:
        raise ValueError("Bounded temporary transfer window required")
    key=bytes.fromhex(raw)
    if any(raw.casefold()==str(env.get(name,"")).casefold() for name in (
            "DINK_REGISTRY_KEY","DINK_ENROLLMENT_KEY","DINK_TOKEN_KEY","DINK_HASH_KEY",
            "DINK_OBSERVATION_EXPORT_KEY","CP_APEX_EVIDENCE_HTTPS_TOKEN","RANKING_REGISTRY_TOKEN",
            "CP_MEMBERSHIP_HTTPS_TOKEN","CP_CONNECTIVITY_PILOT_TOKEN","CP_COHORT_PILOT_TOKEN")):
        raise ValueError("Independent retained-proof key required")
    return checked_scope("vecs",at,item),key,digest,expiry
