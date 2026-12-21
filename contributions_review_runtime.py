"""Opt-in CP review lifecycle. Off by default; no ingestion or new scoring policy."""
import asyncio
import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path
from contributions_review_ledger import ReviewLedger
from contributions_evidence_archive import EvidenceArchive
from contributions_review_discord import DiscordReviewAdapter
from contributions_review_delivery import ReviewDeliveryWorker
from contributions_review_controller import ReviewController
from contributions_event_notifications import EventNotificationWorker
from contributions_ca_observation import observe_ca
from contributions_pb_observation import read_pb_rows,observe_pb
from contributions_published_competitions import observe_published_results,fetch_published_competitions_https
from contributions_membership import fetch_membership, fetch_membership_https, fetch_apex_rank_https

logger = logging.getLogger(__name__)

class VolumeLease:
    """Prevent overlapping recovery workers using the same persistent volume."""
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

class ReviewRuntime:
    def __init__(self, bot, ledger, archive, *, load_membership, approved_policy_versions=(), interval=60, event_notifications=False, weekly_observation=None, ca_observation=None, pb_observation=None, dink_observation=None, rejoin_observation=None):
        if type(interval) is not int or not 15 <= interval <= 3600:
            raise ValueError("Invalid review recovery interval")
        adapter = DiscordReviewAdapter(bot)
        worker = ReviewDeliveryWorker(ledger, archive=archive, approve_card=adapter.approve_card,
                                      deny_dm=adapter.deny_dm, remove_denied_card=adapter.remove_denied_card)
        self.bot = bot
        self.controller = ReviewController(bot, ledger, worker, load_membership=load_membership,
                                           approved_policy_versions=approved_policy_versions)
        self.worker = worker
        self.event_notifications = EventNotificationWorker(bot,ledger) if event_notifications is True else None
        self.notification_after = ""
        self.weekly_observation=weekly_observation
        self.weekly_next=0
        self.ca_observation=ca_observation
        self.ca_next=0
        self.pb_observation=pb_observation
        self.pb_next=0
        self.rejoin_observation=rejoin_observation
        self.rejoin_next=0
        self.dink_observation=dink_observation
        self.dink_next=0
        self.dink_last_block=None
        self.interval = interval
        self.task = None
        self.lease = None
        self.drop_pilot = None
        self.dink_importer = None
        self.register_after = 0
        self.delivery_after = None

    async def tick(self):
        if not self.bot.is_ready():
            return
        rejoin=getattr(self,"rejoin_observation",None)
        if rejoin is not None and time.monotonic()>=self.rejoin_next:
            self.rejoin_next=time.monotonic()+60
            try:
                summary=await rejoin()
                if any(summary[k] for k in ("source_holds","identity_holds","conflicts","grace","reset")):
                    logger.info("CP rejoin evidence grace=%d reset=%d source_holds=%d identity_holds=%d conflicts=%d",
                        summary["grace"],summary["reset"],summary["source_holds"],summary["identity_holds"],summary["conflicts"])
            except Exception:
                logger.warning("CP verified rejoin import withheld; retrying")
        self.register_after = await self.controller.register_page(after=self.register_after,limit=100) or 0
        page = await self.worker.recover_page(after=self.delivery_after,limit=100)
        self.delivery_after = page["next_after"]
        # Aggregate only, no member identifiers, proof URLs or private denial reasons.
        holds = sum(status != "done" for _,status in page["results"])
        if holds:
            logger.info("CP review recovery: %d jobs require reconciliation or retry", holds)
        notifications=getattr(self,"event_notifications",None)
        if notifications is not None:
            page=await notifications.recover_page(after=self.notification_after,limit=25)
            self.notification_after=page["next_after"]
            holds=sum(status!="sent" for _,status in page["results"])
            if holds:
                logger.info("CP event notifications: %d require reconciliation or retry",holds)

        weekly=getattr(self,"weekly_observation",None)
        if weekly is not None and time.monotonic()>=self.weekly_next:
            self.weekly_next=time.monotonic()+900
            try:
                summary=await weekly()
                if summary["observed"] or summary["conflicts"]:
                    logger.info("CP weekly standings: %d new observations, %d conflicts",summary["observed"],summary["conflicts"])
            except Exception:
                logger.warning("CP weekly standings unavailable; no points awarded")

        ca=getattr(self,"ca_observation",None)
        if ca is not None and time.monotonic()>=self.ca_next:
            self.ca_next=time.monotonic()+900
            try:
                summary=await ca()
                if summary["queued"] or summary["held"]:
                    logger.info("CP CA evidence: %d draft proposals, %d held",summary["queued"],summary["held"])
            except Exception:
                logger.warning("CP CA evidence unavailable; no points awarded")

        pb=getattr(self,"pb_observation",None)
        if pb is not None and time.monotonic()>=self.pb_next:
            self.pb_next=time.monotonic()+900
            try:
                summary=await pb()
                if summary["observed"] or summary["conflicts"] or summary["held"]:
                    logger.info("CP PB evidence: %d observations, %d conflicts, %d held",summary["observed"],summary["conflicts"],summary["held"])
            except Exception:
                logger.warning("CP PB evidence unavailable; no points awarded")

        dink=getattr(self,"dink_observation",None)
        if dink is not None and time.monotonic()>=self.dink_next:
            self.dink_next=time.monotonic()+60
            try:
                result=await dink()
                if result["status"]=="retained":
                    logger.info("Dink private observation retained; independent review required")
                elif result["status"]=="blocked" and result.get("reason")!=self.dink_last_block:
                    self.dink_last_block=result.get("reason")
                    logger.warning("Dink observation import blocked; staff reconciliation required")
            except Exception:
                logger.warning("Dink private observation readback unavailable; no points awarded")

    async def run(self):
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            try:
                await self.tick()
            except Exception:
                logger.warning("CP review recovery unavailable; retrying later")
            await asyncio.sleep(self.interval)

    def start(self):
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.run(),name="cp-review-recovery")

    async def install_drop_pilot(self,tree,environ=None):
        from contributions_drop_pilot import install_configured_drop_pilot
        if self.drop_pilot is not None:
            return self.drop_pilot
        self.drop_pilot=await install_configured_drop_pilot(self,tree,environ)
        return self.drop_pilot

    async def close(self):
        pilot=getattr(self,"drop_pilot",None)
        if pilot is not None:
            await pilot.close()
            self.drop_pilot=None
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task,return_exceptions=True)
            self.task = None
        for view in self.controller.views.values():
            view.stop()
        self.controller.views.clear()
        lease=getattr(self,"lease",None)
        if lease is not None:
            async with self.worker.lock:
                self.worker.stopped=True
                lease.close()
                self.lease=None

