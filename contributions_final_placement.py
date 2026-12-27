"""Post-batch placement planner and authenticated execution handoff.

Read actual net lifetime CP, not the historical preview's hypothetical amounts.
A signed placement is separate from CP authorization. Not registered at startup.
"""
import asyncio
import json
import time
from datetime import date,datetime,timezone
from contributions_policy import positive_int
from contributions_membership import MembershipSnapshot,MAX_AGE_SECONDS
from contributions_migration_executor import digest,REWARDS,POLICY_COMMIT,verified_only_launch
from contributions_migration_ledger_audit import inventory
from contributions_migration_authorization import _actor,_fresh_roles,_open,_seal,_now,EXECUTION_TTL
from contributions_review_ledger import ReviewLedger
from contributions_rank_migration import RANKS,RankMigration
from contributions_tenure_dates import calendar_months,local_date
from novus_roles import STAFF_IDS,COUNCIL_IDS

TIERS={"easy":1,"medium":2,"hard":3,"elite":4,"master":5,"grandmaster":6}
RAIDS={"cox_cm","tob_hm","toa_expert","tfa"}

def validate_policy(policy):
    t=policy.get("transition",{})
    if (policy.get("approved") is not True or policy.get("activation",{}).get("promote") is not True
            or policy.get("activation",{}).get("award") is not True
            or not isinstance(policy.get("version"),str)
            or policy["version"].startswith(("draft-","council-draft-"))
            or t.get("grandfather") is not False or t.get("preserve_tenure") is not True
            or t.get("require_cp_all_membership_ranks") is not True
            or set(t.get("retroactive_achievement_keys",[]))!=set(REWARDS)
            or any(policy.get("fixed_points",{}).get(k)!=v for k,v in REWARDS.items())):
        raise ValueError("Approved migration promotion policy required")
    gates=policy.get("rank_gates")
    if not isinstance(gates,list) or tuple(g.get("rank") for g in gates)!=RANKS:
        raise ValueError("All nine ordered rank gates required")
    last=(-1,-1)
    for i,g in enumerate(gates):
        months,cp=g.get("months"),g.get("points")
        if (type(months) is not int or type(cp) is not int or months<0 or cp<0
                or months<last[0] or cp<=last[1] or (i==0 and (months,cp)!=(0,0))
                or g.get("approval")!=("existing" if i==0 else "automatic" if i<6 else "staff")):
            raise ValueError("Invalid ordered tenure/CP requirements")
        if i>=6:
            raids=g.get("minimum_raid_kc")
            if (g.get("minimum_ca_tier") not in ("master","grandmaster") or not isinstance(raids,dict)
                    or set(raids)!=RAIDS or any(not positive_int(v) for v in raids.values())):
                raise ValueError("Explicit prestige requirements required")
        elif "minimum_ca_tier" in g or "minimum_raid_kc" in g or "achievement" in g:
            raise ValueError("Unsupported automatic rank gate")
        last=(months,cp)
    return gates

def evaluate(gates,row,wid,cp,now):
    effective=row.get("effective_tenure_date")
    months=row.get("completed_months")
    old=row.get("current_rank")
    if (type(effective) is not date or type(months) is not int or months<0 or old not in RANKS
            or calendar_months(effective,local_date(datetime.fromtimestamp(now,timezone.utc)))!=months):
        return None,"rank_or_tenure_unverified"
    candidate=RANKS[0]
    for g in gates[1:]:
        if months<g["months"] or cp<g["points"]:
            break
        if g["approval"]=="staff":
            tier=row.get("ca_tier")
            kc=row.get("raid_kc")
            if row.get("prestige_wom_id")!=wid or tier not in TIERS:
                return None,"prestige_evidence_unverified"
            if TIERS[tier]<TIERS[g["minimum_ca_tier"]]:
                break
            if not isinstance(kc,dict) or any(type(kc.get(k)) is not int or kc[k]<0 for k in RAIDS):
                return None,"prestige_evidence_unverified"
            if any(kc[k]<threshold for k,threshold in g["minimum_raid_kc"].items()):
                break
        candidate=g["rank"]
    return candidate,None

