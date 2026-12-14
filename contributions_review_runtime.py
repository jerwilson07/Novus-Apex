"""Opt-in CP review lifecycle. Off by default; no ingestion or new scoring policy."""
import asyncio
import logging
import os
from pathlib import Path
from contributions_review_ledger import ReviewLedger
from contributions_evidence_archive import EvidenceArchive
from contributions_review_discord import DiscordReviewAdapter
from contributions_review_delivery import ReviewDeliveryWorker
from contributions_review_controller import ReviewController
from contributions_event_notifications import EventNotificationWorker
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
    def __init__(self, bot, ledger, archive, *, load_membership, approved_policy_versions=(), interval=60, event_notifications=False):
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
        self.interval = interval
        self.task = None
        self.lease = None
        self.register_after = 0
        self.delivery_after = None

    async def tick(self):
        if not self.bot.is_ready():
            return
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

    async def close(self):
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

def configured_runtime(bot, environ=None):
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
    # Recovery-only permits processing previously committed decisions. It
    # cannot approve new awards because the allowlist is intentionally empty.
    lease=VolumeLease(directory/"review-runtime.lock")
    try:
        runtime=ReviewRuntime(bot,ReviewLedger(directory/"review.sqlite3"),
                             EvidenceArchive(directory/"proof.sqlite3"),
                             load_membership=load,approved_policy_versions=(),
                             event_notifications=env.get("CP_EVENT_NOTIFICATION_RECOVERY_ENABLED")=="true")
        runtime.lease=lease
        return runtime
    except BaseException:
        lease.close()
        raise