def configured_dink_loader(env):
    """Explicit separate import credentials; construction performs no network I/O."""
    if env.get("CP_DINK_OBSERVATION_IMPORT_ENABLED")!="true":
        return None
    from dink_observation_client import observation_loader
    from dink_observation_protocol import integer
    raw=env.get("DINK_OBSERVATION_EXPORT_KEY","")
    scope=env.get("CP_DINK_OBSERVATION_WOM_ID","")
    initial=env.get("CP_DINK_OBSERVATION_INITIAL_CURSOR","0")
    if (not re.fullmatch(r"[a-fA-F0-9]{64}",raw) or not re.fullmatch(r"[1-9][0-9]{0,18}",scope)
            or not re.fullmatch(r"0|[1-9][0-9]{0,18}",initial) or not integer(int(scope))
            or not integer(int(initial),zero=True)):
        raise ValueError("Explicit account, independent observation key and bounded cursor required")
    if any(raw.casefold()==str(env.get(name,"")).casefold() for name in (
        "DINK_REGISTRY_KEY","DINK_ENROLLMENT_KEY","DINK_TOKEN_KEY","DINK_HASH_KEY",
        "CP_APEX_EVIDENCE_HTTPS_TOKEN","RANKING_REGISTRY_TOKEN","CP_MEMBERSHIP_HTTPS_TOKEN",
        "CP_CONNECTIVITY_PILOT_TOKEN","CP_COHORT_PILOT_TOKEN")):
        raise ValueError("Independent Dink observation credential required")
    loader=observation_loader(env.get("CP_DINK_OBSERVATION_HTTPS_ORIGIN",""),bytes.fromhex(raw),
        expected_host=env.get("CP_DINK_OBSERVATION_HTTPS_HOST",""),scope_wom_id=int(scope))
    return loader,int(scope),int(initial)


