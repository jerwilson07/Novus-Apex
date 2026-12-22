"""Opt-in, launch-only Discord migration executor.

Never activated by rank preview, the public /rank command, or a signed file
alone. Requires separately enabled maintenance, a pinned reviewed manifest,
approved policy, dedicated secrets and live Sync rank authority before a role
write. No startup execution. All commands and responses are private.
"""
import asyncio
import io
import re
import os
import fcntl
import sqlite3
from datetime import datetime,timezone,timedelta
from contextlib import asynccontextmanager
from pathlib import Path
from contributions_policy import GUILD_ID,stamp
from contributions_migration_discord import configuration,read_attachment,parse_json
from contributions_migration_executor import digest
from contributions_migration_authorization import _actor,_open,_now,_canonical,EXECUTION_TTL,apply_authorized
from contributions_migration_evidence import configured_loader
from contributions_final_placement import configured_plan_loader,issue_placement,apply_placement
from contributions_review_ledger import ReviewLedger,current_points_view_matches
from contributions_rank_migration import RankMigration,read_rank_journal,restore_recorded_rank
from contributions_discord_rank_transport import DiscordRankTransport,launch_catalogue,authority_loader
from novus_roles import COUNCIL_IDS

WRITERS=("CP_REVIEW_RUNTIME_ENABLED","CP_DROP_PILOT_ENABLED","CP_PB_OBSERVATION_ENABLED","CP_DINK_RETAINED_IMPORT_ENABLED")

def validate_recovery(env,review,*,now=None):
    """Require current operator-attested independent recovery evidence.

    This checks the attestation, not the remote storage provider or its contents.
    The operator must independently verify restorability before recording it.
    """
    raw=env.get("CP_MIGRATION_RECOVERY_ATTESTATION","")
    if not isinstance(raw,str) or not 0<len(raw)<=4096:
        raise ValueError("Independent recovery attestation required")
    try:
        doc=parse_json(raw.encode())
        if not isinstance(doc,dict) or set(doc)!={
            "manifest_fingerprint","policy_digest","verified_at",
            "apex_backup_ref","sync_backup_ref","role_snapshot_sha256",
            "off_volume_restore_verified","role_snapshot_verified"
        }:
            raise ValueError("Invalid recovery attestation")
        if (doc["manifest_fingerprint"]!=review.fingerprint
                or doc["policy_digest"]!=digest(review.policy)
                or doc["off_volume_restore_verified"] is not True
                or doc["role_snapshot_verified"] is not True):
            raise ValueError("Recovery evidence not bound to this review")
        refs=[doc[k] for k in ("apex_backup_ref","sync_backup_ref")]
        if any(not isinstance(v,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{7,199}",v)
               or v.startswith(("/","file:","local:","same-volume:")) for v in refs) or refs[0]==refs[1]:
            raise ValueError("Distinct independent backup references required")
        h=doc["role_snapshot_sha256"]
        if not isinstance(h,str) or not re.fullmatch(r"[0-9a-f]{64}",h) or h in (
                review.fingerprint,digest(review.policy)) or len(set(h))<8:
            raise ValueError("Independent role snapshot hash required")
        verified=datetime.fromisoformat(doc["verified_at"])
        now=now or datetime.now(timezone.utc)
        if (verified.tzinfo is None or stamp(verified)!=doc["verified_at"]
                or not datetime.fromisoformat(review.cutoff)<=verified<=now
                or now-verified>timedelta(hours=24)):
            raise ValueError("Fresh recovery evidence required")
    except (TypeError,KeyError,AttributeError,ValueError) as exc:
        raise ValueError("Independent recovery attestation missing, invalid or stale") from exc
    return doc

def validate_environment(env):
    if env.get("CP_MIGRATION_EXECUTION_ENABLED")!="true":
        return None
    if (env.get("CP_MIGRATION_MAINTENANCE")!="true" or any(env.get(k)=="true" for k in WRITERS)):
        raise ValueError("Isolated migration maintenance required; other CP writers must be stopped")
    review=configuration(env)
    if review is None:
        raise ValueError("Pinned approved review configuration required")
    proof=env.get("CP_MIGRATION_EXECUTOR_READ_TOKEN","")
    if (not re.fullmatch(r"[0-9a-f]{64}",proof)
            or any(proof==v for k,v in env.items() if k!="CP_MIGRATION_EXECUTOR_READ_TOKEN")):
        raise ValueError("Independent historical evidence credential required")
    validate_recovery(env,review)
    return review,proof

def existing_ledger(root):
    data=root/"clan_points"
    path=data/"review.sqlite3"
    if data.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError("Existing persistent review ledger required")
    # Do not bootstrap a blank or legacy database during the launch command.
    with sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True) as db:
        if not current_points_view_matches(db):
            raise ValueError("Existing current CP view must be verified")
    return ReviewLedger(path)

def existing_archive(root):
    path=root/"clan_points"/"manual_achievements.sqlite3"
    if path.is_symlink() or not path.is_file():
        raise ValueError("Existing private manual archive required")
    return path

