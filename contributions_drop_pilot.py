"""Disabled-by-default, recovery-only integration for the scoped drop pilot.

The production command tree and ledger are untouched unless explicitly enabled.
An enabled pilot may retain evidence and prepare private draft proposals only.
"""
import asyncio
import os
import re
from dataclasses import dataclass
from datetime import datetime
from functools import wraps

import aiohttp
import discord

from contributions_policy import GUILD_ID,DROPS_CHANNEL_ID,positive_int,utc
from contributions_manual_drop_discord import ManualDropPilot,install_manual_drop
from contributions_drop_verification import DropVerification
from contributions_drop_verification_discord import DropVerificationCommands,install_drop_verification
from contributions_drop_publication import DropCardPublisher
from contributions_drop_thread_archive import DropThreadArchive
from contributions_valuation import WikiPriceCache


def scoped_ids(raw,limit):
    if not isinstance(raw,str) or not raw or len(raw)>limit*20:
        raise ValueError("Explicit pilot ID list required")
    parts=raw.split(",")
    if (not 1<=len(parts)<=limit or any(not re.fullmatch(r"[1-9][0-9]{0,18}",part) for part in parts)
            or any(not positive_int(int(part)) for part in parts)
            or len(set(parts))!=len(parts)):
        raise ValueError("Invalid or duplicate scoped pilot ID")
    return frozenset(int(part) for part in parts)


@dataclass(frozen=True)
class PilotConfig:
    member_ids: frozenset
    staff_ids: frozenset
    launch_at: datetime
    wiki_user_agent: str
    thread_id: int | None


def configured_drop_pilot(env):
    """Validate all settings before creating a client, archive schema or commands."""
    if env.get("CP_DROP_PILOT_ENABLED")!="true":
        return None
    if env.get("CP_REVIEW_RUNTIME_ENABLED")!="true" or env.get("CP_REVIEW_RUNTIME_MODE")!="recovery_only":
        raise ValueError("Drop pilot requires recovery-only runtime")
    host=env.get("CP_APEX_EVIDENCE_HTTPS_HOST","")
    url=env.get("CP_APEX_RANK_HTTPS_URL","")
    token=env.get("CP_APEX_EVIDENCE_HTTPS_TOKEN","")
    if (not re.fullmatch(r"[a-z0-9-]+\.up\.railway\.app",host)
            or url!="https://"+host+"/contributions/rank-evidence"
            or not re.fullmatch(r"[0-9a-f]{64}",token)
            or token in (env.get("RANKING_REGISTRY_TOKEN",""),env.get("CP_MEMBERSHIP_HTTPS_TOKEN",""))):
        raise ValueError("Dedicated authenticated Apex rank evidence transport required")
    launch=utc(datetime.fromisoformat(env.get("CP_LAUNCH_AT","")))
    agent=env.get("CP_DROP_PILOT_WIKI_USER_AGENT","")
    if not isinstance(agent,str) or not re.fullmatch(r"[ -~]{8,160}",agent) or not agent.strip():
        raise ValueError("Explicit descriptive Wiki User-Agent required")
    members=scoped_ids(env.get("CP_DROP_PILOT_USER_IDS",""),10)
    staff=scoped_ids(env.get("CP_DROP_PILOT_STAFF_IDS",""),25)
    raw_thread=env.get("CP_DROP_PILOT_PROOF_THREAD_ID","")
    thread=None
    if raw_thread:
        ids=scoped_ids(raw_thread,1)
        thread=next(iter(ids))
        if thread==DROPS_CHANNEL_ID:
            raise ValueError("Public drops channel is not a private proof thread")
    return PilotConfig(members,staff,launch,agent,thread)


class PilotActivity:
    """Stop accepting new callbacks, then drain active operations before lease release."""
    def __init__(self):
        self.accepting=True
        self.active=set()

    async def drain(self):
        self.accepting=False
        # Captured callbacks may still be finishing a durable archive transaction.
        current=asyncio.current_task()
        tasks=[task for task in self.active if task is not current]
        if tasks:
            await asyncio.gather(*tasks,return_exceptions=True)


