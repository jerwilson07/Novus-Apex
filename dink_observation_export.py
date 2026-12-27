"""Explicit read-only, authenticated one-account export of pilot loot observations."""
import asyncio
import base64
import hashlib
import json
import logging
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from aiohttp import web

from dink_observation_protocol import (
    PATH,MAX_REQUEST,MAX_RESPONSE,MAX_SCAN,MAX_IMAGE,WINDOW,integer,hexstring,
    encode,sign,verify,request_fields,export_metadata,
)

log=logging.getLogger("novus.dink.pilot")


def read_page(queue,request,*,scope_wom_id):
    """A read transaction reports missing sequences rather than skipping retention gaps."""
    path=Path(queue.path)
    if path.name!="dink_feed_observations.sqlite3" or not path.is_file() or path.is_symlink():
        raise ValueError("Existing pilot volume required")
    if request["wom_id"]!=scope_wom_id:
        raise ValueError("Observation account outside configured scope")
    cursor=request["cursor"]
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        stream,high=db.execute("SELECT stream_id,last_id FROM observation_stream WHERE singleton=1").fetchone()
        if not hexstring(stream,32) or not integer(high,zero=True):
            raise ValueError("Observation stream state unavailable")
        out={"stream_id":stream,"wom_id":scope_wom_id,"cursor":cursor,
             "next_cursor":cursor,"high_water":high,"status":"empty","observation":None}
        if request["stream_id"] is not None and request["stream_id"]!=stream:
            return dict(out,status="stream_changed")
        if cursor>high:
            return dict(out,status="gap")
        # Do not load multiple screenshots into memory. Scan only metadata,
        # then fetch the one matching permitted observation by its sequence.
        rows=db.execute("SELECT id,received,metadata,status FROM observations WHERE id>? ORDER BY id LIMIT ?",
                        (cursor,MAX_SCAN)).fetchall()
        scanned=cursor
        for row_id,received,raw,status in rows:
            if row_id!=scanned+1:
                return dict(out,status="gap")
            scanned=row_id
            if status!="observation_only" or not isinstance(raw,str) or len(raw)>256*1024:
                raise ValueError("Unexpected observation record")
            metadata=json.loads(raw)
            if not isinstance(metadata,dict):
                raise ValueError("Invalid persisted observation")
            if metadata.get("type")!="LOOT" or metadata.get("wom_id")!=scope_wom_id:
                continue
            sanitized=export_metadata(metadata,scope_wom_id)
            screenshot=db.execute("SELECT screenshot FROM observations WHERE id=?",(row_id,)).fetchone()[0]
            if screenshot is not None and (type(screenshot) is not bytes or not 0<len(screenshot)<=MAX_IMAGE):
                raise ValueError("Invalid persisted screenshot")
            observation={"id":row_id,"received_at":received,"metadata":sanitized,
                         "image_b64":base64.b64encode(screenshot).decode("ascii") if screenshot is not None else None,
                         "image_sha256":hashlib.sha256(screenshot).hexdigest() if screenshot is not None else None}
            return dict(out,status="row",next_cursor=scanned,observation=observation)
        if scanned<high and len(rows)<MAX_SCAN:
            return dict(out,status="gap")
        return dict(out,next_cursor=scanned)


def attach_export(app,queue,*,key,scope_wom_id):
    """Mount the route only after explicit runtime configuration, never by import."""
    sign(key,b"request",b"")
    if not integer(scope_wom_id):
        raise ValueError("Exactly one stable pilot WOM account is required")
    nonces={}
    lock=asyncio.Lock()
    async def serve(request):
        headers={"Cache-Control":"no-store"}
        if (request.query or request.content_type!="application/json" or request.content_length is None
                or not 0<request.content_length<=MAX_REQUEST):
            return web.Response(status=404,headers=headers)
        try:
            raw=await request.read()
            document=verify(key,b"request",raw,request.headers.get("X-Novus-Observation-Signature"),MAX_REQUEST)
            document=request_fields(document)
            if document["wom_id"]!=scope_wom_id:
                raise ValueError("Scope mismatch")
        except (ValueError,TypeError,UnicodeError,RecursionError):
            return web.Response(status=404,headers=headers)
        now=time.monotonic()
        expired=[nonce for nonce,stamp in nonces.items() if now-stamp>2*WINDOW]
        for nonce in expired:
            del nonces[nonce]
        nonce=document["nonce"]
        if nonce in nonces:
            return web.Response(status=404,headers=headers)
        if lock.locked() or len(nonces)>=60:
            return web.Response(status=503,headers={**headers,"Retry-After":"5"})
        nonces[nonce]=now
        try:
            async with lock:
                page=await asyncio.to_thread(read_page,queue,document,scope_wom_id=scope_wom_id)
                body=encode(dict(page,nonce=nonce,issued_at=int(time.time())))
                if len(body)>MAX_RESPONSE:
                    raise ValueError("Observation response exceeds bound")
                return web.Response(body=body,content_type="application/json",
                    headers={**headers,"X-Novus-Observation-Signature":sign(key,b"response",body)})
        except Exception as exc:
            # Never print payloads, account names or keys in operational logs.
            log.warning("Dink observation readback withheld reason=%s",type(exc).__name__)
            return web.Response(status=503,headers=headers)
    app.router.add_post(PATH,serve)
