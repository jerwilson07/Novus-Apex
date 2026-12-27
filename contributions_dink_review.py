"""Offline bridge from normalized Dink loot to the staff-review ledger.

No Discord commands, network requests, automatic awards or production startup.
Evidence is supplied by a trusted independent verifier, never by webhook claims.
"""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
from contributions_membership import MembershipSnapshot
from contributions_policy import normalize_rsn, positive_int, utc
from contributions_ranking_preview import Participant, load_draft, preview_drop
from contributions_review_ledger import ReviewLedger, identifier, text
from contributions_valuation import CatalogueEntry, Quote, quote_from_latest, WIKI_BASE
from contributions_catalogue_review import preview_catalogue_entry

def resolve_drop_entry(source_group,item_id,*,verified_encounter,encounter_name):
    # A held or mismatched catalogue entry must never fall back to another
    # draft conversion. This is the single item/encounter valuation authority.
    return preview_catalogue_entry(source_group,item_id,verified_encounter=verified_encounter,
                                   encounter_name=encounter_name)

@dataclass(frozen=True)
class VerifiedDropEvidence:
    # Canonical game-event identity must be shared across Dink and manual fallback.
    # Never derive it solely from a client hash, RSN, timestamp or KC.
    event_id: str
    recipient_wom_id: int
    source: str
    item_id: int
    quantity: int
    occurred_at: datetime
    # Independently established party: (name, WOM ID), or None for confirmed guest.
    party: tuple
    evidence_ref: str
    claimed_reward: bool
    membership_at_event_verified: bool

def canonical_drop_key(event_id,item_id):
    event_id=identifier(event_id,120,"canonical event")
    if not positive_int(item_id):
        raise ValueError("Invalid item")
    return "drop:"+hashlib.sha256(event_id.encode()).hexdigest()+":"+str(item_id)


