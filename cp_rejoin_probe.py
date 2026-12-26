"""One-shot production-safe authenticated handoff preflight. No CP writes."""
import asyncio
import json
import logging
import os
import hashlib
import io
import re
import sqlite3
from pathlib import Path
from contextlib import closing
from datetime import timedelta
from urllib.error import HTTPError
from urllib.request import Request,build_opener,ProxyHandler,HTTPRedirectHandler
from contributions_rejoin_transport import transport_settings,fetch_document_details,validate_departures

log=logging.getLogger(__name__)

def settings(env):
    if env.get("CP_REJOIN_PROBE_ENABLED")!="true":
        return None
    if env.get("CP_REJOIN_IMPORT_ENABLED")=="true":
        raise ValueError("Read-only preflight requires inactive import")
    return transport_settings(env)

def check_rejection(url,headers,expected):
    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs):
            return None
    opener=build_opener(ProxyHandler({}),NoRedirect())
    try:
        with opener.open(Request(url,headers=headers),timeout=15):
            raise ValueError("Unexpected acceptance of invalid probe")
    except HTTPError as exc:
        try:
            if exc.code!=expected or "no-store" not in {p.strip().lower() for p in exc.headers.get("Cache-Control","").split(",")}:
                raise ValueError("Unexpected access control response") from None
        finally:
            exc.close()

def summarize(histories,document):
    if document["schema_version"]!=3:
        raise ValueError("Aggregate diagnostic schema unavailable")
    grace=first_long=repeat=0
    for episodes in histories.values():
        first=episodes[0]
        if first["rejoined_at"]-first["departed_at"]>timedelta(hours=48):
            first_long+=1
        else:
            grace+=1
        repeat+=len(episodes)-1
    departures=validate_departures(document,document["generated_at"],histories)
    completed=unmatched=waiting=expired=repeat_exits=conflicts=0
    for did,receipts in departures.items():
        history=histories.get(did,[])
        lefts={row["departed_at"] for row in history}
        open_rows=[row for row in receipts if row["departed_at"] not in lefts]
        completed+=len(receipts)-len(open_rows)
        unmatched+=len(open_rows)
        # Match the writer's chronological checks. These are historical
        # receipts, never proof of current absence or authority to reset CP.
        if len(open_rows)>1 or (open_rows and history and
                open_rows[0]["departed_at"]<=history[-1]["rejoined_at"]):
            conflicts+=1
            continue
        for row in open_rows:
            if history:
                repeat_exits+=1
            elif row["verified_at"]-row["departed_at"]>timedelta(hours=48):
                expired+=1
            else:
                waiting+=1
    return {"schema_version":3,"departure_receipts":sum(map(len,departures.values())),
            "completed_departure_receipts":completed,"unmatched_departure_receipts":unmatched,
            "first_awaiting_grace_evidence":waiting,"first_grace_expiry_candidates":expired,
            "repeat_departure_candidates":repeat_exits,"departure_history_conflicts":conflicts,
            "current_absence_inferred":False,"recorded_bindings":document["recorded_bindings"],"verified_members":len(histories),
            "verified_episodes":grace+first_long+repeat,"held_members":document["held_members"],
            "hold_reasons":document["hold_reasons"],"first_grace":grace,
            "first_over_48h":first_long,"repeat_rejoins":repeat,"balance_writes":0}

def probe(url,token):
    check_rejection(url,{},404)
    check_rejection(url,{"Authorization":"Bearer "+token},400)
    histories,document=fetch_document_details(url,token,version=3)
    return summarize(histories,document)

def retained_scope(env):
    """Reuse the previously authorized exact retained receipt, never open an export."""
    if env.get("CP_DINK_RETAINED_IMPORT_ENABLED")=="true":
        return None
    values=[env.get(name,"") for name in ("DINK_RETAINED_TRANSFER_AT","DINK_RETAINED_TRANSFER_ITEM","DINK_RETAINED_TRANSFER_SHA256")]
    if not all(values):
        return None
    at,item,digest=values
    if not re.fullmatch(r"[1-9][0-9]{0,10}",at) or not re.fullmatch(r"[1-9][0-9]{0,9}",item) or not re.fullmatch(r"[0-9a-f]{64}",digest):
        raise ValueError("Invalid retained receipt scope")
    return int(at),int(item),digest

def retained_readback(root,scope):
    """Verify the independent Apex copy in a bounded query-only transaction."""
    from PIL import Image
    root=Path(root)
    at,item,digest=scope
    folder=root/"dink-retained-proof"
    path=folder/f"receipt-{at}-{item}.sqlite3"
    if not root.is_absolute() or root.is_symlink() or not folder.is_dir() or folder.is_symlink() or not path.is_file() or path.is_symlink():
        raise ValueError("Retained proof unavailable")
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=3)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        rows=db.execute("SELECT received,item_id,quantity,sha256,LENGTH(screenshot) FROM retained_receipt LIMIT 2").fetchall()
        if len(rows)!=1:
            raise ValueError("Retained receipt cardinality mismatch")
        received,ident,quantity,saved,size=rows[0]
        if (received,ident)!=(at,item) or type(quantity) is not int or quantity<=0 or saved!=digest or type(size) is not int or not 0<size<=8*1024*1024:
            raise ValueError("Retained receipt metadata mismatch")
        blob=db.execute("SELECT screenshot FROM retained_receipt LIMIT 1").fetchone()[0]
        if not isinstance(blob,bytes) or len(blob)!=size or hashlib.sha256(blob).hexdigest()!=digest:
            raise ValueError("Retained proof digest mismatch")
        with Image.open(io.BytesIO(blob)) as image:
            if image.format not in ("PNG","JPEG","WEBP") or image.width*image.height>20_000_000:
                raise ValueError("Unsupported retained image")
            image.verify()
    return {"archive_verified":True,"receipt_at":at,"item_id":item,"quantity":quantity,"screenshot_bytes":size,
            "independent_party_verified":False,"game_event_verified":False,"cp_writes":0,"public_posts":0}

async def run_probe(bot,environ=None):
    try:
        scope=settings(os.environ if environ is None else environ)
    except ValueError:
        log.warning("CP rejoin preflight configuration withheld")
        return
    if scope is None:
        return
    await bot.wait_until_ready()
    try:
        from cp_role_preflight import live_role_preflight
        result=await live_role_preflight(bot)
        log.info("CP live rank preflight summary=%s",json.dumps(result,sort_keys=True))
    except Exception as exc:
        log.warning("CP live rank preflight withheld reason=%s",type(exc).__name__)
    try:
        retained=retained_scope(os.environ if environ is None else environ)
        if retained is not None:
            if not os.path.ismount("/data"):
                raise ValueError("Persistent volume required")
            result=await asyncio.to_thread(retained_readback,Path("/data"),retained)
            log.info("CP release retained proof readback summary=%s",json.dumps(result,sort_keys=True))
    except Exception as exc:
        log.warning("CP release retained proof readback withheld reason=%s",type(exc).__name__)
    for attempt in range(6):
        if bot.is_closed():
            return
        try:
            result=await asyncio.to_thread(probe,*scope)
            log.info("CP rejoin preflight verified unauthorized=404 invalid_nonce=400 authenticated=200 summary=%s",json.dumps(result,sort_keys=True))
            return
        except Exception as exc:
            log.warning("CP rejoin preflight unavailable attempt=%d reason=%s",attempt+1,type(exc).__name__)
            if attempt<5:
                await asyncio.sleep(30)

