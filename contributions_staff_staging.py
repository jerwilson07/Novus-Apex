"""Staff-only staging adapter, no live awards.

A proof verifier must explicitly confirm acquisition time, actual recipient,
guest identities, and whether an observation is distinct or a duplicate.
The adapter retrieves the canonical valuation and resumes the same public card.
"""
import asyncio
from datetime import datetime
from contextlib import closing
import sqlite3
from contributions_policy import GUILD_ID,normalize_rsn,utc
from contributions_membership import MembershipSnapshot
from contributions_drop_ledger_bridge import verified_intake,stage_verified_drop,stage_verified_achievement
from contributions_drop_correlation import EventRegistry
from contributions_ranking_preview import Participant
from contributions_pet_ledger import PetLedger,stage_manual_pet
from contributions_final_handoff import handoff
from contributions_drop_publisher import check_channel
from novus_roles import STAFF_IDS

class StaffStaging:
    def __init__(self,runtime,program_started_at):
        self.runtime=runtime
        self.start=utc(program_started_at)
        self.registry=EventRegistry(runtime.ledger.path)
        self.pets=PetLedger(runtime.ledger)
        from contributions_duplicate_cleanup import DuplicateCleanup
        self.duplicates=DuplicateCleanup(runtime.review,runtime.ledger)
        self.lock=asyncio.Lock()

    async def stage(self,channel,intake_id,revision,actor_id,*,recipient=None,guests=(),
                    acquired_at=None,distinct_reviewed=False,same_event_key=None,
                    historical=False,proof_kind=None):
        check_channel(channel)
        async with self.lock:
            actor=await channel.guild.fetch_member(actor_id)
            if actor.id!=actor_id or not {r.id for r in actor.roles}&STAFF_IDS:
                raise PermissionError("Current staff role required")
            evidence,owner,received,digest=await asyncio.to_thread(verified_intake,self.runtime.review,
                intake_id,actor_id,{actor_id},revision)
            claim=evidence["claim"]
            snapshot=await self.runtime.snapshot_provider()
            if not isinstance(snapshot,MembershipSnapshot):
                raise ValueError("Current membership required")
            common=dict(attestor_id=actor_id,staff_ids={actor_id},expected_revision=revision,
                        snapshot=snapshot,program_started_at=self.start)
            if claim["item_key"].startswith("item:"):
                item=self.runtime.catalogue.current.resolve(claim["item_key"])
                if item is None:
                    raise ValueError("Canonical catalogue item unavailable")
                clan=[]
                for p in claim["participants"]:
                    identity=snapshot.identity(p["wom_id"])
                    if identity is None or identity.discord_id!=p["discord_id"] or not identity.eligible_for_cp():
                        raise ValueError("Participant identity changed")
                    clan.append(Participant(p["rsn"],identity))
                if not isinstance(guests,tuple) or len(guests)!=claim["guest_count"]:
                    raise ValueError("Confirm actual guest names and count")
                names=tuple(normalize_rsn(g) for g in guests)
                if len(set(names))!=len(names) or set(names)&set(snapshot.account_names.values()):
                    raise ValueError("Unresolved or known clan account cannot be a guest")
                if acquired_at is None or recipient is None:
                    raise ValueError("Verify recipient and acquisition timestamp")
                # An already-staged source can resume without a fresh price.
                if self.runtime.registry is None:
                    raise ValueError("Valuation catalogue unavailable")
                entry=self.runtime.registry.resolve(item.item_id)
                if entry is None:
                    raise ValueError("Item eligibility unresolved")
                quote=None if same_event_key is not None else await self.runtime.prices.quote(entry.completed_item_id or entry.item_id)
                result=await asyncio.to_thread(stage_verified_drop,self.runtime.review,self.runtime.ledger,self.registry,intake_id,
                    **common,entry=entry,quote=quote,recipient=recipient,clan=tuple(clan),
                    guests=tuple(Participant(n,None,True) for n in names),occurred_at=acquired_at,
                    distinct_reviewed=distinct_reviewed,same_event_key=same_event_key)
            elif claim["item_key"].startswith("pet:"):
                if acquired_at is None:
                    raise ValueError("Verify new pet acquisition timestamp")
                result=await asyncio.to_thread(stage_manual_pet,self.runtime.review,self.pets,intake_id,
                    **common,acquired_at=acquired_at,proof_kind=proof_kind,
                    distinct_reviewed=distinct_reviewed,same_event_key=same_event_key)
            else:
                result=await asyncio.to_thread(stage_verified_achievement,self.runtime.review,self.runtime.ledger,intake_id,
                    **common,proof_kind=proof_kind,historical=historical,acquired_at=acquired_at)
            key=result.get("event_key")
            if not key:
                return result
            # Duplicate reports may point at another card. Do not rebind them.
            try:
                from contributions_final_handoff import proposal_for_intake
                await asyncio.to_thread(proposal_for_intake,self.runtime.queue,self.runtime.ledger,intake_id,revision,key)
            except ValueError:
                if result.get("status")=="existing_review":
                    await asyncio.to_thread(self.duplicates.record,intake_id,revision,key,actor_id)
                    cleanup=await self.duplicates.recover(channel,self.runtime.bot)
                    return dict(result,handoff="linked_existing",cleanup=cleanup)
                raise
            if result.get("state")!="pending":
                return result
            publication=await handoff(self.runtime.queue,self.runtime.ledger,channel,self.runtime.bot,intake_id,revision,key,
                snapshot_provider=self.runtime.snapshot_provider,policy_provider=self.runtime.policies)
            return dict(result,handoff=publication)