def ticket_actor(ticket,kind,review,actor):
    body=_open(ticket,kind,review.key,_now(None),EXECUTION_TTL)
    if body["council_actor"]!=actor:
        raise PermissionError("Only the current Council signatory may execute their ticket")
    return body

def install(bot,env):
    config=validate_environment(env)
    if config is None:return False
    import discord
    from discord import app_commands
    from contributions_report_commands import configured_evidence_loader,configured_manual_membership
    review,proof=config
    root,load_rank=configured_evidence_loader(GUILD_ID,env)
    archive=existing_archive(root)
    load_proofs=configured_loader(proof,load_rank,archive)
    rank_enabled=env.get("CP_MIGRATION_RANK_EXECUTION_ENABLED")=="true"
    if rank_enabled:
        from contributions_final_placement import validate_policy
        validate_policy(review.policy)
        _,load_primary=configured_manual_membership(GUILD_ID,env)
        confirm=authority_loader(env["CP_MANUAL_MEMBERSHIP_TOKEN"])
    lock=asyncio.Lock()
    @asynccontextmanager
    async def exclusive():
        # A process-level lock prevents overlapping CP/role operations on the
        # same persistent volume, including during a rolling restart.
        async with lock:
            path=root/"clan_points"/"migration_maintenance.lock"
            fd=os.open(path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
            try:
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                yield
            finally:
                os.close(fd)
    group=app_commands.Group(name="migrationexecute",description="Private migration maintenance commands",guild_only=True)

    async def send_json(interaction,obj,name,message):
        await interaction.followup.send(message,file=discord.File(io.BytesIO(_canonical(obj)),filename=name),
            ephemeral=True,allowed_mentions=discord.AllowedMentions.none())

    async def failure(interaction):
        await interaction.followup.send("Migration operation unavailable or interrupted. Check private audit state before retrying; a role transition may require journal recovery.",ephemeral=True)

    async def context(interaction,attachment):
        _,actor=await _actor(interaction,COUNCIL_IDS)
        manifest=await read_attachment(attachment)
        review.validate(manifest)
        return actor,manifest

    @group.command(name="cp",description="Apply exact signed historical CP receipt batch")
    @app_commands.describe(confirmation="Type APPLY CP to execute the signed batch")
    async def cp(interaction:discord.Interaction,manifest:discord.Attachment,approval:discord.Attachment,confirmation:str):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            actor,doc=await context(interaction,manifest)
            if confirmation!="APPLY CP" or lock.locked():raise ValueError("Explicit execution or exclusive operation required")
            ticket=await read_attachment(approval)
            ticket_actor(ticket,"council_approval",review,actor)
            async with exclusive():
                from contributions_migration_backup import capture_checkpoint
                validate_recovery(env,review)
                checkpoint=await asyncio.to_thread(capture_checkpoint,root,review.fingerprint)
                validate_recovery(env,review)
                ledger=await asyncio.to_thread(existing_ledger,root)
                out=await apply_authorized(ledger,interaction.guild,doc,review.policy,ticket=ticket,
                    key=review.key,load_fresh_evidence=load_proofs)
            await send_json(interaction,out,"cp-batch-result.json",
                "Historical CP batch returned the attached result. Verified local checkpoint: "+
                checkpoint["checkpoint_id"]+". No rank roles were changed.")
        except Exception:
            await failure(interaction)

    if rank_enabled:
        @group.command(name="preview",description="Calculate current placements from an applied CP batch")
        async def preview(interaction:discord.Interaction,manifest:discord.Attachment,batch_id:str):
            await interaction.response.defer(ephemeral=True,thinking=True)
            try:
                _,doc=await context(interaction,manifest)
                if not re.fullmatch(r"[0-9a-f]{64}",batch_id) or lock.locked():raise ValueError("Invalid batch or busy")
                async with exclusive():
                    ledger=await asyncio.to_thread(existing_ledger,root)
                    plan=await configured_plan_loader(ledger,doc,review.policy,load_rank)(batch_id)
                await send_json(interaction,plan,"post-batch-placement-preview.json","Current CP and tenure placement preview. No role changes authorized.")
            except Exception:
                await failure(interaction)

        @group.command(name="sign_rank",description="Sign a specific current rank placement")
        @app_commands.describe(member="Review this member in the private post-batch plan first",
            confirmation="Type SIGN RANK after checking CP, tenure and target rank")
        async def sign_rank(interaction:discord.Interaction,manifest:discord.Attachment,batch_id:str,
                            member:discord.Member,expected_rank:str,expected_cp:int,confirmation:str,
                            allow_lower_rank:bool=False,approve_prestige:bool=False):
            await interaction.response.defer(ephemeral=True,thinking=True)
            try:
                _,doc=await context(interaction,manifest)
                if (confirmation!="SIGN RANK" or lock.locked() or not re.fullmatch(r"[0-9a-f]{64}",batch_id)):
                    raise ValueError("Explicit signature required")
                async with exclusive():
                    ledger=await asyncio.to_thread(existing_ledger,root)
                    plan=await configured_plan_loader(ledger,doc,review.policy,load_rank)(batch_id)
                    from contributions_final_placement import proposal
                    row=proposal(plan,member.id)["row"]
                    if (row["candidate"]!=expected_rank.strip().lower() or row["lifetime_cp"]!=expected_cp):
                        raise ValueError("Reviewed CP or rank changed")
                    ticket=await issue_placement(interaction,plan,member.id,key=review.key,
                        allow_lower_rank=allow_lower_rank,approve_prestige=approve_prestige)
                await send_json(interaction,ticket,"rank-approval.json","Signed one member's exact placement. No roles changed.")
            except Exception:
                await failure(interaction)

        @group.command(name="rank",description="Execute one independently signed current placement")
        @app_commands.describe(confirmation="Type APPLY RANK to execute the signed placement")
        async def rank(interaction:discord.Interaction,manifest:discord.Attachment,approval:discord.Attachment,confirmation:str):
            await interaction.response.defer(ephemeral=True,thinking=True)
            try:
                actor,doc=await context(interaction,manifest)
                if confirmation!="APPLY RANK" or lock.locked():raise ValueError("Explicit execution required")
                ticket=await read_attachment(approval)
                ticket_actor(ticket,"rank_placement",review,actor)
                async with exclusive():
                    validate_recovery(env,review)
                    ledger=await asyncio.to_thread(existing_ledger,root)
                    if await confirm() is not True:raise ValueError("Exclusive rank ownership not verified")
                    catalogue=launch_catalogue()
                    transport=DiscordRankTransport(interaction.guild,bot.user.id,catalogue,load_primary,confirm)
                    await transport.preflight()
                    path=root/"clan_points"/"rank_migration.sqlite3"
                    if path.is_symlink() or Path(str(path)+".lock").is_symlink():
                        raise ValueError("Private rank journal required")
                    journal=RankMigration(path,catalogue,transport)
                    result=await apply_placement(journal,interaction.guild,review.policy,ticket=ticket,key=review.key,
                        load_plan=configured_plan_loader(ledger,doc,review.policy,load_rank))
                await send_json(interaction,result,"rank-result.json","Rank journal returned the attached result. No tenure date or membership access was changed.")
            except Exception:
                await failure(interaction)

        @group.command(name="journal",description="Inspect recorded tenure-role migration changes")
        async def journal_status(interaction:discord.Interaction):
            await interaction.response.defer(ephemeral=True,thinking=True)
            try:
                await _actor(interaction,COUNCIL_IDS)
                async with exclusive():
                    rows=await asyncio.to_thread(read_rank_journal,root/"clan_points"/"rank_migration.sqlite3")
                await send_json(interaction,{"rows":rows,"authorized_role_changes":0},"rank-journal.json",
                    "Private rank journal. Prepared or reversing entries need reconciliation. No roles changed.")
            except Exception:
                await failure(interaction)

        if env.get("CP_MIGRATION_RANK_ROLLBACK_ENABLED")=="true":
            @group.command(name="restore_rank",description="Restore one recorded original tenure rank")
            @app_commands.describe(member="Member in the reviewed private journal",
                expected_rank="Original rank from the journal",confirmation="Type RESTORE RANK to restore only that rank")
            async def restore_rank(interaction:discord.Interaction,member:discord.Member,change_id:str,
                                   expected_rank:str,confirmation:str):
                await interaction.response.defer(ephemeral=True,thinking=True)
                try:
                    _,actor=await _actor(interaction,COUNCIL_IDS)
                    if (confirmation!="RESTORE RANK" or lock.locked() or actor==member.id
                            or not re.fullmatch(r"[0-9a-f]{64}",change_id)):
                        raise ValueError("Explicit independent restoration required")
                    async with exclusive():
                        validate_recovery(env,review)
                        path=root/"clan_points"/"rank_migration.sqlite3"
                        if path.is_symlink() or not path.is_file() or Path(str(path)+".lock").is_symlink():
                            raise ValueError("Existing private rank journal required")
                        # Check recorded scope before opening a journal writer.
                        rows=await asyncio.to_thread(read_rank_journal,path)
                        expected=expected_rank.strip().lower()
                        match=[r for r in rows if r["change_id"]==change_id and r["discord_id"]==member.id
                               and r["from_rank"]==expected and r["policy_digest"]==digest(review.policy)]
                        if len(match)!=1 or await confirm() is not True:
                            raise ValueError("Recorded rank or exclusive rank ownership not verified")
                        catalogue=launch_catalogue()
                        transport=DiscordRankTransport(interaction.guild,bot.user.id,catalogue,load_primary,confirm)
                        await transport.preflight()
                        _,fresh_actor=await _actor(interaction,COUNCIL_IDS)
                        if fresh_actor!=actor:raise PermissionError("Council authorization changed")
                        validate_recovery(env,review)
                        journal=RankMigration(path,catalogue,transport)
                        result=await restore_recorded_rank(journal,change_id,actor=actor,member_id=member.id,
                            expected_rank=expected,policy=review.policy)
                    await send_json(interaction,result,"rank-restoration-result.json",
                        "Recorded original tenure rank restored. CP, tenure dates and membership access were not changed.")
                except Exception:
                    await failure(interaction)

    bot.tree.add_command(group,guild=discord.Object(id=GUILD_ID))
    return True
