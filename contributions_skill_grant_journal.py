"""Durable, opt-in skill-role grant journal. Never registers a runtime or command.

A confirmed draft SkillReview is not a SkillGrantIntent. The future approved
policy adapter must supply a separately approved, digest-pinned intent and a
fresh revalidation of the exact evidence. This module never changes CP.
"""
import hashlib
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType

from contributions_policy import GUILD_ID, positive_int, utc
from contributions_skill_review import SKILL_ROLE_IDS, SKILL_FAMILIES, REVIEW_TTL, live_role_ids
from novus_roles import STAFF_IDS, MEMBER_ROLE_ID, VERIFIED_ROLE_ID, TRIAL_MEMBER_ROLE_ID, CLAN_FRIEND_ROLE_ID

OPEN=("reserved","dispatching","uncertain")


def _digest(raw):
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _hash(value):
    return isinstance(value,str) and re.fullmatch(r"[0-9a-f]{64}",value) is not None


def _version(value):
    return (isinstance(value,str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}",value) is not None
            and "draft" not in value.casefold())


@dataclass(frozen=True)
class SkillGrantIntent:
    """Internal, approved-policy adapter input, never reconstructed from a button."""
    action_id: int
    guild_id: int
    member_id: int
    reviewer_id: int
    rank: str
    policy_version: str
    policy_digest: str
    review_fingerprint: str
    issued_at: int
    primary_wom_id: int
    reviewed_cp: int
    required_cp: int
    completed_months: int
    required_months: int
    proof_ids: tuple

    def __post_init__(self):
        ids=(self.action_id,self.guild_id,self.member_id,self.reviewer_id,self.issued_at,self.primary_wom_id)
        if (not all(positive_int(value) for value in ids) or self.guild_id!=GUILD_ID
                or self.member_id==self.reviewer_id or self.rank not in SKILL_ROLE_IDS
                or not _version(self.policy_version) or not _hash(self.policy_digest)
                or not _hash(self.review_fingerprint)):
            raise ValueError("Invalid approved skill-grant identity or policy")
        counts=(self.reviewed_cp,self.required_cp,self.completed_months,self.required_months)
        if (any(type(v) is not int or v<0 or v>2**63-1 for v in counts)
                or self.required_cp<=0 or self.required_months<=0
                or self.reviewed_cp<self.required_cp or self.completed_months<self.required_months):
            raise ValueError("Verified CP and tenure gates required")
        expected={"challenger":4,"vanguard":7,"paragon":10,"master":1,"grandmaster":1}[self.rank]
        if (not isinstance(self.proof_ids,tuple) or len(self.proof_ids)!=expected
                or not all(positive_int(v) for v in self.proof_ids)
                or len(set(self.proof_ids))!=expected
                or (self.rank in SKILL_FAMILIES[1] and self.proof_ids!=(self.primary_wom_id,))):
            raise ValueError("Exact verified achievement proof required")

    @property
    def role_id(self):
        return SKILL_ROLE_IDS[self.rank]

    def serialize(self):
        return json.dumps(asdict(self),sort_keys=True,separators=(",",":"),allow_nan=False)


@dataclass(frozen=True)
class GrantRecord:
    intent: SkillGrantIntent
    state: str
    detail: str
    changed_at: int


