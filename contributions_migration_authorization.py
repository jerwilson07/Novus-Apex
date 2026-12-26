"""Private authenticated Discord-to-migration handoff (not registered).

Only a trusted slash-command adapter may invoke the issuing functions with
Discord interactions. They re-fetch the user and pinned server roles, then seal
the exact review fingerprint and approved policy. No credentials, routes, bot
startup or live award flags are configured here. The caller supplies the key.
"""
import asyncio
import hashlib
import hmac
import json
import time
from datetime import datetime,timezone
from contributions_policy import GUILD_ID,positive_int
from contributions_migration_executor import apply_batch,digest,_approval
from novus_roles import COUNCIL_IDS,STAFF_IDS
from contributions_volume_lease import finish_thread

REVIEW_TTL=24*60*60
EXECUTION_TTL=15*60
MAX_TICKET_BYTES=1_000_000

def _canonical(value):
    raw=json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    if len(raw)>MAX_TICKET_BYTES:
        raise ValueError("Migration ticket too large")
    return raw

def _key(key):
    if type(key) is not bytes or len(key)<32:
        raise ValueError("Independent migration signing key required")
    return key

def _seal(kind,body,key,now):
    payload={"schema":1,"guild_id":GUILD_ID,"kind":kind,"issued_at":now,"body":body}
    raw=_canonical(payload)
    return {"payload":json.loads(raw),"signature":hmac.new(_key(key),raw,hashlib.sha256).hexdigest()}

def _open(ticket,kind,key,now,ttl):
    if not isinstance(ticket,dict) or set(ticket)!={"payload","signature"}:
        raise ValueError("Invalid migration ticket")
    p=ticket["payload"]
    if (not isinstance(p,dict) or set(p)!={"schema","guild_id","kind","issued_at","body"}
            or type(p["schema"]) is not int or p["schema"]!=1 or p["guild_id"]!=GUILD_ID
            or p["kind"]!=kind or type(p["issued_at"]) is not int or not 0<=now-p["issued_at"]<=ttl):
        raise ValueError("Wrong or expired migration ticket")
    expected=hmac.new(_key(key),_canonical(p),hashlib.sha256).hexdigest()
    if not isinstance(ticket["signature"],str) or not hmac.compare_digest(ticket["signature"],expected):
        raise PermissionError("Migration signature invalid")
    return json.loads(_canonical(p))["body"]

def _now(now):
    now=int(time.time()) if now is None else now
    if type(now) is not int or now<=0:
        raise ValueError("Invalid authorization time")
    return now

async def _fresh_roles(guild,did):
    if getattr(guild,"id",None)!=GUILD_ID or not positive_int(did):
        raise PermissionError("Novus guild identity required")
    m=await asyncio.wait_for(guild.fetch_member(did),timeout=5)
    if getattr(m,"id",None)!=did or getattr(m,"bot",True):
        raise PermissionError("Current human member required")
    if getattr(getattr(m,"guild",None),"id",None)!=GUILD_ID:
        raise PermissionError("Wrong guild member")
    return {r.id for r in m.roles}

async def _actor(interaction,roles):
    guild=getattr(interaction,"guild",None)
    if (getattr(interaction,"guild_id",None)!=GUILD_ID or not positive_int(getattr(interaction,"id",None))
            or getattr(getattr(interaction,"user",None),"bot",True)):
        raise PermissionError("Authenticated Novus interaction required")
    did=interaction.user.id
    if not await _fresh_roles(guild,did)&roles:
        raise PermissionError("Current authorized role required")
    return guild,did

def _reviewed(manifest):
    sim=manifest.get("simulation") if isinstance(manifest,dict) else None
    if (not isinstance(sim,dict) or manifest.get("executable") is not False
            or manifest.get("approved") is not False
            or digest(sim)!=manifest.get("fingerprint")):
        raise ValueError("Exact diagnostic review required")
    recs=sim["receipt_plan"]["receipts"]
    owners={r["event_key"]:r["discord_id"] for r in recs}
    if len(owners)!=len(recs) or not 1<=len(owners)<=5000:
        raise ValueError("Invalid receipt scope")
    return owners

async def issue_staff_review(interaction,manifest,approved_policy,*,cutoff,receipt_keys,key,now=None):
    """Seal only the receipts this current staff member explicitly reviewed."""
    now=_now(now)
    _,actor=await _actor(interaction,STAFF_IDS)
    owners=_reviewed(manifest)
    if (not isinstance(receipt_keys,list) or not receipt_keys or len(receipt_keys)!=len(set(receipt_keys))
            or not set(receipt_keys)<=set(owners) or any(owners[k]==actor for k in receipt_keys)):
        raise PermissionError("Independent explicit receipt selection required")
    if (approved_policy.get("approved") is not True or approved_policy.get("activation",{}).get("award") is not True
            or str(approved_policy.get("version","")).startswith(("draft-","council-draft-"))):
        raise ValueError("Draft policy cannot be authorized")
    body={"reviewer":actor,"interaction_id":interaction.id,"fingerprint":manifest["fingerprint"],
          "policy_digest":digest(approved_policy),"cutoff":cutoff,"receipt_keys":sorted(receipt_keys)}
    return _seal("staff_review",body,key,now)

