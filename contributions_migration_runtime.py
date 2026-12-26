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
from contributions_final_placement import (configured_plan_loader,issue_placement,apply_placement,
    issue_placement_batch,apply_placement_batch,open_placement_batch)
from contributions_review_ledger import ReviewLedger,current_points_view_matches
from contributions_rank_migration import RankMigration
from contributions_discord_rank_transport import DiscordRankTransport,launch_catalogue,authority_loader
from novus_roles import COUNCIL_IDS
from contributions_volume_lease import ledger_lease,finish_thread
from contributions_recovery_bundle import configuration as recovery_configuration
from contributions_recovery_receipts import load_pair

WRITERS=("CP_REVIEW_RUNTIME_ENABLED","CP_DROP_PILOT_ENABLED","CP_PB_OBSERVATION_ENABLED",
         "CP_DINK_RETAINED_IMPORT_ENABLED","CP_LEDGER_INITIALIZE_ENABLED",
         "CP_DEPARTURE_SCHEMA_UPGRADE_ENABLED","CP_REJOIN_IMPORT_ENABLED",
         "CP_WEEKLY_OBSERVATION_ENABLED","CP_CA_OBSERVATION_ENABLED",
         "CP_DINK_OBSERVATION_IMPORT_ENABLED","CP_EVENT_NOTIFICATION_RECOVERY_ENABLED",
         "CP_MANUAL_ACHIEVEMENTS_ENABLED")

def validate_recovery(env,review,*,now=None):
    """Bind operator attestation to actual authenticated reciprocal recovery files."""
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
        if any(not isinstance(v,str) or not re.fullmatch(r"sha256:[0-9a-f]{64}",v)
               for v in refs) or refs[0]==refs[1]:
            raise ValueError("Distinct independent ciphertext hashes required")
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
        # The exchange must be stopped for maintenance, but the dedicated key
        # and token remain available solely to validate its immutable receipt.
        if env.get("NOVUS_RECOVERY_EXCHANGE_ENABLED")=="true":
            raise ValueError("Stop recovery exchange before execution")
        scope,_,key=recovery_configuration({**env,"NOVUS_RECOVERY_EXCHANGE_ENABLED":"true"})
        if scope!=review.fingerprint:
            raise ValueError("Recovery scope does not match reviewed manifest")
        pair=load_pair(Path("/data"),scope,key,now=now)
        if (pair["verified_at"]!=doc["verified_at"]
                or refs!=["sha256:"+pair[name]["sha256"] for name in ("apex","sync")]
                or pair["sync"]["role_snapshot_sha256"]!=h
                or any(not datetime.fromisoformat(review.cutoff)<=datetime.fromisoformat(pair[name]["created_at"])<=verified
                       for name in ("apex","sync"))):
            raise ValueError("Attestation does not match verified reciprocal recovery receipt")
    except (TypeError,KeyError,AttributeError,ValueError,OSError) as exc:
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
                # An older recovery process may still hold the volume during a
                # rolling restart, even though this process has writers disabled.
                with ledger_lease(root/"clan_points"):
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
                checkpoint=await finish_thread(capture_checkpoint,root,review.fingerprint)
                validate_recovery(env,review)
                ledger=await finish_thread(existing_ledger,root)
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
                    ledger=await finish_thread(existing_ledger,root)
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
                    ledger=await finish_thread(existing_ledger,root)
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
                    ledger=await finish_thread(existing_ledger,root)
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


        @group.command(name="sign_ranks",description="Sign up to ten explicitly reviewed placements")
        @app_commands.describe(preview="Private post-batch placement preview JSON",
            member_ids="Comma-separated Discord IDs from the reviewed preview (max 10)",
            confirmation="Type SIGN RANKS after reviewing each selected row")
        async def sign_ranks(interaction:discord.Interaction,manifest:discord.Attachment,
                             preview:discord.Attachment,member_ids:str,confirmation:str,
                             allow_lower_rank:bool=False,approve_prestige:bool=False):
            await interaction.response.defer(ephemeral=True,thinking=True)
            try:
                _,doc=await context(interaction,manifest)
                if confirmation!="SIGN RANKS" or lock.locked():
                    raise ValueError("Explicit signature required")
                if not re.fullmatch(r"[0-9]{1,20}(, *[0-9]{1,20}){0,9}",member_ids):
                    raise ValueError("Explicit member IDs required")
                ids=[int(v) for v in member_ids.split(",")]
                reviewed=await read_attachment(preview)
                batch_id=reviewed["batch_id"]
                if not re.fullmatch(r"[0-9a-f]{64}",batch_id):
                    raise ValueError("Invalid batch ID")
                async with exclusive():
                    ledger=await finish_thread(existing_ledger,root)
                    plan=await configured_plan_loader(ledger,doc,review.policy,load_rank)(batch_id)
                    ticket=await issue_placement_batch(interaction,reviewed,plan,ids,key=review.key,
                        allow_lower_rank=allow_lower_rank,approve_prestige=approve_prestige)
                await send_json(interaction,ticket,"rank-batch-approval.json",
                    "Signed the explicitly selected placements. No roles changed.")
            except Exception:
                await failure(interaction)

        @group.command(name="ranks",description="Execute up to ten exact signed placements")
        @app_commands.describe(confirmation="Type APPLY RANKS to execute the signed placements")
        async def ranks(interaction:discord.Interaction,manifest:discord.Attachment,
                        approval:discord.Attachment,confirmation:str):
            await interaction.response.defer(ephemeral=True,thinking=True)
            try:
                actor,doc=await context(interaction,manifest)
                if confirmation!="APPLY RANKS" or lock.locked():
                    raise ValueError("Explicit execution required")
                ticket=await read_attachment(approval)
                open_placement_batch(ticket,key=review.key,actor=actor)
                async with exclusive():
                    async def before_each():
                        validate_recovery(env,review)
                        if await confirm() is not True:
                            raise ValueError("Exclusive rank ownership not verified")
                    await before_each()
                    ledger=await finish_thread(existing_ledger,root)
                    catalogue=launch_catalogue()
                    transport=DiscordRankTransport(interaction.guild,bot.user.id,catalogue,load_primary,confirm)
                    await transport.preflight()
                    path=root/"clan_points"/"rank_migration.sqlite3"
                    if path.is_symlink() or Path(str(path)+".lock").is_symlink():
                        raise ValueError("Private rank journal required")
                    journal=RankMigration(path,catalogue,transport)
                    result=await apply_placement_batch(journal,interaction.guild,review.policy,ticket=ticket,
                        key=review.key,actor=actor,load_plan=configured_plan_loader(ledger,doc,review.policy,load_rank),
                        before_each=before_each)
                await send_json(interaction,result,"rank-batch-result.json",
                    "Rank batch "+result["status"]+". Check the attached per-member results and any interrupted journal before retrying.")
            except Exception:
                await failure(interaction)

    bot.tree.add_command(group,guild=discord.Object(id=GUILD_ID))
    return True
