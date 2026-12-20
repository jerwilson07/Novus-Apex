"""Opt-in, authenticated, read-only manual achievement status delivery."""
import asyncio
import hashlib
import hmac
import json
import re
import time
from pathlib import Path
import aiohttp
from contributions_manual_achievement import ACHIEVEMENTS, primary, read_manual_migration
from contributions_ranking_preview import load_draft
from contributions_membership import MAX_AGE_SECONDS
from contributions_migration_ledger_audit import inventory

URL = "https://novus-council.up.railway.app/migration-manual-ingest"
MAX_BYTES = 256 * 1024
SIGN_DOMAIN = b"novus-manual-migration-v1\n"
# Pinned Council migration rewards (not the live or approved scoring policy).
MIGRATION_POLICY = "c966a04bc47856e9720dbc6da13c992d3cf087ba"
MIGRATION_REWARDS = {"infernal cape":100, "dizana's quiver":100, "fang ornament kit":100, "blorva":200, "radiant oathplate":200, "master ca":500, "grandmaster ca":1000, "masori crafting kit":50, "menaphite ornament kit":50, "ancient remnant":75, "remnant of akkha":75, "remnant of ba-ba":75, "remnant of kephri":75, "remnant of zebak":75, "jalrek-jad":50, "ancient fabric":50}

def permanent_key(did,item):
    return "achievement:"+item.replace("'","").replace(" ","_")+":"+str(did)

def configuration(env, directory):
    if env.get("CP_MANUAL_WEB_ENABLED") != "true":
        return None
    token = env.get("CP_MANUAL_WEB_TOKEN", "")
    if (not re.fullmatch(r"[0-9a-f]{64}", token)
            or any(token == value for name, value in env.items()
                   if name != "CP_MANUAL_WEB_TOKEN" and isinstance(value, str))
            or env.get("CP_MANUAL_ACHIEVEMENTS_ENABLED") != "true"
            or env.get("CP_MANUAL_WEB_URL") != URL):
        raise ValueError("Independent manual migration feed configuration required")
    directory = Path(directory)
    archive = directory / "manual_achievements.sqlite3"
    if directory.is_symlink() or archive.is_symlink():
        raise ValueError("Private achievement archive required")
    return archive, bytes.fromhex(token)

def build_packet(archive, reports, snapshot, *, now):
    states = read_manual_migration(archive, snapshot, now=now)
    cfg = load_draft()
    if set(cfg["transition"]["retroactive_achievement_keys"]) != set(MIGRATION_REWARDS):
        raise ValueError("Migration catalogue mismatch")
    for item,amount in MIGRATION_REWARDS.items():
        configured=cfg["fixed_points"].get(item)
        # Main retains the older 75 CP Menaphite draft. The Council migration
        # policy uses 50; a 75-point receipt remains held, never revalued.
        if configured!=amount and not (item=="menaphite ornament kit" and configured==75):
            raise ValueError("Migration reward policy mismatch")
    rows = []
    with reports.ledger.transaction() as db:
        ledger_audit,holds=inventory(db,snapshot.active_members,MIGRATION_REWARDS,cfg["fixed_points"])
        for did in sorted(snapshot.active_members):
            try:
                wid, _ = primary(snapshot, did, now)
            except ValueError:
                continue
            claims = states.get(did, {})
            status = {}
            for item,amount in MIGRATION_REWARDS.items():
                key=permanent_key(did,item)
                record=db.execute("SELECT state,category FROM reviewed_submissions WHERE event_key=?",(key,)).fetchone()
                if record is None:
                    if item in claims:
                        status[item]=claims[item]
                    continue
                status[item]=claims.get(item) if claims.get(item) in ("pending","denied") else "held"
                if (record[0]=="approved" and record[1] in ("progression","cosmetics")
                        and claims.get(item)!="held"):
                    credits=db.execute("SELECT discord_id,category,SUM(direction*points) FROM reviewed_points WHERE event_key=? GROUP BY discord_id,category",(key,)).fetchall()
                    if len(credits)==1 and tuple(credits[0])==(did,record[1],amount):
                        status[item]="approved"
            rows.append({"discord_id":did, "wom_id":wid, "states":status, "proof_states":dict(claims),"noncanonical_holds":holds.get(did,0)})
    if len(rows) > 500:
        raise ValueError("Manual evidence cohort exceeds bound")
    return {"schema_version":4,"ledger_audit":ledger_audit, "policy_commit":MIGRATION_POLICY, "diagnostic_only":True, "generated_at":now,
            "membership_generated_at":snapshot.generated_at, "rows":rows}

def signed_packet(packet, key):
    raw = json.dumps(packet, separators=(",", ":"), sort_keys=True).encode()
    if len(raw) > MAX_BYTES:
        raise ValueError("Manual evidence summary exceeds bound")
    return raw, hmac.new(key, SIGN_DOMAIN + raw, hashlib.sha256).hexdigest()

async def publish(config, reports, snapshot):
    archive, key = config
    now = int(time.time())
    packet = await asyncio.to_thread(build_packet, archive, reports, snapshot, now=now)
    if not 0 <= int(time.time()) - snapshot.generated_at <= MAX_AGE_SECONDS:
        raise ValueError("Manual evidence snapshot expired")
    raw, signature = signed_packet(packet, key)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5), trust_env=False) as session:
        async with session.post(URL, data=raw, allow_redirects=False,
                                headers={"Content-Type":"application/json",
                                         "X-Novus-Signature":signature}) as response:
            if response.status != 200:
                raise ValueError("Manual evidence delivery rejected")
    # Aggregate only; no member IDs, names, or proof data in logs.
    summary={"members":len(packet["rows"]),"approved":0,"approved_cp":0,"verified_unawarded":0,"held":0,"manual_pending":0,"manual_denied":0,"manual_verified":0}
    summary["ledger_audit"]=packet["ledger_audit"]
    for row in packet["rows"]:
        for state in row["proof_states"].values():
            if state in ("pending","denied","verified"):
                summary["manual_"+state]+=1
        for item,state in row["states"].items():
            if state=="approved":
                summary["approved"]+=1
                summary["approved_cp"]+=MIGRATION_REWARDS[item]
            elif state=="verified":
                summary["verified_unawarded"]+=1
            else:
                summary["held"]+=1
    return summary


async def run_isolated_feed(bot,config,reports,load):
    """Independent read-only feed; never starts the trial/award worker."""
    import logging
    log=logging.getLogger(__name__)
    await bot.wait_until_ready()
    last=None
    last_summary=None
    while not bot.is_closed():
        try:
            snapshot=await load()
            summary=await publish(config,reports,snapshot)
            if last is not True or summary!=last_summary:
                log.info("Council canonical achievement feed delivered summary=%s",summary)
            last=True
            last_summary=summary
        except Exception:
            if last is not False:
                log.warning("Council manual achievement status feed unavailable")
            last=False
        await asyncio.sleep(60)