def configured_runtime(bot, environ=None, *, pb_db_path=None, pb_validate=None):
    """Explicit isolated-volume recovery mode. No approved scoring policies."""
    env = os.environ if environ is None else environ
    if env.get("CP_REVIEW_RUNTIME_ENABLED") != "true":
        return None
    if env.get("CP_REVIEW_RUNTIME_MODE") != "recovery_only":
        raise ValueError("Only staged recovery-only mode is supported")
    # The volume must be present; never silently write to ephemeral storage.
    root = Path("/data").resolve()
    if not os.path.ismount(root):
        raise ValueError("Persistent CP review volume required")
    directory = root / "clan_points"
    if directory.is_symlink():
        raise ValueError("Dedicated CP review directory required")
    directory.mkdir(mode=0o700,exist_ok=True)
    for name in ("review.sqlite3","proof.sqlite3"):
        if (directory/name).is_symlink():
            raise ValueError("Unexpected CP database symlink")
    url = env.get("CP_MEMBERSHIP_URL","")
    https_host = env.get("CP_MEMBERSHIP_HTTPS_HOST","")
    token = env.get("CP_MEMBERSHIP_HTTPS_TOKEN","") if https_host else env.get("RANKING_REGISTRY_TOKEN","")
    apex_host=env.get("CP_APEX_EVIDENCE_HTTPS_HOST","")
    apex_url=env.get("CP_APEX_RANK_HTTPS_URL","")
    apex_token=env.get("CP_APEX_EVIDENCE_HTTPS_TOKEN","")
    if any((apex_host,apex_url,apex_token)) and (not all((apex_host,apex_url,apex_token))
            or apex_token in (token,env.get("RANKING_REGISTRY_TOKEN",""),env.get("CP_MEMBERSHIP_HTTPS_TOKEN",""))):
        raise ValueError("Separate complete Apex evidence transport required")
    async def load():
        if apex_host:
            return await asyncio.to_thread(fetch_apex_rank_https,apex_url,apex_token,expected_host=apex_host)
        if https_host:
            return await asyncio.to_thread(fetch_membership_https,url,token,expected_host=https_host)
        return await asyncio.to_thread(fetch_membership,url,token)
    weekly_enabled=env.get("CP_WEEKLY_OBSERVATION_ENABLED")=="true"
    ca_enabled=env.get("CP_CA_OBSERVATION_ENABLED")=="true"
    pb_enabled=env.get("CP_PB_OBSERVATION_ENABLED")=="true"
    if pb_enabled and (not apex_host or not callable(pb_validate) or pb_db_path is None
            or not Path(pb_db_path).is_absolute() or not Path(pb_db_path).resolve().is_relative_to(root)):
        raise ValueError("Trusted persistent PB source and membership transport required")
    if weekly_enabled or ca_enabled or pb_enabled:
        from contributions_policy import utc
        launch_at=utc(datetime.fromisoformat(env["CP_LAUNCH_AT"]))
    if ca_enabled and not apex_host:
        raise ValueError("Dedicated Apex rank evidence transport required for CA capture")
    if weekly_enabled:
        if not apex_host:
            raise ValueError("Dedicated Apex evidence transport required for weekly capture")
        weekly_url=env.get("CP_APEX_COMPETITIONS_HTTPS_URL","")
        if weekly_url!="https://"+apex_host+"/contributions/competitions":
            raise ValueError("Exact weekly evidence URL required")
    dink_config=configured_dink_loader(env)
    from contributions_rejoin_import import settings as rejoin_settings
    rejoin_config=rejoin_settings(env)
    # Recovery-only permits processing previously committed decisions. It
    # cannot approve new awards because the allowlist is intentionally empty.
    lease=VolumeLease(directory/"review-runtime.lock")
    try:
        ledger=ReviewLedger(directory/"review.sqlite3")
        archive=EvidenceArchive(directory/"proof.sqlite3")
        dink_importer=None
        if dink_config is not None:
            from contributions_dink_archive import DinkImportArchive
            loader,scope,initial=dink_config
            dink_importer=DinkImportArchive(archive,scope_wom_id=scope,initial_cursor=initial)
        async def observe_dink():
            # Finish an in-flight bounded SQLite transaction before cancellation
            # can let another runtime take the same volume lease.
            pending=asyncio.create_task(asyncio.to_thread(dink_importer.poll_once,loader))
            try:
                return await asyncio.shield(pending)
            except asyncio.CancelledError:
                await asyncio.gather(pending,return_exceptions=True)
                raise
        async def observe_rejoins():
            from contributions_rejoin_import import fetch_document_details,ingest_v3
            histories,document=await asyncio.to_thread(fetch_document_details,*rejoin_config,version=3)
            snapshot=await load()
            from datetime import timezone
            # Complete the bounded transaction before releasing the runtime lease.
            pending=asyncio.create_task(asyncio.to_thread(ingest_v3,ledger,histories,document,snapshot,
                now=datetime.now(timezone.utc)))
            try:
                return await asyncio.shield(pending)
            except asyncio.CancelledError:
                await asyncio.gather(pending,return_exceptions=True)
                raise
        async def observe_weekly():
            document=await asyncio.to_thread(fetch_published_competitions_https,weekly_url,apex_token,expected_host=apex_host)
            return await asyncio.to_thread(observe_published_results,ledger,document,now=int(time.time()),launch_at=launch_at)
        async def observe_achievements():
            snapshot=await load()
            return await asyncio.to_thread(observe_ca,ledger,snapshot,now=int(time.time()),launch_at=launch_at)
        async def observe_personal_bests():
            snapshot=await load()
            rows=await asyncio.to_thread(read_pb_rows,pb_db_path,launch_at=launch_at)
            return await asyncio.to_thread(observe_pb,ledger,rows,snapshot,now=int(time.time()),
                launch_at=launch_at,validate_record=pb_validate)
        runtime=ReviewRuntime(bot,ledger,archive,
                             load_membership=load,approved_policy_versions=(),
                             event_notifications=env.get("CP_EVENT_NOTIFICATION_RECOVERY_ENABLED")=="true",
                             weekly_observation=observe_weekly if weekly_enabled else None,
                             ca_observation=observe_achievements if ca_enabled else None,
                             pb_observation=observe_personal_bests if pb_enabled else None,
                             dink_observation=observe_dink if dink_importer is not None else None,
                             rejoin_observation=observe_rejoins if rejoin_config is not None else None)
        runtime.lease=lease
        runtime.dink_importer=dink_importer
        return runtime
    except BaseException:
        lease.close()
        raise

