"""Staged persistent review interaction controller, explicitly installed by caller.

No cog registration, scheduling, live scoring policy or startup side effects.
Only a trusted runtime may supply the membership loader and approved policy set.
"""
import asyncio
import time
from datetime import datetime, timezone
import discord
from contributions_policy import GUILD_ID, DROPS_CHANNEL_ID, positive_int
from contributions_membership import MembershipSnapshot, MAX_AGE_SECONDS
from contributions_review_delivery import ReviewDeliveryWorker
from contributions_review_ledger import ReviewLedger
from contributions_review_ui import DropReviewView, staff_interaction, review_card
from novus_roles import STAFF_IDS

class ReviewController:
    def __init__(self, bot, ledger, worker, *, load_membership, approved_policy_versions=()):
        if not isinstance(ledger, ReviewLedger) or not isinstance(worker, ReviewDeliveryWorker) or worker.ledger is not ledger:
            raise TypeError("Shared ledger and worker required")
        if not callable(load_membership):
            raise TypeError("Trusted membership loader required")
        self.bot, self.ledger, self.worker = bot, ledger, worker
        self.load_membership = load_membership
        self.approved = frozenset(approved_policy_versions)
        self.views = {}
        self.registration_lock = asyncio.Lock()

    def _bot_id(self):
        did = getattr(getattr(self.bot, "user", None), "id", None)
        if not self.bot.is_ready() or not positive_int(did):
            raise ValueError("Bot not ready")
        return did

    async def register_page(self, *, after=0, limit=100):
        """Reattach controls to existing pending messages, without posting/editing."""
        async with self.registration_lock:
            bot_id = self._bot_id()
            rows = await asyncio.to_thread(self.ledger.pending_cards,after=after,limit=limit)
            for row in rows:
                mid = row["message_id"]
                if (row["bot_id"] != bot_id or row["channel_id"] != DROPS_CHANNEL_ID
                        or mid in self.views):
                    continue
                if not await asyncio.to_thread(self.worker.archive.verify,row["event_key"],row["revision"],row["archive_ref"]):
                    continue
                view = DropReviewView(message_id=mid,bot_id=bot_id,handler=self.handle)
                self.bot.add_view(view,message_id=mid)
                self.views[mid] = view
            return rows[-1]["message_id"] if len(rows)==limit else None

    async def handle(self, interaction, decision, reason=""):
        """Called by a deferred ephemeral interaction; never publicly respond."""
        try:
            result = await self._commit(interaction,decision,reason)
        except (PermissionError,ValueError):
            await interaction.followup.send("Review not committed. Check authorization, evidence, membership and current policy.",ephemeral=True)
            return
        except Exception:
            await interaction.followup.send("Review could not be confirmed. Check its recorded status before retrying.",ephemeral=True)
            return
        action_id, state = result
        mid = interaction.message.id
        view = self.views.pop(mid,None)
        if view is not None:
            view.stop()
        try:
            status = await self.worker.deliver(action_id)
        except Exception:
            status = "delivery_pending"
        msg = "Review recorded." if state == "duplicate" else ("Drop approved." if state == "approved" else "Drop denied.")
        if status != "done":
            msg += " Delivery requires recovery or private staff follow-up."
        await interaction.followup.send(msg,ephemeral=True)

    async def _commit(self, interaction, decision, reason):
        bot_id = self._bot_id()
        mid = getattr(getattr(interaction,"message",None),"id",None)
        if (decision not in ("approve","deny") or not positive_int(mid)
                or not positive_int(interaction.id)
                or not staff_interaction(interaction,message_id=mid,bot_id=bot_id)
                or getattr(interaction.message,"webhook_id",None) is not None):
            raise PermissionError("Invalid review interaction")
        async with self.worker.lock:
            if self.worker.stopped:
                raise ValueError("Review runtime stopped")
            row = await asyncio.to_thread(self.ledger.pending_card,mid)
            if row is None or row["bot_id"] != bot_id or row["channel_id"] != DROPS_CHANNEL_ID:
                raise ValueError("Stale bound review")
            if not await asyncio.to_thread(self.worker.archive.verify,row["event_key"],row["revision"],row["archive_ref"]):
                raise ValueError("Durable evidence unavailable")
            active = set()
            if decision == "approve":
                snapshot = await self.load_membership()
                if not isinstance(snapshot,MembershipSnapshot):
                    raise ValueError("Fresh membership snapshot required")
                if not 0<=int(time.time())-snapshot.generated_at<=MAX_AGE_SECONDS:
                    raise ValueError("Stale membership")
                active = snapshot.active_members | snapshot.active_trials
                if row["policy_version"] not in self.approved:
                    raise ValueError("Unapproved policy")
                if not row["fixed_reward"] and not positive_int(row["drop_value_gp"]):
                    raise ValueError("Missing valuation")
                valuation=await asyncio.to_thread(self.ledger.drop_valuation,row["event_key"])
                if valuation is not None:
                    clan=valuation.get("clan_party")
                    if (not isinstance(clan,list) or not clan
                            or any(not isinstance(p,list) or len(p)!=3 for p in clan)
                            or {p[1] for p in clan}!=set(row["allocation"])):
                        raise ValueError("Verified clan party unavailable")
                    now=int(time.time())
                    for _,did,wid in clan:
                        identity=snapshot.identity(wid,now=now)
                        if identity is None or identity.discord_id!=did or not identity.eligible_for_cp():
                            raise ValueError("Verified linked account ownership changed")
                    expected=review_card(discord.Embed.from_dict(row["original_embed"]),row["allocation"],
                                         drop_value_gp=row["drop_value_gp"],fixed_reward=row["fixed_reward"])
                    visible=getattr(interaction.message,"embeds",())
                    if (len(visible)!=1 or visible[0].title!=expected.title
                            or visible[0].description!=expected.description
                            or visible[0].footer.text!=expected.footer.text
                            or visible[0].colour!=expected.colour):
                        raise ValueError("Displayed review card no longer matches the verified allocation")
            # Fetch current role membership rather than trusting a cached interaction.
            actor = await interaction.guild.fetch_member(interaction.user.id)
            if actor.id != interaction.user.id or actor.bot or not any(r.id in STAFF_IDS for r in actor.roles):
                raise PermissionError("Current staff authorization required")
            if decision == "approve":
                if not 0<=int(time.time())-snapshot.generated_at<=MAX_AGE_SECONDS:
                    raise ValueError("Membership expired during authorization")
                # Check the approved layout including footer and checkmark before
                # the award; pending-only preflight misses title/length overflow.
                review_card(discord.Embed.from_dict(row["original_embed"]),row["allocation"],
                            reviewer_name=actor.display_name,reviewed_at=datetime.now(timezone.utc),
                            drop_value_gp=row["drop_value_gp"],fixed_reward=row["fixed_reward"])
            action_id = "discord:" + str(interaction.id)
            state = await asyncio.to_thread(self.ledger.decide,row["event_key"],action_id,actor.id,
                decision,row["revision"],staff_ids={actor.id},active_recipient_ids=active,
                reason=reason,approved_policy_versions=self.approved,
                bound_message=(DROPS_CHANNEL_ID,mid,bot_id),reviewer_name=actor.display_name)
            return action_id,state

