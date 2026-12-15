"""Bounded live read-only connectivity check; no CP, role or database operation."""
import asyncio
import logging
import os
import re
import secrets
import time
import aiohttp

log=logging.getLogger(__name__)
PATH="/contributions/connectivity"

def config(env):
    if env.get("CP_CONNECTIVITY_PILOT_ENABLED")!="true":
        return None
    url=env.get("CP_CONNECTIVITY_PILOT_URL","")
    token=env.get("CP_CONNECTIVITY_PILOT_TOKEN","")
    if (not re.fullmatch(r"https://[a-z0-9-]+\.up\.railway\.app/contributions/connectivity",url)
            or not re.fullmatch(r"[0-9a-f]{64}",token)
            or token in (env.get("CP_APEX_EVIDENCE_HTTPS_TOKEN"),env.get("CP_TRIAL_PROJECTION_TOKEN"),
                         env.get("DINK_REGISTRY_KEY"),env.get("DINK_ENROLLMENT_KEY"))):
        raise ValueError("Dedicated connectivity pilot scope required")
    return url,token

def validate(data,nonce,now):
    if (not isinstance(data,dict) or set(data)!={"schema_version","nonce","generated_at","members","trials","linked_accounts"}
            or type(data["schema_version"]) is not int or data["schema_version"]!=1 or data["nonce"]!=nonce
            or type(data["generated_at"]) is not int or not 0<=now-data["generated_at"]<=30
            or any(type(data[k]) is not int or not 0<=data[k]<=1000 for k in ("members","trials","linked_accounts"))
            or data["linked_accounts"]<data["members"]+data["trials"]):
        raise ValueError("Invalid or stale aggregate evidence")
    return data

class ProbeRejected(ValueError):
    """Fixed diagnostic codes only; never include response, URLs or credentials."""

async def read_response(response,nonce):
    if response.status!=200:
        raise ProbeRejected("authenticated-status")
    if response.content_type!="application/json":
        raise ProbeRejected("response-content-type")
    directives={part.strip().lower() for part in response.headers.get("Cache-Control","").split(",")}
    if "no-store" not in directives:
        raise ProbeRejected("response-cache-control")
    import json
    raw=bytearray()
    async for chunk in response.content.iter_chunked(1024):
        raw.extend(chunk)
        if len(raw)>4096:
            raise ProbeRejected("response-size")
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:
                raise ValueError("Duplicate field")
            result[key]=value
        return result
    try:
        data=json.loads(raw,object_pairs_hook=unique)
    except (ValueError,UnicodeError):
        raise ProbeRejected("response-json") from None
    try:
        return validate(data,nonce,int(time.time()))
    except ValueError:
        if isinstance(data,dict):
            if data.get("nonce")!=nonce:
                raise ProbeRejected("response-nonce") from None
            if type(data.get("generated_at")) is not int or not 0<=int(time.time())-data["generated_at"]<=30:
                raise ProbeRejected("response-freshness") from None
        raise ProbeRejected("response-aggregate-schema") from None

async def probe(url,token):
    nonce=secrets.token_hex(16)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12),trust_env=False) as session:
        async with session.get(url,allow_redirects=False) as response:
            if response.status!=404:
                raise ProbeRejected("unauthenticated-status")
        async with session.get(url,headers={"Authorization":"Bearer "+token,"X-Novus-Probe-Nonce":nonce,
                    "Accept":"application/json","Cache-Control":"no-store"},allow_redirects=False) as response:
            return await read_response(response,nonce)

async def run_probe(bot,environ=None):
    try:
        settings=config(os.environ if environ is None else environ)
    except ValueError:
        log.warning("CP connectivity pilot configuration unavailable")
        return
    if not settings:
        return
    await bot.wait_until_ready()
    # Bounded attempts allow independent deployment startup; no ongoing polling.
    for attempt in range(6):
        if bot.is_closed():
            return
        try:
            data=await probe(*settings)
            log.info("CP connectivity verified: unauthorized=404 authenticated=200 members=%d trials=%d linked_accounts=%d",
                     data["members"],data["trials"],data["linked_accounts"])
            return
        except Exception as exc:
            reason=str(exc) if isinstance(exc,ProbeRejected) else type(exc).__name__
            log.warning("CP connectivity check unavailable (attempt %d/6, reason=%s); no data or state changed",attempt+1,reason)
            if attempt<5:
                await asyncio.sleep(20)
