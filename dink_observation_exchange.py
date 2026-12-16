"""Opt-in private observation exchange. No automatic posts or awards."""
import asyncio
import hashlib
import json
import re
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from aiohttp import web
from urllib.parse import urlsplit
from dink_observation_transport import (PATH,MAX_REQUEST,MAX_RESPONSE,sign,verify,
    request_fields,response_fields,next_observation,encode)
from dink_feed_ingress import ObservationQueue

def mount_observation_route(app,queue,key):
    sign(key,b"request",b"")
    lock=asyncio.Lock()
    async def handler(request):
        if lock.locked():
            return web.Response(status=503)
        async with lock:
            if request.content_length is None or not 0<request.content_length<=MAX_REQUEST:
                return web.Response(status=413)
            try:
                raw=await request.read()
                data=verify(key,b"request",raw,request.headers.get("X-Novus-Signature"))
                nonce,after=request_fields(data)
                row=await asyncio.to_thread(next_observation,queue,after)
                body=encode({"nonce":nonce,"issued_at":int(time.time()),"observation":row})
                if len(body)>MAX_RESPONSE:
                    return web.Response(status=503)
                return web.Response(body=body,content_type="application/json",headers={
                    "X-Novus-Signature":sign(key,b"response",body),"Cache-Control":"no-store"})
            except (ValueError,TypeError,KeyError,UnicodeError):
                return web.Response(status=404)
            except sqlite3.Error:
                return web.Response(status=503)
    app.router.add_post(PATH,handler)

class ImportedObservations:
    """Durable local copy with atomic cursor; never renumber remote source IDs."""
    def __init__(self,path):
        self.queue=ObservationQueue(path)
        self.path=self.queue.path
        with closing(sqlite3.connect(self.path,timeout=15)) as db,db:
            db.execute("CREATE TABLE IF NOT EXISTS observation_import_cursor (singleton INTEGER PRIMARY KEY CHECK(singleton=1), last_id INTEGER NOT NULL)")
            db.execute("INSERT OR IGNORE INTO observation_import_cursor VALUES (1,0)")
    def cursor(self):
        with closing(sqlite3.connect(self.path,timeout=15)) as db:
            return db.execute("SELECT last_id FROM observation_import_cursor WHERE singleton=1").fetchone()[0]
    def store(self,row,after):
        metadata=json.dumps(row["metadata"],sort_keys=True,separators=(",",":"))
        fingerprint=hashlib.sha256(metadata.encode()+b"\0"+str(row["received"]).encode()+b"\0"+(row["screenshot"] or b"")).hexdigest()
        with closing(sqlite3.connect(self.path,timeout=15)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            cursor=db.execute("SELECT last_id FROM observation_import_cursor WHERE singleton=1").fetchone()[0]
            if cursor!=after or row["id"]<=cursor:
                raise ValueError("Import cursor changed")
            db.execute("INSERT INTO observations(id,fingerprint,received,metadata,screenshot,status) VALUES (?,?,?,?,?,'observation_only')",
                (row["id"],fingerprint,row["received"],metadata,row["screenshot"]))
            db.execute("UPDATE observation_import_cursor SET last_id=? WHERE singleton=1",(row["id"],))
    async def pull_one(self,session,origin,key):
        parts=urlsplit(origin)
        if (parts.scheme!="https" or not parts.hostname or not re.fullmatch(r"[a-z0-9-]+\.up\.railway\.app",parts.hostname)
            or origin!="https://"+parts.hostname):
            raise ValueError("Explicit Railway HTTPS receiver origin required")
        after=await asyncio.to_thread(self.cursor)
        nonce=secrets.token_hex(32)
        raw=encode({"nonce":nonce,"issued_at":int(time.time()),"after":after})
        async with session.post(origin+PATH,data=raw,allow_redirects=False,timeout=35,headers={
            "Content-Type":"application/json","X-Novus-Signature":sign(key,b"request",raw),"Accept":"application/json"}) as response:
            if response.status!=200 or response.content_type!="application/json":
                raise ValueError("Observation exchange unavailable")
            body=bytearray()
            async for chunk in response.content.iter_chunked(65536):
                body.extend(chunk)
                if len(body)>MAX_RESPONSE:
                    raise ValueError("Observation response too large")
            data=verify(key,b"response",bytes(body),response.headers.get("X-Novus-Signature"))
        row=await asyncio.to_thread(response_fields,data,nonce,after)
        if row is None:
            return None
        await asyncio.to_thread(self.store,row,after)
        return row["id"]
