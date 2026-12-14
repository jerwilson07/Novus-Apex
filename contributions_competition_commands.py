"""Private competition staff workflow; no production registration or scoring.

Published results come only from the configured authenticated Sync loader.
Historical eligibility is explicitly attested, with screenshot evidence retained.
"""
import asyncio
import io
import json
import time
import hashlib
import discord
from discord import app_commands
from contributions_event_commands import parse_ids
from contributions_policy import GUILD_ID,positive_int
from contributions_membership import MembershipSnapshot
from contributions_review_ledger import ReviewLedger,identifier
from contributions_evidence_archive import EvidenceArchive,Screenshot,MAX_IMAGE_BYTES
from contributions_published_competitions import (
    queue_published_result,pending_competition_proposals,verify_competition_proposal,
    read_competition_evidence)
from novus_roles import STAFF_IDS
from novus_brand_palette import BLUE

class CompetitionCommands:
    def __init__(self,ledger,archive,load_membership,load_results,*,launch_at):
        if not isinstance(ledger,ReviewLedger) or not isinstance(archive,EvidenceArchive) or not callable(load_membership) or not callable(load_results):
            raise TypeError("Trusted competition services required")
        self.ledger=ledger
        self.archive=archive
        self.load_membership=load_membership
        self.load_results=load_results
        self.launch_at=launch_at
        self.lock=asyncio.Lock()

    async def staff(self,interaction):
        if interaction.guild_id!=GUILD_ID or interaction.user.bot or not positive_int(interaction.id):
            raise PermissionError("Novus staff only")
        member=await interaction.guild.fetch_member(interaction.user.id)
        if member.id!=interaction.user.id or member.bot or not any(r.id in STAFF_IDS for r in member.roles):
            raise PermissionError("Current staff required")
        return member

    async def submit_evidence(self,interaction,competition_id,content_type,historical_wom_ids,screenshot,confirmed):
        from contributions_evidence_archive import image_digest
        if confirmed is not True:
            raise ValueError("Explicit historical membership confirmation required")
        cid=parse_ids(competition_id)
        if len(cid)!=1:
            raise ValueError("One competition required")
        wids=frozenset(parse_ids(historical_wom_ids))
        async with self.lock:
            staff=await self.staff(interaction)
            results=await self.load_results()
            snapshot=await self.load_membership()
            if not isinstance(snapshot,MembershipSnapshot):
                raise ValueError("Current membership required")
            # Bind the retained screenshot to the exact attested group, scope
            # and original staff ID. The proposal record retains the reference.
            digest=image_digest(screenshot)
            scope=json.dumps([cid[0],staff.id,content_type,sorted(wids),digest],separators=(",",":"))
            key="weekly-proof:"+hashlib.sha256(scope.encode()).hexdigest()
            ref=await asyncio.to_thread(self.archive.retain,key,1,[screenshot])
            staff=await self.staff(interaction)
            return await asyncio.to_thread(queue_published_result,self.ledger,results,cid[0],snapshot,
                now=int(time.time()),launch_at=self.launch_at,content_type=content_type,
                attestor_id=staff.id,historical_wom_ids=wids,historical_proof=key+":"+ref)

    async def proof(self,record):
        from contributions_evidence_archive import image_digest
        value=record["historical_proof"]
        if not isinstance(value,str):
            raise ValueError("Missing historical proof")
        parts=value.split(":")
        if len(parts)!=4 or parts[0]!="weekly-proof" or parts[2]!="archive":
            raise ValueError("Unbound historical proof")
        key=":".join(parts[:2])
        images=await asyncio.to_thread(self.archive.read,key,1,":".join(parts[2:]))
        if len(images)!=1:
            raise ValueError("Expected one historical proof")
        scope=json.dumps([record["competition_id"],record["attestor_id"],record["content_type"],
            record["historical_wom_ids"],image_digest(images[0])],separators=(",",":"))
        if key!="weekly-proof:"+hashlib.sha256(scope.encode()).hexdigest():
            raise ValueError("Historical proof scope mismatch")
        return images[0]

    async def inspect(self,interaction,event_key="",after=""):
        await self.staff(interaction)
        if event_key and after:
            raise ValueError("Use one review selector")
        rows=await asyncio.to_thread(pending_competition_proposals,self.ledger,
            after=after,event_key=event_key or None,limit=10)
        if not event_key or not rows:
            return {"rows":rows}
        row=rows[0]
        snapshot=await self.load_membership()
        detail=await asyncio.to_thread(verify_competition_proposal,self.ledger,row,snapshot,now=int(time.time()))
        record=await asyncio.to_thread(read_competition_evidence,self.ledger,row["evidence_ref"])
        screenshot=await self.proof(record)
        await self.staff(interaction)
        return {"rows":rows,"detail":detail,"screenshot":screenshot}

    async def decide(self,interaction,event_key,revision,decision,reason):
        # This service only handles the unapproved Council draft. Approval
        # requires a later explicit approved-policy valuation adapter.
        if decision not in ("deny","correction") or not positive_int(revision):
            raise ValueError("Only draft denial/correction is supported")
        async with self.lock:
            staff=await self.staff(interaction)
            result=await self.inspect(interaction,event_key)
            rows=result["rows"]
            if not rows or rows[0]["revision"]!=revision:
                raise ValueError("Stale pending competition")
            row=rows[0]
            if staff.id in (row["submitter"],row["attestor_id"]):
                raise PermissionError("Independent staff review required")
            staff=await self.staff(interaction)
            return await asyncio.to_thread(self.ledger.decide,event_key,"competition-review:"+str(interaction.id),
                staff.id,decision,revision,staff_ids={staff.id},active_recipient_ids=set(),reason=reason,
                approved_policy_versions=(),expected_evidence_ref=row["evidence_ref"],require_unbound=True)

