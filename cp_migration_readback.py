"""Read-only Council CSV export of a bounded diagnostic, not final placements."""
import csv
import io
import json
import secrets
import time
import aiohttp
from cp_cohort_pilot import unique
from contributions_ranking_preview import load_draft,preview_migration_placement

PATH="/contributions/council-migration-preview"
POLICY_COMMIT="c966a04bc47856e9720dbc6da13c992d3cf087ba"
STATUS={"diagnostic_candidate","rank_or_tenure_missing","profile_missing","incomplete_provider_evidence",
        "provider_paused","provider_unavailable","primary_name_invalid"}
def safe_cell(value):
    if value is None:
        return ""
    value=str(value)
    # Spreadsheet formula injection guard on imported names.
    return "'"+value if value.lstrip().startswith(("=","+","-","@")) else value

def make_csv(doc,nonce,now):
    if (not isinstance(doc,dict) or set(doc)!={"nonce","generated_at","report"}
            or doc["nonce"]!=nonce or type(doc["generated_at"]) is not int or not 0<=now-doc["generated_at"]<=30):
        raise ValueError("Invalid diagnostic envelope")
    report=doc["report"]
    if (not isinstance(report,dict) or report.get("diagnostic_only") is not True or report.get("policy_commit")!=POLICY_COMMIT
            or type(report.get("roster_revalidated_at")) is not int or not 0<=now-report["roster_revalidated_at"]<=86400
            or not isinstance(report.get("members"),list) or not isinstance(report.get("unlinked_members"),list)
            or len(report["members"])+len(report["unlinked_members"])>500
            or report["summary"].get("final_placements")!=0 or report["summary"].get("authorized_role_changes")!=0):
        raise ValueError("Invalid diagnostic report")
    policy=load_draft()
    keys=set(policy["transition"]["retroactive_achievement_keys"])
    out=io.StringIO(newline="")
    writer=csv.writer(out)
    writer.writerow(["Discord ID","WOM ID","RSN","Current rank","Tenure months","Evidence status",
                     "Diagnostic provider CP (not awarded)","Provisional rank","Positive evidence",
                     "Unverified achievements","Final placement ready"])
    seen=set()
    def identity(row):
        did=row["discord_id"]
        if type(did) is not int or did<=0 or did in seen:
            raise ValueError("Invalid diagnostic member")
        seen.add(did)
        return did
    for row in report["members"]:
        did=identity(row)
        if row.get("membership")!="member" or row.get("status") not in STATUS:
            raise ValueError("Invalid diagnostic member status")
        positive={}
        candidate=cp=None
        if row["status"]=="diagnostic_candidate":
            positive=row["positive_achievements"]
            if (not isinstance(positive,dict) or any(key not in keys or type(value) is not int or value!=policy["fixed_points"][key] for key,value in positive.items())
                    or row.get("final_placement_ready") is not False):
                raise ValueError("Invalid CP evidence")
            cp=sum(positive.values())
            candidate=preview_migration_placement(row["completed_months"],cp,verified_active=True,config=policy)["starting_rank"]
            if cp!=row["provider_candidate_cp"] or candidate!=row["candidate_rank"]:
                raise ValueError("Diagnostic rank mismatch")
        writer.writerow([did,row["wom_id"],safe_cell(row["rsn"]),row["rank"],row["completed_months"],row["status"],
                         cp,candidate,"; ".join(sorted(positive)),"; ".join(sorted(keys-set(positive))),"No"])
    for row in report["unlinked_members"]:
        did=identity(row)
        if row["status"]!="primary_unresolved":
            raise ValueError("Invalid unresolved primary")
        writer.writerow([did,"","",row["actual_rank"],"",row["status"],"","","","; ".join(sorted(keys)),"No"])
    return out.getvalue().encode("utf-8-sig"),len(seen)

async def fetch(url,token,did):
    nonce=secrets.token_hex(16)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25),trust_env=False) as session:
        async with session.get(url,allow_redirects=False,headers={"Authorization":"Bearer "+token,
            "X-Novus-Probe-Nonce":nonce,"X-Novus-Council-User":str(did),"Accept":"application/json","Cache-Control":"no-store"}) as response:
            if response.status!=200 or response.content_type!="application/json" or "no-store" not in {v.strip().lower() for v in response.headers.get("Cache-Control","").split(",")}:
                raise ValueError("Diagnostic unavailable")
            data=bytearray()
            async for chunk in response.content.iter_chunked(4096):
                data.extend(chunk)
                if len(data)>512*1024+4096:
                    raise ValueError("Diagnostic too large")
    return make_csv(json.loads(data,object_pairs_hook=unique),nonce,int(time.time()))
