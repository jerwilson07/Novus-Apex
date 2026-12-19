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

def summarize_next_gates(data,nonce,now,totals):
    """Compare current and capped ranks against reviewed CP; return aggregates only.

    This scoped source does not transport trial episodes, CA or raid KC. Do not
    synthesize this missing evidence or substitute lifetime CP for trial CP.
    """
    coverage=validate_and_summarize(data,nonce,now)
    if not isinstance(totals,dict):
        raise ValueError("Reviewed ledger totals required")
    from contributions_ranking_preview import load_draft,preview_rank
    config=load_draft()
    ranks=[gate["rank"] for gate in config["rank_gates"]]
    cap=config["transition"]["grandfather_membership_max_rank"]
    if cap not in ranks or any(rank not in ranks for rank in RANKS):
        raise ValueError("Cohort policy mismatch")

    def fresh_counts():
        return {"compared":0,"cp_shortfall":0,"tenure_shortfall":0,
                "both_shortfalls":0,"additional_evidence_required":0,
                "not_eligible":0,"eligible_preview":0,"review_required":0,
                "highest_rank":0,"next_rank_distribution":{rank:0 for rank in ranks}}
    scenarios={"retain_current":fresh_counts(),"draft_cap":fresh_counts()}
    for row in data["rows"]:
        if row["membership"]!="member" or row["rank"] is None or row["completed_months"] is None:
            continue
        did=row["discord_id"]
        balance=totals.get(did,{"lifetime":0})
        points=balance.get("lifetime") if isinstance(balance,dict) else None
        if type(points) is not int or points<0:
            raise ValueError("Invalid reviewed CP balance")
        for name,rank in (("retain_current",row["rank"]),
                          ("draft_cap",ranks[min(ranks.index(row["rank"]),ranks.index(cap))])):
            counts=scenarios[name]
            counts["compared"]+=1
            index=ranks.index(rank)
            if index+1==len(ranks):
                counts["highest_rank"]+=1
                continue
            target=ranks[index+1]
            counts["next_rank_distribution"][target]+=1
            result=preview_rank(target,row["completed_months"],points,verified_active=True,config=config)
            cp=result["points_remaining"]>0
            tenure=result["months_remaining"]>0
            counts["cp_shortfall"]+=int(cp)
            counts["tenure_shortfall"]+=int(tenure)
            counts["both_shortfalls"]+=int(cp and tenure)
            status=result["status"]
            if status=="pending_policy_or_evidence":
                counts["additional_evidence_required"]+=1
            elif status in ("not_eligible","eligible_preview","review_required"):
                counts[status]+=1
            else:
                raise ValueError("Unexpected next-rank status")
    return {"status":"read_only_preview","approved":False,"policy_version":config["version"],
            "membership_evidence_observed_at":data["generated_at"],"reviewed_cp_as_of":now,
            "unresolved_primary_members":coverage["missing_member_primary"],
            "unresolved_rank_or_tenure":coverage["missing_rank_or_tenure"],
            "trials_held_without_episode_evidence":coverage["trials"]+coverage["missing_trial_primary"],
            "scenarios":scenarios,"selected_migration":"squire_retroactive_placement",
            "selected_migration_status":"requires_full_verified_retroactive_evidence","authorized_role_changes":[]}


def read_next_gate_summary(data,nonce,now,ledger):
    from contributions_reports import ContributionReports
    from cp_vecs_profile_pilot import PilotReadOnlyLedger
    # Require an existing read-only pilot ledger. No creation, backfill,
    # estimated CP, historical PB import or member mutations.
    if not isinstance(ledger,PilotReadOnlyLedger):
        raise ValueError("Read-only cohort ledger required")
    validate_and_summarize(data,nonce,int(time.time()))
    totals=ContributionReports(ledger)._totals(dt.datetime.fromtimestamp(now,dt.timezone.utc))
    result=summarize_next_gates(data,nonce,now,totals)
    if not 0<=int(time.time())-data["generated_at"]<=30:
        raise ValueError("Cohort expired during ledger read")
    return result


async def probe(url,token,*,ledger=None):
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
            now=int(time.time())
            summary=validate_and_summarize(data,nonce,now)
    if ledger is not None:
        try:
            summary["next_gate_audit"]=await asyncio.wait_for(
                asyncio.to_thread(read_next_gate_summary,data,nonce,now,ledger),timeout=5)
        except Exception as exc:
            log.warning("CP cohort next-gate audit held reason=%s",type(exc).__name__)
            summary["next_gate_audit"]={"status":"reviewed_cp_unavailable"}
    return summary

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
    ledger=None
    if ledger_status["status"]=="readable_schema":
        try:
            from pathlib import Path
            from cp_vecs_profile_pilot import PilotReadOnlyLedger
            ledger=await asyncio.to_thread(PilotReadOnlyLedger,Path("/data"))
        except Exception as exc:
            log.warning("CP cohort ledger held reason=%s",type(exc).__name__)
    for attempt in range(4):
        if bot.is_closed():
            return
        try:
            result=await probe(*scope,ledger=ledger)
            if ledger is None:
                result["next_gate_audit"]={"status":"reviewed_cp_unavailable"}
            # No individual identity, tenure, row, credential or source URL in logs.
            log.info("CP cohort preflight verified unauthorized=404 authenticated=200 summary=%s",json.dumps(result,sort_keys=True))
            return
        except Exception as exc:
            log.warning("CP cohort preflight unavailable attempt=%d reason=%s",attempt+1,type(exc).__name__)
            if attempt<3:
                await asyncio.sleep(30)
