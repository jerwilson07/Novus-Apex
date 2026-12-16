"""One-shot Vecs-only render test. No Discord command registration or ledger mutation."""
import asyncio
import json
import logging
import os
import re
import secrets
from contextlib import contextmanager
from datetime import datetime,timezone,timedelta
from pathlib import Path
import sqlite3
import aiohttp
from contributions_membership import MembershipSnapshot
from contributions_review_ledger import ReviewLedger
from contributions_reports import ContributionReports
from contributions_report_commands import rank_embed
from cp_ledger_preflight import inspect_ledger
from cp_cohort_pilot import unique

log=logging.getLogger(__name__)
PATH="/contributions/vecs-profile-preview"

class PilotReadOnlyLedger(ReviewLedger):
    def __init__(self,root):
        root=Path(root)
        if inspect_ledger(root)["status"]!="readable_schema":
            raise ValueError("Existing persistent CP ledger required")
        self.path=str(root/"clan_points"/"review.sqlite3")

    @contextmanager
    def transaction(self):
        db=sqlite3.connect(Path(self.path).resolve().as_uri()+"?mode=ro",uri=True,timeout=2)
        db.row_factory=sqlite3.Row
        try:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            yield db
        finally:
            db.close()

class FixtureLedger(ReviewLedger):
    """Ephemeral in-memory test records; never connect to a production path."""
    def __init__(self):
        self.db=sqlite3.connect(":memory:")
        self.db.row_factory=sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        super().__init__(":memory:")

    @contextmanager
    def transaction(self):
        with self.db:
            yield self.db

    def close(self):
        self.db.close()

def validate_snapshot(document,nonce):
    if not isinstance(document,dict) or set(document)!={"nonce","snapshot"} or document["nonce"]!=nonce:
        raise ValueError("Invalid profile envelope")
    snapshot=MembershipSnapshot(document["snapshot"])
    if len(snapshot.active_members)!=1 or snapshot.active_trials or snapshot.ineligible or len(snapshot.identities)!=1:
        raise ValueError("Expected exactly one authorized profile")
    did=next(iter(snapshot.active_members))
    if snapshot.account_names[snapshot.primary_wom_ids[did]]!="vecs" or not snapshot.rank_evidence:
        raise ValueError("Vecs profile identity mismatch")
    return snapshot,did

async def fetch_profile(url,token):
    nonce=secrets.token_hex(16)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25),trust_env=False) as session:
        async with session.get(url,allow_redirects=False) as response:
            if response.status!=404:
                raise ValueError("Unauthenticated request not rejected")
        async with session.get(url,allow_redirects=False,headers={"Authorization":"Bearer "+token,
                "X-Novus-Probe-Nonce":nonce,"Accept":"application/json","Cache-Control":"no-store"}) as response:
            if response.status!=200 or response.content_type!="application/json":
                raise ValueError("Profile unavailable")
            if "no-store" not in {p.strip().lower() for p in response.headers.get("Cache-Control","").split(",")}:
                raise ValueError("Profile cache control unavailable")
            raw=bytearray()
            async for chunk in response.content.iter_chunked(1024):
                raw.extend(chunk)
                if len(raw)>16384:
                    raise ValueError("Profile too large")
            return validate_snapshot(json.loads(raw,object_pairs_hook=unique),nonce)

# Explicit aliases only; no fuzzy matching or inferred ownership from similar names.
COSMETIC_ALIASES={"cursed phalanx":"fang ornament kit","dizana's quiver (uncharged)":"dizana's quiver",
                  "ancient blood ornament kit":"blorva",
                  "twisted ancestral colour kit":"twisted ancestral kit"}
