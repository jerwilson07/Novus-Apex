"""Authenticate retained migration evidence without querying RuneProfile anew.

No activation, command registration or ledger writes. The prelaunch manifest is
never trusted as evidence by itself. Authenticated Sync historical positive
receipts and verified local screenshot archives are reconciled to fresh primary
membership. The timestamp is a readback time, never a claimed acquisition date.
"""
import asyncio
import json
import re
import secrets
import time
from urllib.request import Request,build_opener,ProxyHandler,HTTPRedirectHandler
from contributions_migration_executor import POLICY_COMMIT,REWARDS,digest
from contributions_migration_ledger_audit import key_for
from contributions_membership import MembershipSnapshot,MAX_AGE_SECONDS
from contributions_policy import positive_int

URL="https://novus-sync-production.up.railway.app/contributions/council-migration-website"
MAX_REPORT_BYTES=1024*1024
MAX_EXECUTION_AUDIT_AGE_SECONDS=24*60*60

def fetch_retained_report(token):
    if not isinstance(token,str) or not re.fullmatch(r"[0-9a-f]{64}",token):
        raise ValueError("Dedicated authenticated migration report credential required")
    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs): return None
    nonce=secrets.token_hex(16)
    req=Request(URL,headers={"Authorization":"Bearer "+token,"Accept":"application/json",
        "X-Novus-Probe-Nonce":nonce,"Cache-Control":"no-store"})
    with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=15) as r:
        if r.status!=200 or r.headers.get_content_type()!="application/json":
            raise ValueError("Migration report unavailable")
        raw=r.read(MAX_REPORT_BYTES+1)
    if len(raw)>MAX_REPORT_BYTES:
        raise ValueError("Migration report too large")
    def unique(pairs):
        result={}
        for k,v in pairs:
            if k in result:raise ValueError("Duplicate migration report field")
            result[k]=v
        return result
    d=json.loads(raw,object_pairs_hook=unique)
    now=int(time.time())
    if (not isinstance(d,dict) or set(d)!={"nonce","generated_at","report"} or d["nonce"]!=nonce
            or type(d["generated_at"]) is not int or not 0<=now-d["generated_at"]<=30):
        raise ValueError("Stale or unrelated report response")
    return d["report"]

def reconcile_evidence(manifest,snapshot,report,manual_states,manual_refs,*,now):
    sim=manifest.get("simulation")
    if (not isinstance(sim,dict) or digest(sim)!=manifest.get("fingerprint")
            or sim.get("diagnostic_only") is not True or sim.get("policy_commit")!=POLICY_COMMIT
            or manifest.get("executable") is not False or manifest.get("approved") is not False):
        raise ValueError("Exact diagnostic manifest required")
    if (not isinstance(snapshot,MembershipSnapshot) or type(now) is not int
            or not 0<=now-snapshot.generated_at<=MAX_AGE_SECONDS):
        raise ValueError("Fresh primary membership required")
    if (not isinstance(report,dict) or report.get("diagnostic_only") is not True
            or report.get("policy_commit")!=POLICY_COMMIT
            or type(report.get("roster_revalidated_at")) is not int
            or not 0<=now-report["roster_revalidated_at"]<=MAX_EXECUTION_AUDIT_AGE_SECONDS
            or report["roster_revalidated_at"]!=sim.get("provider_audit_stamp")
            or report["roster_revalidated_at"]!=sim.get("receipt_plan",{}).get("audit_stamp")
            or report["summary"].get("authorized_role_changes")!=0
            or report["summary"].get("final_placements")!=0
            or report["summary"].get("ledger_reconciled") is not False):
        raise ValueError("Retained provider audit changed or expired")
    rows=report.get("members")
    if not isinstance(rows,list) or len(rows)>500:
        raise ValueError("Invalid provider cohort")
    by_owner={}
    for row in rows:
        did,wid=row.get("discord_id"),row.get("wom_id")
        if not positive_int(did) or not positive_int(wid) or did in by_owner or row.get("membership")!="member":
            raise ValueError("Invalid provider owner")
        by_owner[did]=row
    if not isinstance(manual_states,dict) or not isinstance(manual_refs,dict):
        raise ValueError("Manual archive readback required")
    result={}
    for rec in sim["receipt_plan"]["receipts"]:
        did,wid,item,cp,key=(rec[k] for k in ("discord_id","primary_wom_id","achievement","points","event_key"))
        if (not positive_int(did) or not positive_int(wid) or did not in snapshot.active_members
                or snapshot.primary_wom_ids.get(did)!=wid or REWARDS.get(item)!=cp
                or not positive_int(cp) or key!=key_for(did,item) or key in result):
            raise ValueError("Receipt is not a current primary achievement")
        row=by_owner.get(did,{})
        provider=(row.get("wom_id")==wid and row.get("status")=="diagnostic_candidate"
                  and row.get("positive_achievements",{}).get(item)==cp)
        state=manual_states.get(did,{}).get(item)
        if state not in (None,"verified"):
            raise ValueError("Manual proof is held or conflicted")
        manual=state=="verified"
        expected="both" if provider and manual else "provider" if provider else "manual" if manual else None
        if expected is None or rec["evidence"]!=expected:
            raise ValueError("Receipt evidence changed since Council review")
        # Hash the retained exact provider row, and retain the verified archive
        # manifest pointer when manual proof supports the decision.
        refs=[]
        if provider:refs.append("provider:"+digest(row))
        if manual:
            ref=manual_refs.get(key)
            if not isinstance(ref,str) or not 1<=len(ref)<=180:
                raise ValueError("Verified screenshot manifest unavailable")
            refs.append("manual:"+digest(ref))
        result[key]=(wid,item,cp,";".join(refs),now)
    if len(result)!=sim["summary"]["receipt_count"]:
        raise ValueError("Incomplete receipt evidence")
    return result

def configured_loader(token,load_membership,archive_path):
    """Private trusted loader. Call only from authenticated execution adapter."""
    if not callable(load_membership) or not re.fullmatch(r"[0-9a-f]{64}",token or ""):
        raise ValueError("Migration report and membership sources required")
    async def load(manifest):
        from contributions_manual_achievement import read_manual_migration
        report,snapshot=await asyncio.gather(asyncio.to_thread(fetch_retained_report,token),load_membership())
        refs={}
        states=await asyncio.to_thread(read_manual_migration,archive_path,snapshot,now=int(time.time()),verified_refs=refs)
        return snapshot,reconcile_evidence(manifest,snapshot,report,states,refs,now=int(time.time()))
    return load
