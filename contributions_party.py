"""Dry-run party allocation. No live membership queries, writes or points.

The snapshot must come from an independently authenticated Novus Sync adapter,
never from Dink. A verified party is a caller-attested evidence contract, not
a property inferred from a reported list or account hash.
"""
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction

from contributions_policy import normalize_rsn, positive_int, utc


@dataclass(frozen=True)
class RosterAccount:
    wom_id: int
    rsn: str


@dataclass(frozen=True)
class AccountLink:
    wom_id: int
    discord_id: int
    primary: bool


@dataclass(frozen=True)
class MembershipSnapshot:
    captured_at: datetime
    complete: bool
    roster: tuple[RosterAccount, ...]
    links: tuple[AccountLink, ...]
    active_discord_ids: frozenset[int]
    ineligible_wom_ids: frozenset[int] = frozenset()


@dataclass(frozen=True)
class Share:
    discord_id: int
    rsn: str
    gp: Fraction


@dataclass(frozen=True)
class Allocation:
    status: str
    party_size: int = 0
    per_account_gp: Fraction = Fraction(0)
    shares: tuple[Share, ...] = ()
    uncredited_gp: Fraction = Fraction(0)


def preview_allocation(evidence, total_gp, snapshot, now, *,
                       party_verified=False, max_age_seconds=900):
    """Use an exact rational equal share; do not infer an actual GP split.

    All party accounts count in denominator, including guests. A Discord owner
    receives at most one share even if multiple registered accounts appear.
    Any unresolved active roster identity holds the preview for review.
    Unverified or stale inputs never become awards.
    """
    if not positive_int(total_gp) or not positive_int(max_age_seconds):
        raise ValueError("Positive integer GP and snapshot TTL required")
    if not isinstance(evidence, dict) or not isinstance(snapshot, MembershipSnapshot):
        return Allocation("unavailable")
    if party_verified is not True or evidence.get("party_status") != "reported":
        return Allocation("party_unverified")
    if snapshot.complete is not True:
        return Allocation("membership_unavailable")
    try:
        age = (utc(now) - utc(snapshot.captured_at)).total_seconds()
        if not 0 <= age <= max_age_seconds:
            return Allocation("membership_stale")
        raw = evidence.get("party")
        if not isinstance(raw, (tuple, list)) or not 1 <= len(raw) <= 100:
            return Allocation("party_unverified")
        party = tuple(normalize_rsn(name) for name in raw)
        reporter = normalize_rsn(evidence.get("rsn"))
        if len(set(party)) != len(party) or reporter not in party:
            return Allocation("party_conflict")
        by_name, by_wom, owners, primaries = {}, {}, {}, {}
        for row in snapshot.roster:
            name = normalize_rsn(row.rsn)
            if not positive_int(row.wom_id) or name in by_name or row.wom_id in by_wom:
                return Allocation("membership_conflict")
            by_name[name] = row.wom_id
            by_wom[row.wom_id] = name
        for link in snapshot.links:
            if not positive_int(link.wom_id) or not positive_int(link.discord_id) or type(link.primary) is not bool:
                return Allocation("membership_conflict")
            if link.wom_id in owners:
                return Allocation("membership_conflict")
            owners[link.wom_id] = link.discord_id
            if link.primary:
                if link.discord_id in primaries:
                    return Allocation("membership_conflict")
                primaries[link.discord_id] = link.wom_id
        if (any(not positive_int(mid) for mid in snapshot.active_discord_ids)
                or any(not positive_int(wid) or wid not in by_wom or wid in owners for wid in snapshot.ineligible_wom_ids)):
            return Allocation("membership_conflict")
    except (AttributeError, TypeError, ValueError):
        return Allocation("membership_conflict")
    def resolve(name):
        wom_id = by_name.get(name)
        if wom_id is None:
            return None
        if wom_id in snapshot.ineligible_wom_ids:
            return None
        owner = owners.get(wom_id)
        if owner is None:
            raise LookupError("Unlinked roster account")
        if owner not in snapshot.active_discord_ids or primaries.get(owner) not in by_wom:
            return None
        return owner
    try:
        if resolve(reporter) is None:
            return Allocation("reporter_ineligible")
        per_account = Fraction(total_gp, len(party))
        credited = {}
        # Stable ordering: reporter first, then normalized RSN.
        for name in sorted(party, key=lambda n: (n != reporter, n)):
            owner = resolve(name)
            if owner is not None and owner not in credited:
                credited[owner] = Share(owner, name, per_account)
    except LookupError:
        return Allocation("membership_unresolved")
    return Allocation("preview", len(party), per_account, tuple(credited.values()),
                      Fraction(total_gp) - per_account * len(credited))
