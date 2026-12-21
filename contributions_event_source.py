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



async def queue_retained_geotw(guild,ledger,snapshot,receipts,*,historical_primaries,
                               launch_at,raider_bot_id,archive_receipt,now=None):
    """Bridge one complete, authenticated Raider receipt set to review proposals.

    The trusted caller must obtain all retained attestations for the event and
    independently establish the Discord-to-primary WOM links at event time.
    A current roster alone is not historical evidence. This is not an endpoint
    or authentication mechanism: never call with member-supplied documents.
    """
    import hashlib
    import json

    if not isinstance(receipts,(list,tuple)) or len(receipts)!=1:
        raise ValueError("Missing or conflicting Raider attendance records")
    receipt=receipts[0]
    if not isinstance(receipt,dict) or set(receipt)!={"record_json","digest","media_type","proof"}:
        raise ValueError("Invalid Raider receipt")
    raw,digest,media,proof=(receipt[k] for k in ("record_json","digest","media_type","proof"))
    if (not isinstance(raw,str) or len(raw)>16000 or not isinstance(digest,str)
            or hashlib.sha256(raw.encode()).hexdigest()!=digest
            or not isinstance(proof,bytes) or not 1<=len(proof)<=8*1024*1024):
        raise ValueError("Raider receipt integrity mismatch")
    record=json.loads(raw)
    keys={"guild_id","event_id","event_start","event_end","activity","reviewer_id",
          "attendee_discord_ids","actual_host_discord_id","proof_sha256"}
    if (not isinstance(record,dict) or set(record)!=keys
            or json.dumps(record,sort_keys=True,separators=(",",":"),allow_nan=False)!=raw
            or record["guild_id"]!=GUILD_ID
            or not positive_int(record["event_id"]) or not positive_int(record["reviewer_id"])
            or hashlib.sha256(proof).hexdigest()!=record["proof_sha256"]):
        raise ValueError("Invalid canonical Raider record")
    signatures={"image/png":proof.startswith(b"\\x89PNG\\r\\n\\x1a\\n"),
                "image/jpeg":proof.startswith(b"\\xff\\xd8\\xff"),
                "image/webp":proof[:4]==b"RIFF" and proof[8:12]==b"WEBP"}
    if not isinstance(media,str) or not signatures.get(media,False):
        raise ValueError("Invalid retained screenshot")
    ids,host,reviewer=(record[k] for k in ("attendee_discord_ids","actual_host_discord_id","reviewer_id"))
    if (not isinstance(ids,list) or not 1<=len(ids)<=50 or any(not positive_int(d) for d in ids)
            or ids!=sorted(set(ids)) or reviewer in ids
            or (host is not None and (not positive_int(host) or host not in ids))):
        raise ValueError("Invalid or non-independent Raider roster")
    if (not isinstance(snapshot,MembershipSnapshot) or not isinstance(historical_primaries,dict)
            or set(historical_primaries)!=set(ids)
            or any(not positive_int(d) or not positive_int(w) or snapshot.primary_wom_ids.get(d)!=w
                   for d,w in historical_primaries.items())
            or len(set(historical_primaries.values()))!=len(ids)):
        raise ValueError("Current and historical primary evidence must agree")
    activity=record["activity"]
    if not isinstance(activity,str) or not 1<=len(activity)<=100 or not callable(archive_receipt):
        raise ValueError("Invalid retained event context")
    attestation=StaffEventAttestation(record["event_id"],reviewer,
        tuple(historical_primaries[d] for d in ids),
        historical_primaries[host] if host is not None else None,
        f"raider-attendance:{digest}",True)

    async def retain(event,_attestation):
        lines=(event.description or "").splitlines()
        # The release layout must match the immutable Raider binding. Hold
        # legacy or edited events for staff reconciliation rather than guessing.
        heading=re.fullmatch(r"(?:<a?:[A-Za-z0-9_]+:\\d+> )?\\*\\*([^*\\n]+)\\*\\*",lines[0]) if lines else None
        if (event.name!="Group Event of the Week" or event.creator_id!=raider_bot_id
                or not heading or heading[1]!=activity
                or event.start_time.isoformat()!=record["event_start"]
                or event.end_time.isoformat()!=record["event_end"]):
            raise ValueError("Raider event binding changed")
        ref=await archive_receipt(event,receipt)
        if not isinstance(ref,str) or not ref.strip():
            raise ValueError("Durable receipt archive required")
        return ref
    return await queue_scheduled_event(guild,ledger,snapshot,attestation,launch_at=launch_at,
        raider_bot_id=raider_bot_id,now=now,retain_attestation=retain)