async def _roles_for(guild,ids):
    # Bound concurrency and request count; re-fetch every unique human reviewer.
    if not 1<=len(ids)<=100:
        raise ValueError("Invalid reviewer count")
    sem=asyncio.Semaphore(5)
    async def one(did):
        async with sem:
            return did,await _fresh_roles(guild,did)
    return dict(await asyncio.gather(*(one(did) for did in ids)))

async def review_coverage(guild,manifest,approved_policy,*,cutoff,staff_reviews,key,actor,now=None):
    """Validate exact signed staff scopes, even when coverage is incomplete."""
    checked_at=_now(now)
    owners=_reviewed(manifest)
    reviewers={}
    if not isinstance(staff_reviews,list) or not 1<=len(staff_reviews)<=5000:
        raise ValueError("Signed staff reviews required")
    for ticket in staff_reviews:
        b=_open(ticket,"staff_review",key,checked_at,REVIEW_TTL)
        if (b["fingerprint"]!=manifest["fingerprint"] or b["policy_digest"]!=digest(approved_policy)
                or b["cutoff"]!=cutoff):
            raise ValueError("Staff review refers to another migration")
        for k in b["receipt_keys"]:
            if k in reviewers or k not in owners or owners[k]==b["reviewer"]:
                raise PermissionError("Overlapping, unknown or self-reviewed receipt")
            reviewers[k]=b["reviewer"]
    roles=await _roles_for(guild,set(reviewers.values())|{actor})
    staff={did for did,r in roles.items() if r&STAFF_IDS}
    council={did for did,r in roles.items() if r&COUNCIL_IDS}
    if not set(reviewers.values())<=staff or actor not in council or actor not in staff:
        raise PermissionError("Current independent staff and Council roles required")
    # Recheck expiry after fetching live roles, including partial coverage.
    for ticket in staff_reviews:
        _open(ticket,"staff_review",key,_now(now),REVIEW_TTL)
    return reviewers,sorted(set(owners)-set(reviewers)),staff,council

async def issue_council_approval(interaction,manifest,approved_policy,*,cutoff,staff_reviews,
                                 deferred_placement_ids,key,now=None):
    """Requires actual signed staff receipt selections, not a caller-supplied
    reviewer map. No awards are made here."""
    guild,actor=await _actor(interaction,COUNCIL_IDS)
    reviewers,missing,staff,council=await review_coverage(guild,manifest,approved_policy,
        cutoff=cutoff,staff_reviews=staff_reviews,key=key,actor=actor,now=now)
    if missing:
        raise ValueError("Every reviewed receipt requires independent staff approval")
    approval={"fingerprint":manifest["fingerprint"],"policy_digest":digest(approved_policy),
              "policy_version":approved_policy["version"],"cutoff":cutoff,
              "approval_ref":f"discord:{interaction.id}:{digest(staff_reviews)}",
              "council_actor":actor,"reviewers":reviewers,
              "deferred_placement_ids":deferred_placement_ids}
    _approval(manifest,approval,approved_policy,staff,council)
    return _seal("council_approval",approval,key,_now(now))

async def apply_authorized(ledger,guild,manifest,approved_policy,*,ticket,key,load_fresh_evidence,now=None):
    """Future private release adapter; not invoked from any registered command.

    load_fresh_evidence must authenticate the latest Sync roster and retained
    primary-account proof for every receipt. No caller-supplied member/role list
    or proof data from a user request is accepted by this entrypoint.
    """
    issued_check=_now(now)
    approval=_open(ticket,"council_approval",key,issued_check,EXECUTION_TTL)
    snapshot,proofs=await load_fresh_evidence(manifest)
    roles=await _roles_for(guild,set(approval["reviewers"].values())|{approval["council_actor"]})
    staff={did for did,r in roles.items() if r&STAFF_IDS}
    council={did for did,r in roles.items() if r&COUNCIL_IDS}
    current=_now(now)
    _open(ticket,"council_approval",key,current,EXECUTION_TTL)
    return await finish_thread(apply_batch,ledger,manifest,approval=approval,approved_policy=approved_policy,
                  staff_ids=staff,council_ids=council,snapshot=snapshot,fresh_proofs=proofs,
                  now=datetime.fromtimestamp(current,timezone.utc))
