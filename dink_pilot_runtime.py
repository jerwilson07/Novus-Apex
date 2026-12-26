"""Isolated observation-only pilot receiver, deliberately not the bot entrypoint."""
import logging
import os
import re
import sys
from pathlib import Path
from aiohttp import web
from dink_membership_client import registry_loader
from dink_feed_tokens import AccountTokens
from dink_feed_ingress import make_app, ObservationQueue
from dink_enrollment_server import make_enrollment_app

def secret(env,name):
    value=env.get(name,"")
    if not re.fullmatch(r"[0-9a-fA-F]{64}",value):
        raise ValueError("Missing or invalid pilot secret: "+name)
    return bytes.fromhex(value)

def pilot_config(env):
    if env.get("DINK_PILOT_ENABLED")!="true":
        raise ValueError("Pilot explicitly disabled")
    actor=env.get("DINK_PILOT_USER_ID","")
    if not re.fullmatch(r"[0-9]{17,20}",actor):
        raise ValueError("Exactly one Discord pilot user required")
    root=Path(env.get("DINK_PILOT_DATA_DIR",""))
    if not root.is_absolute() or not root.is_dir() or root.resolve()==Path("/"):
        raise ValueError("Dedicated persistent pilot storage required")
    keys=[secret(env,n) for n in ("DINK_REGISTRY_KEY","DINK_ENROLLMENT_KEY","DINK_TOKEN_KEY","DINK_HASH_KEY")]
    if len(set(keys))!=len(keys):
        raise ValueError("Independent pilot keys required")
    port=int(env.get("PORT","8080"))
    if not 1<=port<=65535:
        raise ValueError("Invalid receiver port")
    return root,int(actor),keys,port

def build(env):
    if env.get("DINK_PILOT_ENABLED")!="true":
        app=web.Application()
        async def health(request):
            return web.Response(text="pilot disabled")
        app.router.add_get("/health",health)
        return app,int(env.get("PORT","8080"))
    root,actor,keys,port=pilot_config(env)
    registry_key,enrollment_key,token_key,hash_key=keys
    loader=registry_loader(env.get("DINK_SYNC_ORIGIN",""),registry_key)
    tokens=AccountTokens(root/"dink_feed_tokens.sqlite3",key=token_key)
    queue=ObservationQueue(root/"dink_feed_observations.sqlite3")
    # Mount exactly the two intended POST routes on the same app. Never start
    # the Discord bot, award points, or use its production databases.
    app=make_app(token_resolver=tokens.resolve,hash_key=hash_key,snapshot_loader=loader,queue=queue)
    enrollment=make_enrollment_app(key=enrollment_key,tokens=tokens,snapshot_loader=loader,
        receiver_origin=env.get("DINK_RECEIVER_ORIGIN",""),pilot_users={actor})
    from dink_enrollment_protocol import REDEEM_PATH
    route=next(r for r in enrollment.router.routes() if r.method=="POST")
    app.router.add_post(REDEEM_PATH,route.handler)
    # Disabled by default. A separate readback key and exact WOM account
    # are required; this never exports the token database or raw payload.
    if env.get("DINK_OBSERVATION_EXPORT_ENABLED")=="true":
        from dink_observation_export import attach_export
        export_key=secret(env,"DINK_OBSERVATION_EXPORT_KEY")
        scope=env.get("DINK_OBSERVATION_EXPORT_WOM_ID","")
        if export_key in keys or not re.fullmatch(r"[1-9][0-9]{0,18}",scope):
            raise ValueError("Independent observation export key and pilot WOM account required")
        attach_export(app,queue,key=export_key,scope_wom_id=int(scope))
    if env.get("DINK_RETAINED_EXPORT_ENABLED")=="true":
        from dink_retained_transport import temporary_config,attach_retained_export
        cfg=temporary_config(env,"DINK_RETAINED_EXPORT_ENABLED")
        if cfg is not None:
            scope,transfer_key,digest,expiry=cfg
            if transfer_key in keys:
                raise ValueError("Independent retained proof key required")
            attach_retained_export(app,root,loader,key=transfer_key,scope=scope,
                expected_digest=digest,expires_at=expiry)
    async def health(request):
        return web.Response(text="observation-only pilot")
    app.router.add_get("/health",health)
    # Private pilot snapshots stay on its dedicated volume; never access Apex data.
    async def backup_context(_app):
        import asyncio
        from novus_db_backup import run_backups
        task=asyncio.create_task(run_backups([root/"dink_feed_tokens.sqlite3",
            root/"dink_feed_observations.sqlite3"]),name="dink-db-backup")
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
    app.cleanup_ctx.append(backup_context)
    if env.get("DINK_PILOT_READBACK_ENABLED")=="true":
        async def readback_context(_app):
            import asyncio
            from dink_receipt_readback import run_readback
            task=asyncio.create_task(run_readback(root,loader),name="dink-vecs-readback")
            try:
                yield
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
        app.cleanup_ctx.append(readback_context)
    if env.get("DINK_PILOT_RECEIPT_HOLD_ENABLED")=="true":
        async def hold_context(_app):
            import asyncio
            from dink_receipt_hold import run_receipt_hold
            task=asyncio.create_task(run_receipt_hold(root,loader,env),name="dink-vecs-proof-hold")
            try:
                yield
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
        app.cleanup_ctx.append(hold_context)
    return app,port

if __name__=="__main__":
    # Emit only explicitly sanitized pilot outcome records; keep HTTP access logs off.
    logger = logging.getLogger("novus.dink.pilot")
    logger.setLevel(logging.INFO)
    logger.addHandler(logging.StreamHandler(sys.stdout))
    logger.propagate = False
    backup_logger = logging.getLogger("novus.backup")
    backup_logger.setLevel(logging.INFO)
    backup_logger.addHandler(logging.StreamHandler())
    backup_logger.propagate = False
    app,port=build(os.environ)
    logger.info("Dink pilot startup mode=%s", "observation-only" if os.environ.get("DINK_PILOT_ENABLED") == "true" else "disabled")
    # Query parameters contain credentials: application access logs must be disabled.
    # Railway/proxy access logging requires independent preflight verification.
    web.run_app(app,host="0.0.0.0",port=port,access_log=None,print=None)