AWAKENED_TASKS=frozenset(("vardorvis sleeper","duke sucellus sleeper","leviathan sleeper","whispered"))
def score_achievements(evidence,policy,*,expected_name="Vecs"):
    if not isinstance(evidence,dict) or not isinstance(evidence.get("username"),str) or evidence["username"].casefold()!=expected_name.casefold():
        raise ValueError("Unexpected RuneProfile evidence identity")
    updated=datetime.fromisoformat(evidence["updated_at"])
    timestamp_kind=evidence.get("timestamp_kind","offset_verified")
    now=datetime.now(timezone.utc)
    if timestamp_kind=="timezone_unspecified":
        if (updated.tzinfo is not None or evidence.get("diagnostic_only") is not True
                or updated>now.replace(tzinfo=None)+timedelta(hours=14,minutes=2)):
            raise ValueError("Invalid RuneProfile update date")
    elif timestamp_kind!="offset_verified" or updated.tzinfo is None or updated>now+timedelta(minutes=2):
        raise ValueError("Invalid RuneProfile update date")
    if "observed_at" in evidence:
        observed=datetime.fromisoformat(evidence["observed_at"])
        if observed.tzinfo is None or not -2<= (now-observed).total_seconds()<=120:
            raise ValueError("Stale RuneProfile observation")
    if type(evidence.get("collection_obtained")) is not int or evidence["collection_obtained"]<=0:
        raise ValueError("Invalid collection coverage")
    fixed=policy["fixed_points"]
    retro=set(policy["transition"]["retroactive_achievement_keys"])
    matched={}
    partial=[]
    for row in evidence["items"]:
        if type(row["id"]) is not int or row["id"]<=0 or not isinstance(row["name"],str):
            raise ValueError("Invalid cosmetic evidence")
        name=row["name"].casefold().replace("’","\'")
        # The scoped provider returns an item ID/name, not the verified count
        # or full armour proof. A single log slot cannot establish five sigils.
        if name=="purifying sigil":
            partial.append("radiant oathplate")
            continue
        key=COSMETIC_ALIASES.get(name,name)
        if key in fixed:
            matched.setdefault(key,{"source":"collection_log","item_id":row["id"]})
    tasks=set(evidence["completed_tasks"])
    if AWAKENED_TASKS<=tasks:
        matched.setdefault("blorva",{"source":"completed_awakened_boss_tasks"})
    if "the vi jad challenge" in tasks:
        matched.setdefault("jalrek-jad",{"source":"completed_six_jad_task"})
    tier=evidence["ca_tier"]
    if tier not in (None,"Easy","Medium","Hard","Elite","Master","Grandmaster"):
        raise ValueError("Invalid CA tier")
    if tier in ("Master","Grandmaster"):
        matched["master ca"]={"source":"runeprofile_ca_tier"}
    if tier=="Grandmaster":
        matched["grandmaster ca"]={"source":"runeprofile_ca_tier"}
    items=[{"achievement":key,"cp":fixed[key],**matched[key]} for key in sorted(matched) if key in retro]
    excluded=[{"achievement":key,"cp":fixed[key],"reason":"historical_rng_excluded"} for key in sorted(matched) if key not in retro]
    return {"items":items,"cp":sum(row["cp"] for row in items),"historical_rng_excluded":excluded,
            "updated_at":evidence["updated_at"],"timestamp_kind":timestamp_kind,"diagnostic_only":True,"ca_tier":tier,"ca_points":evidence["ca_points"],
            "collection_obtained":evidence["collection_obtained"],"unverified_unlocks":sorted(retro-set(matched)),
            "partial_evidence":sorted(set(partial)-set(matched)),
            "policy_version":policy["version"]}

async def fetch_achievements(url,token,did):
    nonce=secrets.token_hex(16)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60),trust_env=False) as session:
        async with session.get(url,allow_redirects=False) as response:
            if response.status!=404:
                raise ValueError("Unauthenticated request not rejected")
        async with session.get(url,allow_redirects=False,headers={"Authorization":"Bearer "+token,
                "X-Novus-Probe-Nonce":nonce,"Accept":"application/json","Cache-Control":"no-store"}) as response:
            if response.status!=200 or response.content_type!="application/json":
                raise ValueError("RuneProfile evidence unavailable")
            if "no-store" not in {p.strip().lower() for p in response.headers.get("Cache-Control","").split(",")}:
                raise ValueError("Missing cache control")
            raw=bytearray()
            async for chunk in response.content.iter_chunked(1024):
                raw.extend(chunk)
                if len(raw)>16384:
                    raise ValueError("Evidence response too large")
    document=json.loads(raw,object_pairs_hook=unique)
    if set(document)!={"nonce","discord_id","evidence"} or document["nonce"]!=nonce or document["discord_id"]!=did:
        raise ValueError("Evidence identity mismatch")
    policy=json.loads(Path(__file__).with_name("contributions_ranking_draft.json").read_text())
    return score_achievements(document["evidence"],policy)