def build_plan(ledger,manifest,policy,snapshot,batch_id,*,now=None):
    now=_now(now)
    gates=validate_policy(policy)
    if type(ledger) is not ReviewLedger or not isinstance(snapshot,MembershipSnapshot) or not positive_int(now):
        raise ValueError("Trusted post-batch ledger and membership required")
    if not 0<=now-snapshot.generated_at<=MAX_AGE_SECONDS or snapshot.rank_evidence is None:
        raise ValueError("Fresh authoritative rank and tenure evidence required")
    sim=manifest.get("simulation",{})
    if (manifest.get("kind")!="council_migration_review" or manifest.get("approved") is not False
            or manifest.get("executable") is not False or sim.get("policy_commit")!=POLICY_COMMIT
            or sim.get("diagnostic_only") is not True or digest(sim)!=manifest.get("fingerprint")):
        raise ValueError("Exact previously reviewed migration manifest required")
    verified_only=verified_only_launch(sim,policy)
    members={r["discord_id"]:r for r in sim["members"]}
    if len(members)!=len(sim["members"]):
        raise ValueError("Duplicate reviewed member")
    linked={did:r["primary_wom_id"] for did,r in members.items() if r["primary_wom_id"] is not None}
    if set(linked)!=snapshot.active_members or any(snapshot.primary_wom_ids.get(did)!=wid for did,wid in linked.items()):
        raise ValueError("Current primary roster differs from the reviewed batch")
    recs=sim["receipt_plan"]["receipts"]
    expected={r["event_key"]:(r["discord_id"],r["points"]) for r in recs}
    if len(expected)!=len(recs) or not expected:
        raise ValueError("Invalid reviewed receipt scope")
    with ledger.transaction() as db:
        batch=db.execute("SELECT * FROM reviewed_migration_batches WHERE batch_id=?",(batch_id,)).fetchone()
        if not batch or batch["state"]!="applied":
            raise ValueError("Applied historical CP batch required")
        approval=json.loads(batch["approval_json"])
        if (digest(approval)!=batch_id or approval["fingerprint"]!=manifest["fingerprint"]
                or approval["policy_digest"]!=digest(policy)
                or set(approval["deferred_placement_ids"])!={did for did,r in members.items() if r["holds"]}):
            raise ValueError("Historical batch and exact approved policy mismatch")
        saved=db.execute("""SELECT r.event_key,r.discord_id,r.points,s.state,r.evidence_ref,
            r.reviewer,s.revision,p.allocation,p.policy_version,
            p.evidence_ref AS proposal_ref FROM reviewed_migration_receipts r
            JOIN reviewed_submissions s USING(event_key)
            JOIN reviewed_proposals p ON p.event_key=s.event_key AND p.revision=s.revision
            WHERE r.batch_id=?""",(batch_id,)).fetchall()
        if ({r["event_key"]:(r["discord_id"],r["points"]) for r in saved}!=expected
                or any(r["state"]!="approved" or r["revision"]!=1 or r["evidence_ref"]!=r["proposal_ref"]
                    or r["policy_version"]!=policy["version"]
                    or json.loads(r["allocation"])!=[[r["discord_id"],r["points"]]]
                    or approval["reviewers"].get(r["event_key"])!=r["reviewer"] for r in saved)):
            raise ValueError("Migration receipts changed")
        summary,holds=inventory(db,set(linked),REWARDS,policy["fixed_points"])
        if summary["integrity_issues"]:
            raise ValueError("Post-batch ledger integrity issue")
        totals={r["discord_id"]:r["cp"] for r in db.execute(
            "SELECT discord_id,SUM(direction*points) AS cp FROM reviewed_current_points GROUP BY discord_id")}
    rows=[]
    for did,reviewed in sorted(members.items()):
        wid=reviewed["primary_wom_id"]
        reasons=list(reviewed["holds"])
        if wid is None:
            rows.append({"discord_id":did,"holds":sorted(set(reasons+["unresolved_primary"]))})
            continue
        current=snapshot.rank_evidence[did]
        cp=totals.get(did,0)
        if type(cp) is not int or cp<0:
            reasons.append("invalid_lifetime_balance")
        if holds.get(did):
            reasons.append("receipt_reconciliation")
        candidate,reason=evaluate(gates,current,wid,cp,now) if not reasons else (None,None)
        if reason:reasons.append(reason)
        # A missing/incomplete RuneProfile inventory earns no unverified
        # historical CP under the explicitly signed verified-only launch rule.
        # This is not evidence of absent achievements; existing net ledger CP
        # and the independent lower-rank approval remain authoritative.
        source=reviewed.get("provider_status")
        eligible_source=(source=="diagnostic_candidate" or
                         (verified_only and source in ("profile_missing","incomplete_provider_evidence")))
        if candidate is not None and RANKS.index(candidate)<RANKS.index(current["current_rank"]) and not eligible_source:
            reasons.append("manual_only_lower_placement_review")
        row={"discord_id":did,"primary_wom_id":wid,"from_rank":current["current_rank"],
             "candidate":candidate,"lifetime_cp":cp,
             "effective_tenure_date":current["effective_tenure_date"].isoformat() if current.get("effective_tenure_date") else None,
             "completed_months":current["completed_months"],"holds":sorted(set(reasons)),
             "prestige_wom_id":current.get("prestige_wom_id"),"ca_tier":current.get("ca_tier"),"raid_kc":current.get("raid_kc")}
        rows.append(row)
    return {"batch_id":batch_id,"policy_digest":digest(policy),"manifest_fingerprint":manifest["fingerprint"],
            "rows":rows,"authorized_role_changes":0}