def queue_draft_drop(ledger, observation, evidence, snapshot, entry, quote, *,
                     now, launch_at, category="drops", _catalogue_attestor=None, _catalogue_group=None, _before_submit=None, _deduction_quote=None):
    """Queue one verified item for offline staff review; never credit points."""
    if not isinstance(ledger, ReviewLedger):
        raise TypeError("Review ledger required")
    if not isinstance(evidence, VerifiedDropEvidence) or not isinstance(snapshot, MembershipSnapshot):
        raise TypeError("Trusted evidence and membership snapshot required")
    if not isinstance(entry, CatalogueEntry) or category not in ("drops", "pets", "cosmetics"):
        raise ValueError("Invalid catalogue or category")
    if not positive_int(now) or not positive_int(evidence.recipient_wom_id):
        raise ValueError("Invalid identity or time")
    if not positive_int(evidence.item_id) or not positive_int(evidence.quantity):
        raise ValueError("Invalid evidence item")
    event_id = identifier(evidence.event_id, 120, "canonical event")
    proof = text(evidence.evidence_ref, 500, "evidence reference")
    occurred = utc(evidence.occurred_at)
    if occurred.timestamp() > now:
        raise ValueError("Future event")
    if occurred < utc(launch_at):
        return {"status":"historical_excluded","awards":{}}
    def hold(reason):
        return {"status": "needs_review", "reason": reason, "awards": {}}
    if evidence.claimed_reward is not True or evidence.membership_at_event_verified is not True:
        return hold("claimed reward or historical eligibility unverified")
    if not isinstance(observation, dict) or observation.get("source") != evidence.source:
        return hold("source mismatch")
    if entry.item_id != evidence.item_id or entry.source != evidence.source:
        return hold("catalogue mismatch")
    items = observation.get("items")
    if not isinstance(items, list):
        return hold("missing items")
    matches = [row for row in items if isinstance(row, dict) and row.get("id") == evidence.item_id]
    if (len(matches) != 1 or not positive_int(matches[0].get("id"))
            or not positive_int(matches[0].get("quantity"))
            or matches[0]["quantity"] != evidence.quantity):
        return hold("item evidence mismatch")
    recipient = snapshot.identity(evidence.recipient_wom_id, now=now)
    if recipient is None or not recipient.eligible_for_cp():
        return hold("recipient unresolved")
    recipient_name = snapshot.account_names[evidence.recipient_wom_id]
    if normalize_rsn(observation.get("rsn")) != recipient_name:
        return hold("recipient name mismatch")
    if observation.get("party_status") == "conflicting":
        return hold("conflicting reported party")
    if not isinstance(evidence.party, tuple) or not 1 <= len(evidence.party) <= 100:
        return hold("missing verified party")
    participants = []
    seen_names = set()
    recipient_seen = False
    for row in evidence.party:
        if not isinstance(row, tuple) or len(row) != 2:
            raise ValueError("Invalid verified party row")
        name, wid = normalize_rsn(row[0]), row[1]
        if name in seen_names:
            return hold("duplicate party name")
        seen_names.add(name)
        if wid is None:
            # A known WOM roster name cannot be declared an external guest.
            if name in snapshot.account_names.values():
                return hold("roster identity cannot be assumed guest")
            participants.append(Participant(name, None, True))
        else:
            identity = snapshot.identity(wid, now=now)
            if identity is None or snapshot.account_names.get(wid) != name:
                return hold("party identity unresolved")
            participants.append(Participant(name, identity))
            recipient_seen |= wid == evidence.recipient_wom_id
    if not recipient_seen:
        return hold("recipient not in verified party")
    reported = observation.get("party")
    if reported is not None:
        if not isinstance(reported, list) or len(reported) != len(seen_names) or {normalize_rsn(n) for n in reported} != seen_names:
            return hold("reported party disagrees with proof")
    team_size = observation.get("reported_team_size")
    if team_size is not None and (not positive_int(team_size) or team_size != len(participants)):
        return hold("reported team size disagrees with proof")
    if entry.fixed_points is None:
        if not isinstance(quote, Quote) or not all(positive_int(t) and 0 <= now-t <= 86400
                                                 for t in (quote.high_time, quote.low_time)):
            return hold("valuation unavailable or stale")
        if entry.component_deduction_item_id is not None:
            if (not isinstance(_deduction_quote,Quote) or not all(positive_int(t) and 0 <= now-t <= 86400
                    for t in (_deduction_quote.high_time,_deduction_quote.low_time))):
                return hold("component deduction valuation unavailable or stale")
    config = load_draft()
    preview = preview_drop(entry, quote, evidence.quantity, recipient_name, participants,
                           verified_party=True, config=config,deduction_quote=_deduction_quote)
    if preview["status"] != "preview":
        return hold(preview["status"])
    if not preview["awards"]:
        return {"status": "below_minimum", "awards": {}}
    # Stable across transport and name changes; item ID separates distinct loot.
    key = canonical_drop_key(event_id,entry.item_id)
    record=None
    if _catalogue_attestor is not None:
        if _catalogue_attestor==recipient.discord_id or _catalogue_attestor in preview["awards"] or any(
                p.identity is not None and p.identity.discord_id==_catalogue_attestor for p in participants):
            return hold("independent source attestor required")
        if entry.fixed_points is not None or category!="drops":
            raise ValueError("Catalogue GP valuation required")
        record={"policy_version":config["version"],"policy_digest":hashlib.sha256(json.dumps(config,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest(),
                "evidence_ref":proof,"source_group":_catalogue_group,
                "source":evidence.source,"item_id":entry.item_id,"quantity":evidence.quantity,
                "minimum_gp":entry.minimum_gp,"component_conversion":(
                    {"completed_item_id":entry.completed_item_id,
                     "share_numerator":entry.component_share.numerator,
                     "share_denominator":entry.component_share.denominator,
                     "deduction_gp":entry.component_deduction_gp}
                    if entry.completed_item_id is not None else None),"quote":{"source":WIKI_BASE+"/latest","item_id":quote.item_id,
                "gp":quote.gp,"high_time":quote.high_time,"low_time":quote.low_time},
                "effective_gp":preview["effective_gp"],"team_size":preview["team_size"],
                "encounter_team_size":len(participants),
                "clan_party":[[p.rsn,p.identity.discord_id,p.identity.wom_id]
                              for p in sorted(participants,key=lambda p:p.rsn) if p.identity is not None],
                "point_pool":preview["point_pool"],"per_person_cap":preview["per_person_cap"],
                "party":[[p.rsn,p.identity.discord_id if p.identity else None,
                          p.identity.wom_id if p.identity else None] for p in sorted(participants,key=lambda p:p.rsn)],
                "awards":[list(row) for row in sorted(preview["awards"].items())]}
        if entry.component_deduction_item_id is not None:
            record["component_conversion"]["deduction_item_id"]=entry.component_deduction_item_id
            record["component_conversion"]["deduction_quote"]={"source":WIKI_BASE+"/latest",
                "item_id":_deduction_quote.item_id,"gp":_deduction_quote.gp,
                "high_time":_deduction_quote.high_time,"low_time":_deduction_quote.low_time}
    if _before_submit is not None:
        if record is None or not callable(_before_submit):
            raise ValueError("Independent catalogue attestation retention required")
        _before_submit(key,record)
    state = ledger.submit(key, recipient.discord_id, category, occurred, preview["awards"],
                          config["version"], proof,attestor_id=_catalogue_attestor,drop_valuation=record)
    return {"status": state, "event_key": key, "awards": preview["awards"],
            "policy_version": config["version"]}


def queue_catalogued_drop(ledger,observation,evidence,snapshot,*,source_group,verified_encounter,
                           attestor_id,staff_ids,latest_prices,now,launch_at,before_submit=None):
    """Trusted offline adapter: exact catalogue lookup, independent staff, Wiki quote.

    The caller authenticates the attestor and actual encounter. This function
    never interprets client-supplied values or staff flags as authentication.
    The legacy queue_draft_drop remains an offline primitive for tests and
    separately verified fixed rewards, not a live intake endpoint.
    """
    if not isinstance(evidence,VerifiedDropEvidence) or not isinstance(snapshot,MembershipSnapshot):
        raise TypeError("Verified drop and membership required")
    if not positive_int(attestor_id) or attestor_id not in staff_ids:
        return {"status":"needs_review","reason":"independent staff attestor required","awards":{}}
    if not positive_int(now):
        raise ValueError("Valid valuation clock required")
    if utc(evidence.occurred_at)<utc(launch_at):
        return {"status":"historical_excluded","awards":{}}
    resolved=resolve_drop_entry(source_group,evidence.item_id,
                                     verified_encounter=verified_encounter,encounter_name=evidence.source)
    if resolved["entry"] is None:
        return {"status":"needs_review","reason":resolved["status"],"awards":{}}
    entry=resolved["entry"]
    quote=quote_from_latest(latest_prices,entry.completed_item_id or entry.item_id,now)
    if quote is None:
        return {"status":"needs_review","reason":"valuation unavailable or stale","awards":{}}
    deduction_quote=None
    if entry.component_deduction_item_id is not None:
        deduction_quote=quote_from_latest(latest_prices,entry.component_deduction_item_id,now)
        if deduction_quote is None:
            return {"status":"needs_review","reason":"component deduction valuation unavailable or stale","awards":{}}
    return queue_draft_drop(ledger,observation,evidence,snapshot,resolved["entry"],quote,
                            now=now,launch_at=launch_at,_catalogue_attestor=attestor_id,
                            _catalogue_group=source_group,_before_submit=before_submit,_deduction_quote=deduction_quote)


async def queue_catalogued_drop_cached(ledger,observation,evidence,snapshot,*,price_cache,
                                        source_group,verified_encounter,attestor_id,staff_ids,
                                        launch_at,clock=None):
    """Optional service boundary using the shared Wiki cache.

    Trusted caller must authenticate the staff and encounter independently.
    Fetch once, then recheck membership and time through the canonical queue.
    No background tasks, card publication, or live points.
    """
    import asyncio
    import time
    from contributions_valuation import WikiPriceCache
    if not isinstance(price_cache,WikiPriceCache):
        raise TypeError("Shared Wiki price cache required")
    if not isinstance(evidence,VerifiedDropEvidence) or not isinstance(snapshot,MembershipSnapshot):
        raise TypeError("Verified drop and membership required")
    clock=time.time if clock is None else clock
    if not positive_int(attestor_id) or attestor_id not in staff_ids:
        return {"status":"needs_review","reason":"independent staff attestor required","awards":{}}
    if utc(evidence.occurred_at)<utc(launch_at):
        return {"status":"historical_excluded","awards":{}}
    resolved=resolve_drop_entry(source_group,evidence.item_id,
                                     verified_encounter=verified_encounter,encounter_name=evidence.source)
    if resolved["entry"] is None:
        return {"status":"needs_review","reason":resolved["status"],"awards":{}}
    prices=await price_cache.latest()
    if prices is None:
        return {"status":"needs_review","reason":"valuation unavailable or stale","awards":{}}
    return await asyncio.to_thread(queue_catalogued_drop,ledger,observation,evidence,snapshot,
        source_group=source_group,verified_encounter=verified_encounter,attestor_id=attestor_id,
        staff_ids=staff_ids,latest_prices=prices,now=int(clock()),launch_at=launch_at)

