"""Opt-in, authenticated, read-only manual achievement status delivery."""
import asyncio
import hashlib
import hmac
import json
import re
import time
from pathlib import Path
import aiohttp
from contributions_manual_achievement import ACHIEVEMENTS, primary, read_manual_migration, event_key
from contributions_ranking_preview import load_draft
from contributions_membership import MAX_AGE_SECONDS

URL = "https://novus-council.up.railway.app/migration-manual-ingest"
MAX_BYTES = 128 * 1024
SIGN_DOMAIN = b"novus-manual-migration-v1\n"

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
    if any(cfg["fixed_points"].get(item) != points for item, (_, points, _) in ACHIEVEMENTS.items()):
        raise ValueError("Manual reward policy mismatch")
    rows = []
    with reports.ledger.transaction() as db:
        for did in sorted(snapshot.active_members):
            try:
                wid, _ = primary(snapshot, did, now)
            except ValueError:
                continue
            claims = states.get(did, {})
            status = {}
            for item,(_,amount,_) in ACHIEVEMENTS.items():
                key=event_key(did,item)
                record=db.execute("SELECT state,category FROM reviewed_submissions WHERE event_key=?",(key,)).fetchone()
                if record is None:
                    if item in claims:
                        status[item]=claims[item]
                    continue
                status[item]=claims.get(item) if claims.get(item) in ("pending","denied") else "held"
                if record[0]=="approved" and record[1] in ("progression","cosmetics"):
                    credits=db.execute("SELECT discord_id,category,SUM(direction*points) FROM reviewed_current_points WHERE event_key=? GROUP BY discord_id,category",(key,)).fetchall()
                    if len(credits)==1 and tuple(credits[0])==(did,record[1],amount):
                        status[item]="approved"
            rows.append({"discord_id":did, "wom_id":wid, "states":status})
    if len(rows) > 500:
        raise ValueError("Manual evidence cohort exceeds bound")
    return {"schema_version":1, "diagnostic_only":True, "generated_at":now,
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


async def run_isolated_feed(bot,config,reports,load):
    """Independent read-only feed; never starts the trial/award worker."""
    import logging
    log=logging.getLogger(__name__)
    await bot.wait_until_ready()
    last=None
    while not bot.is_closed():
        try:
            snapshot=await load()
            await publish(config,reports,snapshot)
            if last is not True:
                log.info("Council manual achievement status feed delivered successfully")
            last=True
        except Exception:
            if last is not False:
                log.warning("Council manual achievement status feed unavailable")
            last=False
        await asyncio.sleep(60)
