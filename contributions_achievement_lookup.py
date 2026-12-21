"""Read-only, identity-bound RuneProfile lookup for the private proof menu."""
import json
import re
import secrets
import aiohttp
from contributions_manual_achievement import ACHIEVEMENTS
from contributions_ranking_preview import load_draft

PATH="/contributions/member-achievements"
HOST="novus-sync-production.up.railway.app"

def validate_evidence(document,nonce,did,wid,rsn):
    if (not isinstance(document,dict) or set(document)!={"nonce","discord_id","wom_id","evidence"}
            or document["nonce"]!=nonce or type(document["discord_id"]) is not int
            or document["discord_id"]!=did or type(document["wom_id"]) is not int or document["wom_id"]!=wid):
        raise ValueError("Achievement identity mismatch")
    # Reuse the exact positive-evidence rules used by the rank projection.
    # This is solely a submission UI filter, never an award decision.
    from cp_vecs_profile_pilot import score_achievements
    policy=load_draft()
    result=score_achievements(document["evidence"],policy,expected_name=rsn)
    return frozenset(x["achievement"] for x in result["items"] if x["achievement"] in ACHIEVEMENTS)

def configured_automatic_lookup(env):
    host=env.get("CP_MANUAL_MEMBERSHIP_HOST","")
    url=env.get("CP_MANUAL_MEMBERSHIP_URL","")
    token=env.get("CP_MANUAL_MEMBERSHIP_TOKEN","")
    if (host!=HOST or url!="https://"+HOST+"/contributions/membership"
            or not re.fullmatch(r"[0-9a-f]{64}",token)
            or any(token==v for k,v in env.items() if k!="CP_MANUAL_MEMBERSHIP_TOKEN")):
        return None
    async def lookup(did,wid,rsn):
        nonce=secrets.token_hex(16)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=28),trust_env=False) as session:
            async with session.get("https://"+HOST+PATH,allow_redirects=False,headers={
                    "Authorization":"Bearer "+token,"X-Novus-Probe-Nonce":nonce,
                    "X-Novus-Member-User":str(did),"Accept":"application/json","Cache-Control":"no-store"}) as response:
                if (response.status!=200 or response.content_type!="application/json"
                        or "no-store" not in {v.strip().lower() for v in response.headers.get("Cache-Control","").split(",")}):
                    raise ValueError("Achievement lookup unavailable")
                raw=bytearray()
                async for chunk in response.content.iter_chunked(2048):
                    raw.extend(chunk)
                    if len(raw)>32768:
                        raise ValueError("Achievement response too large")
        from cp_cohort_pilot import unique
        return validate_evidence(json.loads(raw,object_pairs_hook=unique),nonce,did,wid,rsn)
    return lookup
