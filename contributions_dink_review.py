"""Offline bridge from normalized Dink loot to the staff-review ledger.

No Discord commands, network requests, automatic awards or production startup.
Evidence is supplied by a trusted independent verifier, never by webhook claims.
"""
from dataclasses import dataclass
from datetime import datetime
import hashlib
from contributions_membership import MembershipSnapshot
from contributions_policy import normalize_rsn, positive_int, utc
from contributions_ranking_preview import Participant, load_draft, preview_drop
from contributions_review_ledger import ReviewLedger, identifier, text
from contributions_valuation import CatalogueEntry, Quote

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

def queue_draft_drop(ledger, observation, evidence, snapshot, entry, quote, *,
                     now, launch_at, category="drops"):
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
    if len(matches) != 1 or matches[0].get("quantity") != evidence.quantity:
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
    config = load_draft()
    preview = preview_drop(entry, quote, evidence.quantity, recipient_name, participants,
                           verified_party=True, config=config)
    if preview["status"] != "preview":
        return hold(preview["status"])
    if not preview["awards"]:
        return {"status": "below_minimum", "awards": {}}
    # Stable across transport and name changes; item ID separates distinct loot.
    key = "drop:" + hashlib.sha256(event_id.encode()).hexdigest() + ":" + str(entry.item_id)
    state = ledger.submit(key, recipient.discord_id, category, occurred, preview["awards"],
                          config["version"], proof)
    return {"status": state, "event_key": key, "awards": preview["awards"],
            "policy_version": config["version"]}
