"""Read-only GEOTW/standard scheduled-event adapter, not an attendance tracker."""
from dataclasses import dataclass
from datetime import datetime,timezone
import re
import discord
from contributions_policy import GUILD_ID, positive_int, utc
from contributions_membership import MembershipSnapshot, MAX_AGE_SECONDS
from contributions_community import VerifiedCommunityEvent, queue_community
from novus_roles import STAFF_IDS

@dataclass(frozen=True)
class StaffEventAttestation:
    """Supplied only by a trusted, authenticated staff evidence workflow.

    Roster IDs are stable WOM primary IDs confirmed to have actually attended.
    The source must retain proof of attendance and eligibility at event time.
    Interest, poll votes, signup lists and scheduled host alone are not proof.
    """
    event_id: int
    reviewer_id: int
    attended_wom_ids: tuple
    actual_host_wom_id: int | None
    evidence_ref: str
    membership_at_event_verified: bool

async def queue_scheduled_event(guild,ledger,snapshot,attestation,*,launch_at,raider_bot_id,now=None,retain_attestation=None):
    """Fetch the completed Discord event and stage reviewed CP proposals.

    No event mutation, user notification, attendance inference or live awards.
    """
    live_clock=now is None
    now=utc(now or datetime.now(timezone.utc))
    epoch=int(now.timestamp())
    if (guild.id!=GUILD_ID or not isinstance(snapshot,MembershipSnapshot)
            or not 0<=epoch-snapshot.generated_at<=MAX_AGE_SECONDS
            or not isinstance(attestation,StaffEventAttestation)
            or not all(positive_int(v) for v in (attestation.event_id,attestation.reviewer_id,raider_bot_id))):
        raise ValueError("Verified Novus event context required")
    if attestation.membership_at_event_verified is not True:
        return {"status":"needs_review","queued":[],"held":[]}
    ids=attestation.attended_wom_ids
    if (not isinstance(ids,tuple) or not ids or len(ids)>250
            or any(not positive_int(v) for v in ids) or len(set(ids))!=len(ids)
            or (attestation.actual_host_wom_id is not None and not positive_int(attestation.actual_host_wom_id))):
        raise ValueError("Invalid attested event roster")
    reviewer=await guild.fetch_member(attestation.reviewer_id)
    if reviewer.id!=attestation.reviewer_id or reviewer.bot or not any(r.id in STAFF_IDS for r in reviewer.roles):
        raise PermissionError("Current Novus staff attestation required")
    event=await guild.fetch_scheduled_event(attestation.event_id)
    if (event.id!=attestation.event_id or event.guild_id!=GUILD_ID or event.status!=discord.EventStatus.completed
            or event.end_time is None or utc(event.end_time)>now or utc(event.start_time)>=utc(event.end_time)):
        raise ValueError("Completed Novus scheduled event required")
    description=(event.description or "").splitlines()
    legacy_geotw=bool(description and re.fullmatch(r"GEOTW week \d{4}-\d{2}-\d{2}",description[0]))
    titled_geotw=event.name=="Group Event of the Week"
    geotw=legacy_geotw or titled_geotw
    # Raider's new display removes the machine-readable week line; its exact
    # title, activity heading, host and trusted creator still distinguish it.
    # A malformed reserved title must not fall through to ordinary event credit.
    valid_new=(titled_geotw and bool(description)
               and bool(re.fullmatch(r"(?:<a?:[A-Za-z0-9_]+:\d+> )?\*\*[^*\n]{1,100}\*\*",description[0]))
               and any(re.fullmatch(r"\*\*Host:\*\* <@!?\d{1,20}>",line) for line in description[1:]))
    if geotw and (event.creator_id!=raider_bot_id or event.location not in ("W346","OSRS | W346")
                  or not (valid_new or (legacy_geotw and event.name.startswith("Novus | ")))):
        raise ValueError("GEOTW marker does not match existing Raider workflow")
    if not geotw:
        # A standard event needs an authorized staff or trusted bot creator.
        if event.creator_id!=raider_bot_id:
            creator=await guild.fetch_member(event.creator_id)
            if creator.bot or not any(r.id in STAFF_IDS for r in creator.roles):
                raise PermissionError("Unverified event creator")
    if utc(event.end_time)<utc(launch_at):
        return {"status":"historical_excluded","queued":[],"held":[]}
    proof_ref=attestation.evidence_ref
    if retain_attestation is not None:
        # Archive the independently authenticated staff record before queuing
        # any proposals. The runtime intake always supplies this callback.
        proof_ref=await retain_attestation(event,attestation)
    # External event retrieval and proof retention can outlast a snapshot.
    # Recheck current staff authority after that I/O, before creating proposals.
    reviewer=await guild.fetch_member(attestation.reviewer_id)
    if reviewer.id!=attestation.reviewer_id or reviewer.bot or not any(r.id in STAFF_IDS for r in reviewer.roles):
        raise PermissionError("Staff authorization expired during intake")
    if live_clock:
        epoch=int(datetime.now(timezone.utc).timestamp())
    if not 0<=epoch-snapshot.generated_at<=MAX_AGE_SECONDS:
        raise ValueError("Membership expired during intake")
    roles=[(wid,"geotw_attendance" if geotw else "standard_event_attendance") for wid in ids]
    if attestation.actual_host_wom_id is not None:
        roles.append((attestation.actual_host_wom_id,"event_host"))
    queued,held,seen=[],[],set()
    # Current eligibility and historical attendance are separate. No staff
    # member can attest their own credit; a second reviewer must supply it.
    for wid,activity in roles:
        identity=snapshot.identity(wid,now=epoch)
        if identity is None or not identity.eligible_for_cp():
            held.append({"wom_id":wid,"reason":"unresolved membership"})
            continue
        did=identity.discord_id
        if did==reviewer.id:
            held.append({"wom_id":wid,"reason":"independent staff attestation required"})
            continue
        key=(did,activity)
        if key in seen:
            continue
        seen.add(key)
        result=queue_community(ledger,VerifiedCommunityEvent(
            f"discord-event:{event.id}",activity,wid,utc(event.end_time),
            proof_ref,True,True,attestor_id=reviewer.id),snapshot,now=epoch,launch_at=launch_at)
        queued.append(result)
    return {"status":"preview","queued":queued,"held":held}

