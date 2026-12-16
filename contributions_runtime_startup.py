"""Explicit draft CP pilot startup. No approved policy or live awards.

Configuration is validated before storage initialization, command registration,
or creating a task. Existing Apex startup remains unchanged by default.
"""
import asyncio
from datetime import datetime
import logging
import os
from pathlib import Path
import re
import aiohttp
import discord
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID,utc,positive_int
from contributions_membership import fetch_membership_https
from contributions_ranking_preview import load_draft
from cp_ledger_preflight import inspect_ledger

log=logging.getLogger(__name__)
FLAG="CP_REVIEW_RUNTIME_ENABLED"

class RuntimeLease:
    """Single draft worker per persistent ledger, including deploy overlap."""
    def __init__(self,path):
        import fcntl
        self.fd=None
        fd=os.open(path,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BaseException:
            os.close(fd)
            raise
        self.fd=fd

    def close(self):
        if self.fd is not None:
            fd,self.fd=self.fd,None
            os.close(fd)

def config(env,*,root=Path("/data"),require_mount=True):
    if env.get(FLAG)!="true":
        return None
    load_draft()
    if any(env.get(k)=="true" for k in (
        "CP_LEDGER_INITIALIZE_ENABLED","CP_TRIAL_PROJECTION_ENABLED",
        "CP_WEEKLY_OBSERVATION_ENABLED","CP_CA_OBSERVATION_ENABLED",
        "CP_PB_OBSERVATION_ENABLED","CP_EVENT_NOTIFICATION_RECOVERY_ENABLED")):
        raise ValueError("Incompatible contribution runtime flags")
    root=Path(root)
    if (not root.is_absolute() or root.is_symlink() or not root.is_dir()
            or require_mount and not os.path.ismount(root)):
        raise ValueError("Verified persistent volume required")
    if inspect_ledger(root,require_mount=require_mount)["status"]!="readable_schema":
        raise ValueError("Existing verified CP ledger required")
    directory=root/"clan_points"
    if any((directory/name).is_symlink() for name in ("review.sqlite3","manual_intake.sqlite3","dink_feed_observations.sqlite3")):
        raise ValueError("Unsafe CP database path")
    host=env.get("CP_MEMBERSHIP_HOST","")
    token=env.get("CP_MEMBERSHIP_TOKEN","")
    if not re.fullmatch(r"[a-z0-9-]+\.up\.railway\.app",host) or not re.fullmatch(r"[0-9a-f]{64}",token):
        raise ValueError("Dedicated membership transport required")
    start=utc(datetime.fromisoformat(env.get("CP_PROGRAM_STARTED_AT","").replace("Z","+00:00")))
    agent=env.get("CP_WIKI_USER_AGENT","").strip()
    if not agent or len(agent)>250:
        raise ValueError("Descriptive Wiki user agent required")
    archive=env.get("CP_PROOF_ARCHIVE_THREAD_ID","")
    if not re.fullmatch(r"[0-9]{17,20}",archive) or not positive_int(int(archive)):
        raise ValueError("Private proof archive thread required")
    pin=env.get("CP_DROP_RULES_MESSAGE_ID","")
    if pin and (not re.fullmatch(r"[0-9]{17,20}",pin) or not positive_int(int(pin))):
        raise ValueError("Invalid rules message reference")
    exchange=None
    if env.get("CP_DINK_IMPORT_ENABLED")=="true":
        origin=env.get("CP_DINK_RECEIVER_ORIGIN","")
        key=env.get("DINK_OBSERVATION_EXCHANGE_KEY","")
        if not re.fullmatch(r"https://[a-z0-9-]+\.up\.railway\.app",origin) or not re.fullmatch(r"[0-9a-f]{64}",key) or key==token:
            raise ValueError("Independent observation exchange configuration required")
        exchange=(origin,bytes.fromhex(key))
    return dict(root=directory,host=host,token=token,start=start,agent=agent,
                archive=int(archive),pin=int(pin) if pin else None,exchange=exchange)

async def run_worker(bot,runtime,*,interval=30):
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            from contributions_drop_publisher import check_channel
            from contributions_thread_archive import check_thread
            channel=await bot.fetch_channel(DROPS_CHANNEL_ID)
            check_channel(channel)
            thread=await bot.fetch_channel(runtime.proof_archive_thread_id)
            check_thread(thread,runtime.proof_archive_thread_id)
            if thread.locked:
                raise ValueError("Proof archive locked")
            result=await runtime.tick(channel)
            log.info("CP draft review cycle: valuation_ready=%s manual=%d dink=%d",
                     result["valuation_ready"],len(result["manual"]),len(result["dink"]))
        except Exception as exc:
            log.warning("CP draft review cycle withheld: %s",type(exc).__name__)
        await asyncio.sleep(interval)

async def install(bot,environ=None,*,root=Path("/data"),require_mount=True):
    settings=config(os.environ if environ is None else environ,root=root,require_mount=require_mount)
    if settings is None:
        return None
    from contributions_runtime import ContributionRuntime
    guild=discord.Object(id=GUILD_ID)
    names=["drop"]+(["drop-review"] if settings["exchange"] is not None else [])
    if any(bot.tree.get_command(name,guild=guild) or bot.tree.get_command(name) for name in names):
        raise ValueError("Existing command conflict")
    # Acquire before initializing runtime storage or registering commands.
    lease=RuntimeLease(settings["root"]/"review-runtime.lock")
    session=None
    added=[]
    try:
        session=aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=45),trust_env=False)
        async def snapshot():
            host=settings["host"]
            return await asyncio.to_thread(fetch_membership_https,"https://"+host+"/contributions/membership",
                                           settings["token"],expected_host=host)
        runtime=ContributionRuntime(bot,settings["root"],session,snapshot_provider=snapshot,
            user_agent=settings["agent"],pinned_message_id=settings["pin"],program_started_at=settings["start"],
            dink_exchange=settings["exchange"],proof_archive_thread_id=settings["archive"])
        commands=[runtime.command()]+([runtime.held_command()] if settings["exchange"] is not None else [])
        for command in commands:
            bot.tree.add_command(command,guild=guild)
            added.append(command.name)
        task=asyncio.create_task(run_worker(bot,runtime),name="cp-draft-review")
        return session,task,lease
    except BaseException:
        try:
            for name in added:
                bot.tree.remove_command(name,guild=guild)
        finally:
            try:
                if session is not None:
                    await session.close()
            finally:
                lease.close()
        raise

async def close(handle):
    if handle is None:
        return
    session,task,lease=handle
    task.cancel()
    try:
        await asyncio.gather(task,return_exceptions=True)
    finally:
        try:
            await session.close()
        finally:
            lease.close()
