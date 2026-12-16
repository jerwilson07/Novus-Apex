"""Opt-in CP review orchestration. Default production startup is untouched.

This is an integration harness, not an activation switch for awards. The
draft policy remains incapable of awarding CP or promoting members.
"""
import asyncio
from pathlib import Path
import logging
import discord
from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID
from contributions_ranking_preview import load_draft
from contributions_drop_catalogue import CatalogueCache
from contributions_drop_valuation_registry import ValuationRegistry
from contributions_valuation import WikiPriceCache
from contributions_drop_command import build_command
from contributions_drop_intake import ManualIntake,archive_and_stage
from contributions_drop_intake_review import IntakeReview
from contributions_drop_proof_upload import read_upload,restore_proof_views
from contributions_drop_review_card import deliver_private_notifications,recover_denied_cards
from contributions_drop_publisher import PublicationQueue,publish_pending,restore_bound,check_channel
from contributions_dink_publication import DinkPublication,publish_pending as publish_dink
from contributions_review_recovery import restore_final_cards,recover_decisions
from contributions_review_ledger import ReviewLedger

log=logging.getLogger(__name__)

class ContributionRuntime:
    def __init__(self,bot,root,session,*,snapshot_provider,user_agent,pinned_message_id=None,program_started_at=None,dink_exchange=None,proof_archive_thread_id=None):
        load_draft()  # fail closed if draft policy flags change
        self.bot=bot
        self.root=Path(root)
        self.session=session
        self.snapshot_provider=snapshot_provider
        self.pinned_message_id=pinned_message_id
        self.catalogue=CatalogueCache(session,user_agent)
        self.prices=WikiPriceCache(session,user_agent)
        self.registry=None
        self.intake=ManualIntake(self.root/"manual_intake.sqlite3")
        self.review=IntakeReview(self.intake)
        self.queue=PublicationQueue(self.review)
        self.ledger=ReviewLedger(self.root/"review.sqlite3")
        self.dink=DinkPublication(self.ledger)
        self.proof_archive_thread_id=proof_archive_thread_id
        self.thread_archive=None
        if proof_archive_thread_id is not None:
            from contributions_thread_archive import ThreadArchive
            self.thread_archive=ThreadArchive(self.ledger,self.review)
        self.lock=asyncio.Lock()
        self.restored=False
        self.registry_error=False
        self.routing=None
        self.dink_exchange=dink_exchange
        if dink_exchange is not None:
            from dink_observation_exchange import ImportedObservations
            from contributions_dink_intake import DinkIntakeRouter
            from contributions_dink_routing import DinkRouting
            self.routing=DinkRouting(ImportedObservations(self.root/"dink_feed_observations.sqlite3"),DinkIntakeRouter(self.intake))
        self.staging=None
        if program_started_at is not None:
            from contributions_staff_staging import StaffStaging
            self.staging=StaffStaging(self,program_started_at)

    async def policies(self):
        # No draft is ever allowed to award CP.
        return ()

    async def valuation(self,item):
        if self.registry is None:
            return None
        return await self.registry.estimate(item,self.prices)

    async def archive(self,draft,selection,snapshot,url):
        return await archive_and_stage(self.intake,self.session,draft,selection,snapshot,url)

    async def proof_loader(self,attachment):
        return await read_upload(self.review,self.session,attachment)

    async def refresh_catalogue(self):
        # CatalogueCache retains normalized item identities. Build the
        # valuation registry from its exact tradeable mapping identities.
        if await self.catalogue.refresh():
            rows=[{"id":item.item_id,"name":item.name} for item in self.catalogue.current.items.values()
                  if item.item_id is not None]
            try:
                self.registry=ValuationRegistry(rows)
                self.registry_error=False
            except ValueError:
                self.registry=None
                self.registry_error=True
                log.warning("CP valuation catalogue requires reconciliation")

    def command(self):
        return build_command(catalogue_provider=lambda:self.catalogue.current,
            snapshot_provider=self.snapshot_provider,pinned_message_id=self.pinned_message_id,
            valuation_provider=self.valuation,intake_handler=self.archive)

    def held_command(self):
        if self.routing is None:
            raise ValueError("Dink exchange not configured")
        from contributions_dink_staff import build_held_command
        return build_held_command(self)

    async def tick(self,channel):
        """One explicitly invoked worker cycle; no implicit task or channel writes."""
        check_channel(channel)
        if self.bot.user is None:
            raise ValueError("Bot identity required")
        async with self.lock:
            load_draft()
            await self.refresh_catalogue()
            result={"valuation_ready":self.registry is not None}
            if not self.restored:
                result["intake_restored"]=[]
                after=0
                while True:
                    rows=await asyncio.to_thread(self.queue.active_bound,after,100)
                    if not rows:
                        break
                    result["intake_restored"].extend(await restore_bound(self.queue,channel,self.bot,after=after,limit=100,staging=self.staging))
                    after=rows[-1][3]
                if self.staging is not None:
                    from contributions_staff_controls import restore_staging_views
                    result["staging_restored"]=await restore_staging_views(self.staging,channel,self.bot)
                result["final_restored"]=await restore_final_cards(self.ledger,channel,self.bot,
                    snapshot_provider=self.snapshot_provider,policy_provider=self.policies)
                restore_proof_views(self.review,self.bot,self.proof_loader)
                self.restored=True
            if self.routing is not None:
                origin,key=self.dink_exchange
                imported=[]
                try:
                    for _ in range(3):
                        ident=await self.routing.imports.pull_one(self.session,origin,key)
                        if ident is None:
                            break
                        imported.append(ident)
                except Exception:
                    log.warning("Dink observation import unavailable")
                result["imported"]=imported
                result["routed"]=await self.routing.route_pending(self)
            result["manual"]=await publish_pending(self.queue,channel,self.bot.user.id,staging=self.staging)
            result["dink"]=await publish_dink(self.dink,channel,self.bot,self.catalogue.current,
                snapshot_provider=self.snapshot_provider,policy_provider=self.policies)
            await deliver_private_notifications(self.review,self.bot,proof_loader=self.proof_loader)
            if self.staging is not None:
                result["duplicate_cleanup"]=await self.staging.duplicates.recover(channel,self.bot)
            result["denial_cleanup"]=await recover_denied_cards(self.review,self.bot,channel)
            result["unresolved_notifications"]=await asyncio.to_thread(self.review.unresolved_notifications)
            result["recovery"]=await recover_decisions(self.ledger,self.bot)
            if self.thread_archive is not None:
                try:
                    thread=await self.bot.fetch_channel(self.proof_archive_thread_id)
                    result["archive"]=await self.thread_archive.run(thread,self.bot,self.proof_archive_thread_id)
                except Exception:
                    log.warning("CP proof archive requires reconciliation; database proof preserved")
                    result["archive"]="reconciliation_required"
            return result
