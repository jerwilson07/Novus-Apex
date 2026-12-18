"""One-shot production-safe authenticated handoff preflight. No CP writes."""
import asyncio
import json
import logging
import os
from datetime import timedelta
from urllib.error import HTTPError
from urllib.request import Request,build_opener,ProxyHandler,HTTPRedirectHandler
from contributions_rejoin_transport import transport_settings,fetch_document_details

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
    if document["schema_version"]!=2:
        raise ValueError("Aggregate diagnostic schema unavailable")
    grace=first_long=repeat=0
    for episodes in histories.values():
        first=episodes[0]
        if first["rejoined_at"]-first["departed_at"]>timedelta(hours=48):
            first_long+=1
        else:
            grace+=1
        repeat+=len(episodes)-1
    return {"recorded_bindings":document["recorded_bindings"],"verified_members":len(histories),
            "verified_episodes":grace+first_long+repeat,"held_members":document["held_members"],
            "hold_reasons":document["hold_reasons"],"first_grace":grace,
            "first_over_48h":first_long,"repeat_rejoins":repeat,"balance_writes":0}

def probe(url,token):
    check_rejection(url,{},404)
    check_rejection(url,{"Authorization":"Bearer "+token},400)
    histories,document=fetch_document_details(url,token)
    return summarize(histories,document)

async def run_probe(bot,environ=None):
    try:
        scope=settings(os.environ if environ is None else environ)
    except ValueError:
        log.warning("CP rejoin preflight configuration withheld")
        return
    if scope is None:
        return
    await bot.wait_until_ready()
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