def install_competition_commands(tree,service):
    if not isinstance(service,CompetitionCommands):
        raise TypeError("Trusted competition services required")
    guild=discord.Object(id=GUILD_ID)
    names=("competitioncredit","competitionreview","competitiondecision")
    if any(tree.get_command(name,guild=guild) or tree.get_command(name) for name in names):
        raise ValueError("Competition command already exists")

    @app_commands.choices(content_type=[app_commands.Choice(name="Standard boss",value="standard_boss"),
        app_commands.Choice(name="Long/wave boss",value="long_or_wave_boss"),app_commands.Choice(name="Raid",value="raid")])
    async def credit(interaction:discord.Interaction,competition_id:str,content_type:str,
                     historical_wom_ids:str,proof:discord.Attachment,confirmed:bool):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            await service.staff(interaction)
            if confirmed is not True or not 1<=proof.size<=MAX_IMAGE_BYTES or proof.content_type not in ("image/png","image/jpeg","image/webp"):
                raise ValueError("Confirmed historical screenshot required")
            result=await service.submit_evidence(interaction,competition_id,content_type,historical_wom_ids,
                Screenshot(proof.content_type,await proof.read()),confirmed)
            await interaction.followup.send(f"Competition intake: {result['status']}. {len(result['queued'])} proposals; {len(result['held'])} held. No CP awarded.",ephemeral=True)
        except Exception:
            await interaction.followup.send("Competition intake not confirmed. Check existing proposals and verified historical evidence before retrying.",ephemeral=True)

    async def review(interaction:discord.Interaction,event_key:str="",after:str=""):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            result=await service.inspect(interaction,event_key,after)
            rows=result["rows"]
            if "detail" in result:
                d=result["detail"]
                shot=result["screenshot"]
                ext={"image/png":"png","image/jpeg":"jpg","image/webp":"webp"}[shot.media_type]
                embed=discord.Embed(title="NOVUS | Competition contribution review",colour=discord.Colour(BLUE),
                    description=f"Proposal: `{rows[0]['event_key']}`\nRevision: {rows[0]['revision']}\nRecipient: <@{d['discord_id']}>\n{d['activity'].upper()}: {d['gain']:,} KC\nProposed CP: **{d['points']:,}**\nAttested by: <@{d['attestor_id']}>")
                embed.set_footer(text="Draft policy · no points awarded")
                await interaction.followup.send(embed=embed,file=discord.File(io.BytesIO(shot.data),filename=f"weekly-proof.{ext}"),
                    ephemeral=True,allowed_mentions=discord.AllowedMentions.none())
            else:
                msg="**Pending competition contributions**\n"+"\n".join(f"`{r['event_key']}`" for r in rows) if rows else "No matching pending proposals."
                if len(rows)==10:
                    msg+=f"\nNext page cursor: `{rows[-1]['event_key']}`"
                await interaction.followup.send(msg,ephemeral=True)
        except Exception:
            await interaction.followup.send("Competition review unavailable or proof could not be verified.",ephemeral=True)

    @app_commands.choices(decision=[app_commands.Choice(name="Deny",value="deny"),app_commands.Choice(name="Request correction",value="correction")])
    async def decide(interaction:discord.Interaction,event_key:str,revision:int,decision:str,reason:str):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            result=await service.decide(interaction,event_key,revision,decision,reason)
            await interaction.followup.send(f"Competition decision: {result}. No CP awarded.",ephemeral=True)
        except Exception:
            await interaction.followup.send("Decision not confirmed. Verify current proposal and independent staff authorization.",ephemeral=True)

    for name,description,callback in zip(names,("Stage verified weekly competition credit","Inspect weekly competition proof","Record independent draft competition decision"),(credit,review,decide)):
        tree.add_command(app_commands.Command(name=name,description=description,callback=callback),guild=guild)
