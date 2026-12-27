"""Dedicated, opt-in read-only CP projection for Sync. No awards or Discord writes."""
import asyncio
import hmac
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from aiohttp import web
from contributions_membership import fetch_apex_rank_https
from contributions_policy import positive_int
from contributions_reports import ContributionReports
from contributions_review_ledger import ReviewLedger, current_points_view_matches

PATH="/contributions/trial-projection"

def unique_fields(pairs):
    result={}
    for key,value in pairs:
        if key in result:
            raise ValueError("Duplicate request field")
        result[key]=value
    return result

class ReadOnlyLedger(ReviewLedger):
    def __init__(self,path):
        p=Path(path)
        if not p.is_file() or p.is_symlink():
            raise ValueError("Existing CP ledger required")
        self.path=str(p.resolve())
        with self.transaction() as db:
            if not current_points_view_matches(db):
                raise ValueError("Legacy current CP view requires migration reconciliation")

    @contextmanager
    def transaction(self):
        db=sqlite3.connect(Path(self.path).as_uri()+"?mode=ro",uri=True,timeout=1)
        db.row_factory=sqlite3.Row
        try:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            yield db
        finally:
            db.close()

class TrialProjection:
    def __init__(self,bot,reports,loader,token,port,manual_web=None):
        if not re.fullmatch(r"[0-9a-f]{64}",token):
            raise ValueError("Separate projection credential required")
        self.bot,self.reports,self.loader,self.token,self.port=bot,reports,loader,token,port
        self.snapshot=None
        self.manual_web=manual_web
        self.manual_task=None
        self.runner=None
        self.task=None
        self.read_lock=asyncio.Lock()

    async def refresh(self):
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            try:
                self.snapshot=await asyncio.to_thread(self.loader)
            except Exception:
                self.snapshot=None
            await asyncio.sleep(30)

    async def refresh_manual_web(self):
        # Independent task: a slow proof archive or Council outage must never
        # block the trial projection refresh or alter any balances.
        from contributions_manual_web import publish
        while not self.bot.is_closed():
            if self.snapshot is not None:
                try:
                    await publish(self.manual_web,self.reports,self.snapshot)
                except Exception:
                    pass  # The portal expires old evidence; no sensitive logs.
            await asyncio.sleep(60)

    async def handle(self,request):
        supplied=request.headers.get("Authorization","")
        if not hmac.compare_digest(supplied.encode(),("Bearer "+self.token).encode()):
            raise web.HTTPNotFound()
        if request.query or request.content_type!="application/json":
            raise web.HTTPBadRequest()
        try:
            body=await asyncio.wait_for(request.json(loads=lambda raw:json.loads(raw,object_pairs_hook=unique_fields)),timeout=1.5)
            if not isinstance(body,dict) or set(body) not in ({"discord_id","episode_id"},{"discord_id","episode_id","review_deadline"}) or not all(positive_int(v) for v in body.values()):
                raise ValueError("Invalid projection request")
        except (ValueError,TypeError,TimeoutError):
            raise web.HTTPBadRequest() from None
        # Never call back into Sync on an incoming request. The independent
        # refresh loop provides a bounded, validated, fresh membership snapshot.
        if self.snapshot is None or self.read_lock.locked():
            raise web.HTTPServiceUnavailable()
        async with self.read_lock:
            try:
                options={"episode_id":body["episode_id"]}
                if "review_deadline" in body:
                    options["review_deadline"]=body["review_deadline"]
                result=await asyncio.to_thread(self.reports.trial_notice_snapshot,
                    body["discord_id"],self.snapshot,**options)
            except (ValueError,PermissionError,sqlite3.Error):
                raise web.HTTPServiceUnavailable() from None
        return web.json_response(result,headers={"Cache-Control":"no-store"})

    def application(self):
        app=web.Application(client_max_size=512)
        app.router.add_post(PATH,self.handle)
        return app

    async def start(self):
        self.runner=web.AppRunner(self.application(),access_log=None)
        await self.runner.setup()
        try:
            await web.TCPSite(self.runner,"0.0.0.0",self.port).start()
        except BaseException:
            await self.runner.cleanup()
            self.runner=None
            raise
        self.task=asyncio.create_task(self.refresh(),name="cp-trial-projection-read")
        if self.manual_web is not None:
            self.manual_task=asyncio.create_task(self.refresh_manual_web(),name="cp-manual-council-read")

    async def close(self):
        if self.manual_task:
            self.manual_task.cancel()
            await asyncio.gather(self.manual_task,return_exceptions=True)
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task,return_exceptions=True)
        self.snapshot=None
        if self.runner:
            await self.runner.cleanup()

def configured_projection(bot,environ=None):
    env=os.environ if environ is None else environ
    if env.get("CP_TRIAL_PROJECTION_ENABLED")!="true":
        return None
    token=env.get("CP_TRIAL_PROJECTION_TOKEN","")
    host=env.get("CP_APEX_EVIDENCE_HTTPS_HOST","")
    url=env.get("CP_APEX_RANK_HTTPS_URL","")
    source_token=env.get("CP_APEX_EVIDENCE_HTTPS_TOKEN","")
    if (not re.fullmatch(r"[0-9a-f]{64}",token) or not re.fullmatch(r"[0-9a-f]{64}",source_token)
            or token==source_token or token in (env.get("RANKING_REGISTRY_TOKEN"),env.get("CP_MEMBERSHIP_HTTPS_TOKEN"))
            or not host or url!="https://"+host+"/contributions/rank-evidence"):
        raise ValueError("Separate complete projection and rank-evidence credentials required")
    port=int(env.get("CP_TRIAL_PROJECTION_PORT","8096"))
    if not 1024<=port<=65535 or port in (8080,8091,8093,8094,8095):
        raise ValueError("Dedicated projection port required")
    root=Path("/data")
    if not os.path.ismount(root) or (root/"clan_points").is_symlink():
        raise ValueError("Existing persistent CP volume required")
    ledger=ReadOnlyLedger(root/"clan_points"/"review.sqlite3")
    from contributions_manual_web import configuration
    manual_web=configuration(env,root/"clan_points")
    return TrialProjection(bot,ContributionReports(ledger),
        lambda:fetch_apex_rank_https(url,source_token,expected_host=host),token,port,manual_web)