def managed(method):
    @wraps(method)
    async def call(self,interaction,*args,**kwargs):
        activity=self.activity
        if not activity.accepting:
            await interaction.response.send_message("The drop pilot is unavailable.",ephemeral=True)
            return
        task=asyncio.current_task()
        activity.active.add(task)
        try:
            return await method(self,interaction,*args,**kwargs)
        finally:
            activity.active.discard(task)
    return call


class ManagedManualPilot(ManualDropPilot):
    open=managed(ManualDropPilot.open)
    submit=managed(ManualDropPilot.submit)

    async def autocomplete(self,interaction,current):
        return await super().autocomplete(interaction,current) if self.activity.accepting else []


class ManagedVerificationPilot(DropVerificationCommands):
    inspect=managed(DropVerificationCommands.inspect)
    preview_card=managed(DropVerificationCommands.preview_card)
    publish_card=managed(DropVerificationCommands.publish_card)
    submit=managed(DropVerificationCommands.submit)

    async def staff(self,interaction,actor_id=None):
        if not self.activity.accepting:
            raise PermissionError("Drop pilot stopped")
        return await super().staff(interaction,actor_id)


class DropPilotRuntime:
    """Own one shared Wiki session and exact guild-scoped command registration."""
    def __init__(self,tree,session,activity,manual,verification):
        self.tree,self.session,self.activity=tree,session,activity
        self.manual,self.verification=manual,verification
        self.commands=[]
        self.closed=False

    async def close(self):
        if self.closed:
            return
        await self.activity.drain()
        guild=discord.Object(id=GUILD_ID)
        for cmd in self.commands:
            # Remove only registrations created by this pilot, not another cog.
            if self.tree.get_command(cmd.name,guild=guild) is cmd:
                self.tree.remove_command(cmd.name,guild=guild)
        self.commands.clear()
        await self.session.close()
        self.closed=True


async def install_configured_drop_pilot(runtime,tree,environ=None):
    """Install on the caller's tree, never sync. Reuse the locked recovery runtime."""
    from contributions_review_runtime import ReviewRuntime,VolumeLease
    config=configured_drop_pilot(os.environ if environ is None else environ)
    if config is None:
        return None
    if (not isinstance(runtime,ReviewRuntime) or not isinstance(runtime.lease,VolumeLease)
            or runtime.lease.fd is None or runtime.controller.approved
            or runtime.worker.stopped or runtime.bot.tree is not tree):
        raise ValueError("Active locked recovery runtime with no approved policy required")
    guild=discord.Object(id=GUILD_ID)
    if any(tree.get_command(name,guild=guild) is not None for name in ("drop","dropreview")):
        raise ValueError("Existing guild command would conflict with drop pilot")
    activity=PilotActivity()
    session=aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20),trust_env=False)
    pilot=None
    try:
        # Dink receipts and manual screenshots must use the same locked proof DB.
        verifier=DropVerification(runtime.controller.ledger,runtime.worker.archive,
                                  dink=getattr(runtime,"dink_importer",None))
        publisher=DropCardPublisher(verifier,runtime.controller)
        mirror=DropThreadArchive(runtime.bot,verifier.manual,thread_id=config.thread_id) if config.thread_id else None
        manual=ManagedManualPilot(verifier.manual,runtime.controller.load_membership,
            pilot_user_ids=config.member_ids,mirror_receipt=mirror.mirror if mirror else None)
        staff=ManagedVerificationPilot(verifier,runtime.controller.load_membership,
            WikiPriceCache(session,config.wiki_user_agent),launch_at=config.launch_at,
            staff_pilot_ids=config.staff_ids,publisher=publisher)
        manual.activity=staff.activity=activity
        pilot=DropPilotRuntime(tree,session,activity,manual,staff)
        pilot.commands.append(install_manual_drop(tree,manual))
        pilot.commands.append(install_drop_verification(tree,staff))
        return pilot
    except BaseException:
        if pilot is not None:
            await pilot.close()
        else:
            await session.close()
        raise
