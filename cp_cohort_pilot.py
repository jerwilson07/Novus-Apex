"""One-shot private rank/tenure pilot; never creates a CP ledger or writes member state."""
import asyncio
import datetime as dt
import json
import logging
import os
import re
import secrets
import time
from calendar import monthrange
from zoneinfo import ZoneInfo
from collections import Counter
import aiohttp

log=logging.getLogger(__name__)
PATH="/contributions/cohort-preview"
RANKS=("squire","duellist","inquisitor","expert","knight","paladin")
CAP="inquisitor"

def settings(env):
    if env.get("CP_COHORT_PILOT_ENABLED")!="true":
        return None
    token=env.get("CP_COHORT_PILOT_TOKEN","")
    url=env.get("CP_COHORT_PILOT_URL","")
    if (not re.fullmatch(r"https://[a-z0-9-]+\.up\.railway\.app/contributions/cohort-preview",url)
            or not re.fullmatch(r"[0-9a-f]{64}",token)
            or token in (env.get("CP_CONNECTIVITY_PILOT_TOKEN"),env.get("CP_APEX_EVIDENCE_HTTPS_TOKEN"),
                         env.get("CP_TRIAL_PROJECTION_TOKEN"),env.get("DINK_REGISTRY_KEY"),env.get("DINK_ENROLLMENT_KEY"))):
        raise ValueError("Independent cohort scope required")
    return url,token

def unique(pairs):
    result={}
    for k,v in pairs:
        if k in result:
            raise ValueError("Duplicate field")
        result[k]=v
    return result

def validate_and_summarize(data,nonce,now):
    if (not isinstance(data,dict) or set(data)!={"schema_version","nonce","generated_at","rows","unresolved_primary"}
            or type(data["schema_version"]) is not int or data["schema_version"]!=1 or data["nonce"]!=nonce
            or type(data["generated_at"]) is not int or not 0<=now-data["generated_at"]<=30):
        raise ValueError("Invalid cohort envelope")
    rows=data["rows"]
    missing=data["unresolved_primary"]
    if (not isinstance(rows,list) or len(rows)>1000 or not isinstance(missing,dict)
            or set(missing)!={"member","trial"} or any(type(v) is not int or not 0<=v<=1000 for v in missing.values())):
        raise ValueError("Invalid cohort coverage")
    today=dt.datetime.fromtimestamp(data["generated_at"],dt.timezone.utc).astimezone(ZoneInfo("America/New_York")).date()
    seen=set()
    retained,capped=Counter(),Counter()
    members=trials=unresolved=affected=0
    for row in rows:
        if not isinstance(row,dict) or set(row)!={"discord_id","membership","rank","completed_months","effective_tenure_date"}:
            raise ValueError("Invalid cohort row")
        did,kind,rank,months,raw=(row[k] for k in ("discord_id","membership","rank","completed_months","effective_tenure_date"))
        if type(did) is not int or not 0<did<=2**64-1 or did in seen or kind not in ("member","trial"):
            raise ValueError("Invalid member identity")
        seen.add(did)
        if kind=="trial":
            if any(v is not None for v in (rank,months,raw)):
                raise ValueError("Unexpected trial tenure")
            trials+=1
            continue
        members+=1
        if rank is not None and rank not in RANKS:
            raise ValueError("Unknown actual rank")
        if months is not None:
            if type(months) is not int or months<0 or not isinstance(raw,str):
                raise ValueError("Invalid tenure")
            start=dt.date.fromisoformat(raw)
            if raw!=start.isoformat() or start>today:
                raise ValueError("Invalid tenure start")
            expected=(today.year-start.year)*12+today.month-start.month
            expected-=int(min(start.day,monthrange(today.year,today.month)[1])>today.day)
            if expected!=months:
                raise ValueError("Tenure inconsistency")
        elif raw is not None:
            raise ValueError("Unverified tenure date")
        if rank is None or months is None:
            unresolved+=1
            continue
        cap=RANKS[min(RANKS.index(rank),RANKS.index(CAP))]
        retained[rank]+=1
        capped[cap]+=1
        affected+=int(cap!=rank)
    return {"members":members,"trials":trials,"missing_member_primary":missing["member"],
            "missing_trial_primary":missing["trial"],"missing_rank_or_tenure":unresolved,
            "compared":members-unresolved,"affected_by_cap":affected,
            "retain_distribution":{r:retained[r] for r in RANKS},
            "cap_distribution":{r:capped[r] for r in RANKS}}

async def probe(url,token):
    nonce=secrets.token_hex(16)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25),trust_env=False) as session:
        async with session.get(url,allow_redirects=False) as response:
            if response.status!=404:
                raise ValueError("Unauthenticated request not rejected")
        async with session.get(url,allow_redirects=False,headers={"Authorization":"Bearer "+token,
                "X-Novus-Probe-Nonce":nonce,"Accept":"application/json","Cache-Control":"no-store"}) as response:
            if response.status!=200 or response.content_type!="application/json":
                raise ValueError("Authenticated response unavailable")
            if "no-store" not in {p.strip().lower() for p in response.headers.get("Cache-Control","").split(",")}:
                raise ValueError("Unsafe cache control")
            raw=bytearray()
            async for chunk in response.content.iter_chunked(4096):
                raw.extend(chunk)
                if len(raw)>256*1024:
                    raise ValueError("Cohort too large")
            data=json.loads(raw,object_pairs_hook=unique)
            return validate_and_summarize(data,nonce,int(time.time()))

async def run_cohort(bot,environ=None):
    try:
        scope=settings(os.environ if environ is None else environ)
    except ValueError:
        log.warning("CP cohort configuration withheld")
        return
    if scope is None:
        return
    await bot.wait_until_ready()
    from cp_ledger_preflight import inspect_ledger
    ledger_status=await asyncio.to_thread(inspect_ledger)
    log.info("CP ledger preflight summary=%s",json.dumps(ledger_status,sort_keys=True))
    for attempt in range(4):
        if bot.is_closed():
            return
        try:
            result=await probe(*scope)
            # No individual identity, tenure, row, credential or source URL in logs.
            log.info("CP cohort preflight verified unauthorized=404 authenticated=200 summary=%s",json.dumps(result,sort_keys=True))
            return
        except Exception as exc:
            log.warning("CP cohort preflight unavailable attempt=%d reason=%s",attempt+1,type(exc).__name__)
            if attempt<3:
                await asyncio.sleep(30)