class SkillGrantJournal:
    """One committed reservation before mutation; append-only state history."""
    def __init__(self,path,*,approved_policy_digests=None,approved_policy_documents=None):
        pins=dict(approved_policy_digests or {})
        documents=dict(approved_policy_documents or {})
        if (set(pins)!=set(documents) or any(not _version(k) or not _hash(v) for k,v in pins.items())):
            raise ValueError("Only separately approved non-draft policy documents and digests may be pinned")
        gates={}
        achievements={"challenger":"diary_4","vanguard":"diary_7","paragon":"diary_10",
                      "master":"master_ca","grandmaster":"grandmaster_ca"}
        for version,document in documents.items():
            canonical=json.dumps(document,sort_keys=True,separators=(",",":"),allow_nan=False)
            if (not isinstance(document,dict) or _digest(canonical)!=pins[version]
                    or document.get("version")!=version or document.get("approved") is not True
                    or not isinstance(document.get("activation"),dict)
                    or document["activation"].get("promote") is not True
                    or not isinstance(document.get("skill_gates"),list)):
                raise ValueError("Pinned approved skill policy is invalid")
            rows=document["skill_gates"]
            if len(rows)!=len(SKILL_ROLE_IDS) or any(not isinstance(g,dict) for g in rows):
                raise ValueError("All canonical skill gates required")
            if tuple(g.get("rank") for g in rows)!=tuple(SKILL_ROLE_IDS):
                raise ValueError("Canonical skill gate order required")
            by_rank={}
            for gate in rows:
                rank=gate["rank"]
                if (gate.get("achievement")!=achievements[rank] or not positive_int(gate.get("points"))
                        or not positive_int(gate.get("months"))):
                    raise ValueError("Approved skill gate is invalid")
                by_rank[rank]=(gate["points"],gate["months"])
            for family in SKILL_FAMILIES:
                if any(any(a>b for a,b in zip(by_rank[lo],by_rank[hi])) for lo,hi in zip(family,family[1:])):
                    raise ValueError("Approved skill gates must be monotonic within each family")
            gates[version]=MappingProxyType(by_rank)
        self.pins=MappingProxyType(pins)
        self.gates=MappingProxyType(gates)
        p=Path(path)
        if p.is_symlink() or not p.parent.is_dir():
            raise ValueError("Existing dedicated journal directory required")
        self.path=str(p)
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS skill_grant_intents(
                action_id INTEGER PRIMARY KEY,guild_id INTEGER NOT NULL,member_id INTEGER NOT NULL,
                rank TEXT NOT NULL,role_id INTEGER NOT NULL,intent_json TEXT NOT NULL,
                intent_digest TEXT NOT NULL,state TEXT NOT NULL,detail TEXT NOT NULL,
                changed_at INTEGER NOT NULL,
                CHECK(state IN ('reserved','dispatching','uncertain','confirmed_present','already_present','cancelled')))""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS skill_grants_one_open_member
                ON skill_grant_intents(guild_id,member_id)
                WHERE state IN ('reserved','dispatching','uncertain')""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS skill_grants_one_rank
                ON skill_grant_intents(guild_id,member_id,rank) WHERE state!='cancelled'""")
            db.execute("""CREATE TABLE IF NOT EXISTS skill_grant_events(
                id INTEGER PRIMARY KEY AUTOINCREMENT,action_id INTEGER NOT NULL,
                old_state TEXT,new_state TEXT NOT NULL,detail TEXT NOT NULL,observed_at INTEGER NOT NULL,
                FOREIGN KEY(action_id) REFERENCES skill_grant_intents(action_id))""")

    @contextmanager
    def transaction(self):
        db=sqlite3.connect(self.path,timeout=15)
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def require_policy(self,intent):
        if type(intent) is not SkillGrantIntent or self.pins.get(intent.policy_version)!=intent.policy_digest:
            raise PermissionError("A separately approved pinned skill policy is required")
        if self.gates[intent.policy_version][intent.rank]!=(intent.required_cp,intent.required_months):
            raise PermissionError("Grant intent does not match approved skill gate")

    @staticmethod
    def _record(row):
        if row is None:
            return None
        raw=row["intent_json"]
        if _digest(raw)!=row["intent_digest"]:
            raise ValueError("Skill grant journal integrity mismatch")
        doc=json.loads(raw)
        doc["proof_ids"]=tuple(doc["proof_ids"])
        intent=SkillGrantIntent(**doc)
        if ((intent.action_id,intent.guild_id,intent.member_id,intent.rank,intent.role_id)
                !=(row["action_id"],row["guild_id"],row["member_id"],row["rank"],row["role_id"])):
            raise ValueError("Skill grant journal identity mismatch")
        return GrantRecord(intent,row["state"],row["detail"],row["changed_at"])

    @staticmethod
    def _get(db,action_id):
        return db.execute("SELECT * FROM skill_grant_intents WHERE action_id=?",(action_id,)).fetchone()

    @staticmethod
    def _event(db,action_id,old,new,detail,now):
        db.execute("INSERT INTO skill_grant_events(action_id,old_state,new_state,detail,observed_at) VALUES (?,?,?,?,?)",
            (action_id,old,new,detail,now))

    def get(self,action_id):
        with self.transaction() as db:
            return self._record(self._get(db,action_id))

    def pending_recovery(self, *, after=0, limit=20):
        """Bounded keyset scan; reservations never get replayed or released."""
        if type(after) is not int or after<0 or type(limit) is not int or not 1<=limit<=100:
            raise ValueError("Invalid skill recovery scan")
        with self.transaction() as db:
            rows=db.execute("""SELECT * FROM skill_grant_intents
                WHERE guild_id=? AND state IN ('dispatching','uncertain') AND action_id>?
                ORDER BY action_id LIMIT ?""",(GUILD_ID,after,limit))
            return tuple(self._record(row) for row in rows)

    def member_records(self,guild_id,member_id):
        """Latest noncancelled grants, bounded by the unique rank index."""
        if guild_id!=GUILD_ID or not positive_int(member_id):
            raise ValueError("Invalid skill member record request")
        with self.transaction() as db:
            rows=db.execute("""SELECT * FROM skill_grant_intents WHERE guild_id=?
                AND member_id=? AND state!='cancelled' ORDER BY action_id""",(guild_id,member_id))
            return tuple(self._record(row) for row in rows)

    def open_summary(self):
        with self.transaction() as db:
            summary={state:0 for state in OPEN}
            for row in db.execute("""SELECT state,COUNT(*) AS count FROM skill_grant_intents
                WHERE guild_id=? AND state IN ('reserved','dispatching','uncertain') GROUP BY state""",(GUILD_ID,)):
                summary[row["state"]]=row["count"]
            return summary

    def history(self,action_id):
        with self.transaction() as db:
            self._record(self._get(db,action_id))
            return tuple(dict(row) for row in db.execute(
                "SELECT old_state,new_state,detail,observed_at FROM skill_grant_events WHERE action_id=? ORDER BY id",
                (action_id,)))

    def reserve(self,intent,*,now):
        """Return (created, record). A replay/conflict must never dispatch."""
        self.require_policy(intent)
        if not positive_int(now):
            raise ValueError("Invalid reservation time")
        raw=intent.serialize()
        with self.transaction() as db:
            prior=self._record(self._get(db,intent.action_id))
            if prior:
                if prior.intent!=intent:
                    raise ValueError("Conflicting skill-grant interaction replay")
                return False,prior
            if not 0<=now-intent.issued_at<=REVIEW_TTL:
                raise PermissionError("Expired approved skill review")
            existing=db.execute("""SELECT * FROM skill_grant_intents WHERE guild_id=? AND member_id=?
                AND (state IN ('reserved','dispatching','uncertain') OR (rank=? AND state!='cancelled'))
                ORDER BY CASE WHEN state IN ('reserved','dispatching','uncertain') THEN 0 ELSE 1 END LIMIT 1""",
                (intent.guild_id,intent.member_id,intent.rank)).fetchone()
            if existing:
                return False,self._record(existing)
            db.execute("INSERT INTO skill_grant_intents VALUES (?,?,?,?,?,?,?,?,?,?)",
                (intent.action_id,intent.guild_id,intent.member_id,intent.rank,intent.role_id,raw,_digest(raw),
                 "reserved","approved_review_reserved",now))
            self._event(db,intent.action_id,None,"reserved","approved_review_reserved",now)
            return True,self._record(self._get(db,intent.action_id))

    def _transition(self,action_id,expected,new,detail,*,now):
        if not positive_int(now):
            raise ValueError("Invalid transition time")
        with self.transaction() as db:
            old=self._record(self._get(db,action_id))
            if old is None:
                raise ValueError("Unknown skill grant")
            if old.state not in expected or old.changed_at>now:
                return False,old
            if old.state==new:
                return False,old
            db.execute("UPDATE skill_grant_intents SET state=?,detail=?,changed_at=? WHERE action_id=?",
                (new,detail,now,action_id))
            self._event(db,action_id,old.state,new,detail,now)
            return True,self._record(self._get(db,action_id))

    def claim_dispatch(self,action_id,*,now):
        record=self.get(action_id)
        if record is None:
            raise ValueError("Unknown grant reservation")
        self.require_policy(record.intent)
        if not 0<=now-record.intent.issued_at<=REVIEW_TTL:
            raise PermissionError("Approved skill review expired before dispatch")
        return self._transition(action_id,("reserved",),"dispatching","role_request_claimed",now=now)

    def cancel_reserved(self,action_id,*,now):
        return self._transition(action_id,("reserved",),"cancelled","eligibility_changed_before_request",now=now)

    def already_present(self,action_id,*,now):
        return self._transition(action_id,("reserved",),"already_present","observed_present_before_request",now=now)

    def observe(self,action_id,present,*,now):
        """Readback is not an attribution of who assigned the role."""
        if present is not None and type(present) is not bool:
            raise ValueError("Presence must be verified boolean or unknown")
        state="confirmed_present" if present is True else "uncertain"
        detail="role_observed_present" if present is True else "role_not_confirmed_after_request"
        return self._transition(action_id,("dispatching","uncertain"),state,detail,now=now)


class SkillGrantExecutor:
    """Staged executor; no production wiring and no implicit approved policy.

    The trusted approved-policy adapter must revalidate an intent using current
    Sync, ledger, proof and staff evidence. Draft confirmations are rejected by
    type and policy pin. A dispatched action can only be reconciled via readback.
    """
    def __init__(self,journal,revalidate,*,environ=None,clock=None):
        if not isinstance(journal,SkillGrantJournal) or not callable(revalidate):
            raise TypeError("Durable journal and trusted live revalidator required")
        self.journal,self.revalidate=journal,revalidate
        self.env=os.environ if environ is None else environ
        self.clock=clock or (lambda:datetime.now(timezone.utc))

    def _now(self):
        return int(utc(self.clock()).timestamp())

    def _enabled(self):
        return (self.env.get("CP_MEMBERSHIP_APPROVAL_ENABLED")=="true"
                and self.env.get("CP_SKILL_GRANTS_ENABLED")=="true")

    async def reconcile(self,guild,action_id):
        """No role writes or retries, including after timeout or restart."""
        record=self.journal.get(action_id)
        if record is None or getattr(guild,"id",None)!=record.intent.guild_id:
            raise ValueError("Unknown grant or guild mismatch")
        if record.state not in ("dispatching","uncertain"):
            return record
        present=None
        try:
            member=await guild.fetch_member(record.intent.member_id)
            roles=live_role_ids(member,guild.id,record.intent.member_id)
            present=record.intent.role_id in roles
        except Exception:
            pass
        return self.journal.observe(action_id,present,now=self._now())[1]

    async def execute(self,guild,intent,*,authorize_context=None):
        if not self._enabled() or getattr(guild,"id",None)!=GUILD_ID:
            raise PermissionError("Approved skill grant execution disabled")
        self.journal.require_policy(intent)
        if authorize_context is not None and (not callable(authorize_context) or await authorize_context() is not True):
            raise PermissionError("Original staff review context unavailable")
        created,record=self.journal.reserve(intent,now=self._now())
        if not created:
            return record
        try:
            fresh=await self.revalidate(guild,intent)
            if type(fresh) is not SkillGrantIntent or fresh!=intent or not self._enabled():
                raise PermissionError("Approved skill eligibility changed")
            self.journal.require_policy(fresh)
            reviewer=await guild.fetch_member(intent.reviewer_id)
            member=await guild.fetch_member(intent.member_id)
            staff_roles=live_role_ids(reviewer,guild.id,intent.reviewer_id)
            roles=live_role_ids(member,guild.id,intent.member_id)
            if (not staff_roles & STAFF_IDS or not {MEMBER_ROLE_ID,VERIFIED_ROLE_ID}<=roles
                    or roles & {TRIAL_MEMBER_ROLE_ID,CLAN_FRIEND_ROLE_ID} or not self._enabled()):
                raise PermissionError("Live authorization changed")
            if intent.role_id in roles:
                return self.journal.already_present(intent.action_id,now=self._now())[1]
            family=next(f for f in SKILL_FAMILIES if intent.rank in f)
            if any(SKILL_ROLE_IDS[r] in roles for r in family[family.index(intent.rank)+1:]):
                raise PermissionError("Higher skill rank already held")
            role=guild.get_role(intent.role_id)
            me=guild.me
            if (role is None or role.id!=intent.role_id or getattr(role,"managed",True) or not role.is_assignable()
                    or me is None or not me.guild_permissions.manage_roles or member.id==guild.owner_id
                    or member.top_role>=me.top_role):
                raise PermissionError("Role assignment unavailable")
            if authorize_context is not None and await authorize_context() is not True:
                raise PermissionError("Original staff review context changed")
            if not self._enabled():
                raise PermissionError("Approved skill grant execution disabled")
            claimed,record=self.journal.claim_dispatch(intent.action_id,now=self._now())
            if not claimed:
                return record
        except Exception:
            return self.journal.cancel_reserved(intent.action_id,now=self._now())[1]
        # Durable dispatch claim exists before Discord IO. A crash, cancellation
        # or HTTP failure after this point must NOT send a second role request.
        try:
            await member.add_roles(role,reason=f"Novus approved skill review {intent.action_id}",atomic=True)
        except Exception:
            pass
        return await self.reconcile(guild,intent.action_id)