def proposal(plan,did):
    rows=[r for r in plan["rows"] if r["discord_id"]==did]
    if len(rows)!=1 or rows[0]["holds"]:
        raise ValueError("Member placement held or missing")
    row=rows[0]
    if row["candidate"] is None or row["candidate"]==row["from_rank"]:
        raise ValueError("No distinct eligible rank placement")
    return {"batch_id":plan["batch_id"],"policy_digest":plan["policy_digest"],
            "manifest_fingerprint":plan["manifest_fingerprint"],"row":row}

async def issue_placement(interaction,plan,did,*,key,allow_lower_rank,approve_prestige,now=None):
    now=_now(now)
    _,actor=await _actor(interaction,COUNCIL_IDS)
    p=proposal(plan,did);row=p["row"]
    if actor==did or type(allow_lower_rank) is not bool or type(approve_prestige) is not bool:
        raise PermissionError("Independent explicit Council decision required")
    if RANKS.index(row["candidate"])<RANKS.index(row["from_rank"]) and not allow_lower_rank:
        raise PermissionError("Explicit lower rank approval required")
    if row["candidate"] in RANKS[6:] and not approve_prestige:
        raise PermissionError("Explicit prestige approval required")
    body={"proposal":p,"council_actor":actor,"approval_ref":f"discord:{interaction.id}",
          "allow_lower_rank":allow_lower_rank,"approve_prestige":approve_prestige}
    return _seal("rank_placement",body,key,now)

async def apply_placement(journal,guild,policy,*,ticket,key,load_plan,now=None):
    # The loader must obtain the real post-batch ledger and fresh Sync evidence.
    # Caller-supplied role/CP dictionaries or a provisional export cannot apply.
    if type(journal) is not RankMigration or not callable(load_plan):
        raise ValueError("Private rank journal and fresh plan loader required")
    validate_policy(policy)
    ts=_now(now)
    body=_open(ticket,"rank_placement",key,ts,EXECUTION_TTL)
    p=body["proposal"];row=p["row"];actor=body["council_actor"]
    if p["policy_digest"]!=digest(policy) or actor==row["discord_id"]:
        raise PermissionError("Independent approved placement required")
    current=await load_plan(p["batch_id"])
    if proposal(current,row["discord_id"])!=p:
        raise ValueError("Placement evidence changed since Council signoff")
    roles=await _fresh_roles(guild,actor)
    if not roles&COUNCIL_IDS or not roles&STAFF_IDS:
        raise PermissionError("Current Council authorizer required")
    _open(ticket,"rank_placement",key,_now(now),EXECUTION_TTL)
    if row["candidate"] in RANKS[6:] and body["approve_prestige"] is not True:
        raise PermissionError("Explicit prestige approval required")
    placement={"discord_id":row["discord_id"],"primary_wom_id":row["primary_wom_id"],
               "from_rank":row["from_rank"],"to_rank":row["candidate"],"final":True,"holds":[]}
    approval={"placement_digest":digest(placement),"policy_digest":digest(policy),
              "council_actor":actor,"approval_ref":body["approval_ref"],
              "allow_lower_rank":body["allow_lower_rank"]}
    return await journal.apply(placement,approved_policy=policy,approval=approval,staff={actor},council={actor})

