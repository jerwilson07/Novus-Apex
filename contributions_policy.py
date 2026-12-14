"""Opt-in Novus Contributions primitives. No Discord listener is registered here."""
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import re

GUILD_ID = 1532817291048124466
DROPS_CHANNEL_ID = 1532827868155871342
ET = ZoneInfo("America/New_York")
CATEGORIES = frozenset(("drops", "pets", "cosmetics", "competitions", "progression", "events", "bingo"))

def positive_int(value):
    return type(value) is int and value > 0 and value <= 2**63 - 1

def utc(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timezone-aware timestamp required")
    return value.astimezone(timezone.utc)

def stamp(value):
    return utc(value).isoformat(timespec="microseconds")

def month_bounds(now):
    local = utc(now).astimezone(ET)
    start = datetime(local.year, local.month, 1, tzinfo=ET)
    year, month = (local.year+1, 1) if local.month == 12 else (local.year, local.month+1)
    return stamp(start), stamp(datetime(year, month, 1, tzinfo=ET))

def normalize_rsn(value):
    if not isinstance(value, str):
        raise ValueError("Invalid RSN")
    normalized = re.sub(r"[ _-]+", " ", value.strip()).casefold()
    if not re.fullmatch(r"[a-z0-9 ]{1,12}", normalized):
        raise ValueError("Invalid RSN")
    return normalized

@dataclass(frozen=True)
class DropEnvelope:
    guild_id: int
    channel_id: int
    webhook_id: int | None
    message_id: int
    created_at: datetime

    def trusted(self, allowed_webhooks, start_at):
        return (self.guild_id == GUILD_ID and self.channel_id == DROPS_CHANNEL_ID
                and positive_int(self.webhook_id) and self.webhook_id in allowed_webhooks
                and positive_int(self.message_id)
                and utc(self.created_at) >= utc(start_at))

@dataclass(frozen=True)
class DropCandidate:
    """Normalized result of a separately verified Dink parser; not raw user text."""
    rsn: str
    item_id: int
    quantity: int
    category: str
    event_key: str
    def __post_init__(self):
        normalize_rsn(self.rsn)
        if not positive_int(self.item_id) or not positive_int(self.quantity):
            raise ValueError("Invalid item or quantity")
        if self.category not in ("drops", "pets", "cosmetics"):
            raise ValueError("Unsupported drop category")
        if not isinstance(self.event_key, str) or not re.fullmatch(r"[a-zA-Z0-9:_-]{1,160}", self.event_key):
            raise ValueError("Stable source event identity required")

@dataclass(frozen=True)
class VerifiedIdentity:
    discord_id: int
    wom_id: int
    active_member: bool
    active_trial: bool = False

    def eligible(self):
        """Full-member identity only; legacy auto-award and promotion paths stay unchanged."""
        return (positive_int(self.discord_id) and positive_int(self.wom_id)
                and self.active_member is True and self.active_trial is False)

    def eligible_for_cp(self):
        """Preview/review eligibility only, with an explicitly exclusive membership state."""
        return (positive_int(self.discord_id) and positive_int(self.wom_id)
                and type(self.active_member) is bool and type(self.active_trial) is bool
                and self.active_member != self.active_trial)

@dataclass(frozen=True)
class Award:
    points: int
    policy_version: str
    def __post_init__(self):
        if not positive_int(self.points) or not isinstance(self.policy_version,str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", self.policy_version):
            raise ValueError("Invalid award")

class DisabledScoring:
    """Until Council approves a versioned scoring schedule, record no points."""
    def evaluate(self, candidate):
        return None