def simulate(snapshot,did,ledger,*,now=None,avatar_url=None):
    now=now or datetime.now(timezone.utc)
    real=ContributionReports(ledger).rank_profile(did,snapshot,now=now)
    actual=rank_embed(real,avatar_url=avatar_url)
    fixture=FixtureLedger()
    try:
        # Synthetic, separately labeled history exercising the actual reviewed
        # point query and pace calculation. No production write or approval.
        for n,amount in enumerate((250,400,500,500)):
            occurred=now-timedelta(days=21-5*n)
            key="fixture:"+str(n)
            fixture.submit(key,did,"events",occurred,{did:amount},"pilot-fixture","synthetic test only")
            actor=1 if did!=1 else 2
            fixture.decide(key,"fixture-action:"+str(n),actor,"approve",1,
                staff_ids={actor},active_recipient_ids={did},approved_policy_versions={"pilot-fixture"})
        sample=ContributionReports(fixture).rank_profile(did,snapshot,now=now)
        sample_card=rank_embed(sample,avatar_url=avatar_url)
        if sample["lifetime"]!=1650:
            raise ValueError("Fixture total mismatch")
    finally:
        fixture.close()
    def fields(embed):
        return {f.name:f.value for f in embed.fields}
    return {"username":"Vecs","actual_ledger":fields(actual),"simulation_only_1650_cp":fields(sample_card),
            "avatar_included":bool(actual.thumbnail.url),"live_rank_command_registered":False,
            "historical_cp_imported":False}

async def run_vecs(bot,environ=None,*,pb_preview=None):
    env=os.environ if environ is None else environ
    if env.get("CP_VECS_PROFILE_PILOT_ENABLED")!="true":
        return
    cohort_url=env.get("CP_COHORT_PILOT_URL","")
    token=env.get("CP_COHORT_PILOT_TOKEN","")
    if (not re.fullmatch(r"https://[a-z0-9-]+\.up\.railway\.app/contributions/cohort-preview",cohort_url)
            or not re.fullmatch(r"[0-9a-f]{64}",token)
            or token==env.get("CP_CONNECTIVITY_PILOT_TOKEN")):
        log.warning("Vecs rank pilot configuration withheld")
        return
    url=cohort_url.removesuffix("/contributions/cohort-preview")+PATH
    await bot.wait_until_ready()
    for attempt in range(4):
        try:
            snapshot,did=await fetch_profile(url,token)
            guild=bot.get_guild(snapshot_doc_guild())
            member=await guild.fetch_member(did) if guild else None
            if member is None or member.bot:
                raise ValueError("Live Discord avatar identity unavailable")
            avatar=str(member.display_avatar.url)
            result=await asyncio.to_thread(simulate,snapshot,did,PilotReadOnlyLedger(Path("/data")),avatar_url=avatar)
            log.info("Vecs rank pilot verified summary=%s",json.dumps(result,ensure_ascii=False))
            board=None
            if pb_preview is not None:
                try:
                    board=await pb_preview(snapshot_doc_guild(),did)
                    log.info("Vecs official PB board CP preview=%s",json.dumps(board,ensure_ascii=False))
                except Exception as exc:
                    log.warning("Vecs official PB board CP preview unavailable reason=%s",type(exc).__name__)
            try:
                achievement_url=url.removesuffix(PATH)+"/contributions/vecs-achievement-preview"
                achievements=await fetch_achievements(achievement_url,token,did)
                log.info("Vecs RuneProfile CP preview=%s",json.dumps(achievements,ensure_ascii=False))
                if board is not None and board["policy_version"]==achievements["policy_version"]:
                    log.info("Vecs combined CP dry run=%s",json.dumps({
                        "current_pb_board_cp":board["cp"],"retroactive_achievement_cp":achievements["cp"],
                        "diagnostic_total_cp":board["cp"]+achievements["cp"],
                        "historical_pb_award_eligible":board["historical_award_eligible"],
                        "live_awards":False},ensure_ascii=False))
            except Exception as exc:
                log.warning("Vecs RuneProfile CP preview unavailable reason=%s",type(exc).__name__)
            return
        except Exception as exc:
            log.warning("Vecs rank pilot withheld attempt=%d reason=%s",attempt+1,type(exc).__name__)
            if attempt<3:
                await asyncio.sleep(25)

def snapshot_doc_guild():
    from contributions_policy import GUILD_ID
    return GUILD_ID