def configured_plan_loader(ledger,manifest,policy,load_membership):
    if not callable(load_membership):raise ValueError("Trusted membership source required")
    async def load(batch_id):
        snapshot=await load_membership()
        return await asyncio.to_thread(build_plan,ledger,manifest,policy,snapshot,batch_id)
    return load


# Bound each maintenance session so Discord interaction deadlines and the
# existing short-lived individual signatures still constrain execution.
MAX_PLACEMENT_BATCH=10

def selected_proposals(reviewed,current,member_ids):
    if (not isinstance(member_ids,list) or not 1<=len(member_ids)<=MAX_PLACEMENT_BATCH
            or any(not positive_int(did) for did in member_ids)
            or len(set(member_ids))!=len(member_ids)):
        raise ValueError("Select 1-10 distinct member IDs explicitly")
    out=[]
    for did in member_ids:
        p=proposal(current,did)
        if proposal(reviewed,did)!=p:
            raise ValueError("Reviewed placement changed; obtain a fresh preview")
        out.append(p)
    return out

async def issue_placement_batch(interaction,reviewed,current,member_ids,*,key,
                                allow_lower_rank,approve_prestige,now=None):
    now=_now(now)
    selected=selected_proposals(reviewed,current,member_ids)
    _,actor=await _actor(interaction,COUNCIL_IDS)
    if actor in member_ids:
        raise PermissionError("Independent Council decision required for every selected member")
    tickets=[]
    for p in selected:
        tickets.append(await issue_placement(interaction,current,p["row"]["discord_id"],key=key,
            allow_lower_rank=allow_lower_rank,approve_prestige=approve_prestige,now=now))
    return _seal("rank_placement_batch",{"council_actor":actor,"tickets":tickets},key,now)

def open_placement_batch(ticket,*,key,actor,now=None):
    ts=_now(now)
    body=_open(ticket,"rank_placement_batch",key,ts,EXECUTION_TTL)
    tickets=body["tickets"]
    if (body["council_actor"]!=actor or not isinstance(tickets,list)
            or not 1<=len(tickets)<=MAX_PLACEMENT_BATCH):
        raise PermissionError("Exact signed batch and current signatory required")
    proposals=[]
    for item in tickets:
        entry=_open(item,"rank_placement",key,ts,EXECUTION_TTL)
        p=entry["proposal"]
        if entry["council_actor"]!=actor or p["row"]["discord_id"]==actor:
            raise PermissionError("Independent Council decision required")
        proposals.append(p)
    ids=[p["row"]["discord_id"] for p in proposals]
    if len(ids)!=len(set(ids)) or len({(p["batch_id"],p["policy_digest"],p["manifest_fingerprint"])
                                      for p in proposals})!=1:
        raise ValueError("Duplicate or mixed placement scope")
    return tickets,proposals

async def apply_placement_batch(journal,guild,policy,*,ticket,key,actor,load_plan,before_each):
    tickets,proposals=open_placement_batch(ticket,key=key,actor=actor)
    # Reject a stale selection before ANY writes. Each individual apply then
    # independently fetches fresh evidence, roles and journal state again.
    current=await load_plan(proposals[0]["batch_id"])
    if any(proposal(current,p["row"]["discord_id"])!=p for p in proposals):
        raise ValueError("One or more signed placements changed; no batch writes")
    results=[]
    for index,(item,p) in enumerate(zip(tickets,proposals)):
        did=p["row"]["discord_id"]
        try:
            open_placement_batch(ticket,key=key,actor=actor)
            await before_each()
            result=await apply_placement(journal,guild,policy,ticket=item,key=key,load_plan=load_plan)
            results.append({"discord_id":did,**result})
        except Exception:
            # The interrupted member may have a pending durable role journal.
            # Never resume or skip automatically, and do not expose exceptions.
            results.append({"discord_id":did,"status":"interrupted_check_journal"})
            return {"status":"stopped","results":results,
                    "not_attempted":[q["row"]["discord_id"] for q in proposals[index+1:]]}
    return {"status":"complete","results":results,"not_attempted":[]}
