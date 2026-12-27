"""Isolated Discord tenure-role migration journal and recovery rehearsal.

The transport is deliberately injected; no live Discord adapter or command is
registered. A future authenticated adapter must supply final approved placements,
a trusted pinned role catalogue and current membership/role observations. Never
derive executable rank changes directly from a provisional migration manifest.
"""
import asyncio
import fcntl
import os
import json
import sqlite3
import re
from pathlib import Path
from contextlib import closing
from contextlib import contextmanager,asynccontextmanager
from contributions_policy import GUILD_ID,positive_int
from contributions_migration_executor import digest,valid_object
from novus_roles import (COUNCIL_IDS,STAFF_IDS,MEMBER_ROLE_ID,TRIAL_MEMBER_ROLE_ID,
                         VERIFIED_ROLE_ID,CLAN_FRIEND_ROLE_ID,DIARY_RANK_IDS)

RANKS=("squire","duellist","inquisitor","expert","knight","paladin","templar","sovereign","ascendant")
PROTECTED={GUILD_ID,MEMBER_ROLE_ID,TRIAL_MEMBER_ROLE_ID,VERIFIED_ROLE_ID,CLAN_FRIEND_ROLE_ID,*DIARY_RANK_IDS,*COUNCIL_IDS,*STAFF_IDS}

def read_rank_journal(path):
    """Read retained journal rows without creating or modifying a database."""
    path=Path(path)
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError("Existing private rank journal required")
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
        db.row_factory=sqlite3.Row
        rows=db.execute("SELECT * FROM rank_migration_changes ORDER BY discord_id,change_id LIMIT 501").fetchall()
    if len(rows)>500:
        raise ValueError("Rank journal exceeds review bound")
    out=[]
    for row in rows:
        record=json.loads(row["record_json"])
        p=record["placement"]
        if (digest(record)!=row["change_id"] or p["discord_id"]!=row["discord_id"]
                or p["from_rank"] not in RANKS or p["to_rank"] not in RANKS
                or p["from_rank"]==p["to_rank"] or row["status"] not in
                ("prepared","applied","reversing","reversed")):
            raise ValueError("Rank journal record invalid")
        out.append({"change_id":row["change_id"],"discord_id":p["discord_id"],
                    "from_rank":p["from_rank"],"to_rank":p["to_rank"],"status":row["status"],
                    "policy_digest":record["approval"]["policy_digest"]})
    return out

async def restore_recorded_rank(journal,change_id,*,actor,member_id,expected_rank,policy):
    """Separate explicit recovery of the original tenure role only.

    A deterministic reference allows the same authenticated Council operator to
    retry a lost response without creating a conflicting reversal decision.
    The caller must freshly authenticate the actor and exclusive rank authority.
    """
    if (type(journal) is not RankMigration or not positive_int(actor)
            or not positive_int(member_id) or actor==member_id
            or not isinstance(change_id,str) or not re.fullmatch(r"[0-9a-f]{64}",change_id)):
        raise PermissionError("Independent scoped recovery required")
    rows=[r for r in read_rank_journal(journal.path) if r["change_id"]==change_id]
    if (len(rows)!=1 or rows[0]["discord_id"]!=member_id or rows[0]["from_rank"]!=expected_rank
            or rows[0]["policy_digest"]!=digest(policy)
            or policy.get("approved") is not True or policy.get("activation",{}).get("promote") is not True):
        raise ValueError("Recorded original rank or approved policy mismatch")
    decision={"change_id":change_id,"council_actor":actor,
              "approval_ref":f"rank-recovery:{change_id}:{actor}"}
    return await journal.reverse(change_id,reversal=decision,staff={actor},council={actor})

class RankMigration:
    def __init__(self,path,role_ids,transport):
        if (not isinstance(role_ids,dict) or set(role_ids)!=set(RANKS)
                or any(not positive_int(r) or r in PROTECTED for r in role_ids.values())
                or len(set(role_ids.values()))!=len(RANKS)):
            raise ValueError("Trusted unique tenure role catalogue required")
        self.path=str(path);self.roles=dict(role_ids);self.transport=transport
        self.rank_ids=set(role_ids.values())
        self.lock=asyncio.Lock()
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS rank_migration_changes (
                change_id TEXT PRIMARY KEY, discord_id INTEGER NOT NULL,
                record_json TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN
                ('prepared','applied','reversing','reversed')),
                reversal_ref TEXT)""")
            # Prevent two incomplete migrations to the same member from racing.
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS rank_migration_active
                ON rank_migration_changes(discord_id) WHERE status!='reversed'""")

    @contextmanager
    def _transaction(self):
        db=sqlite3.connect(self.path,timeout=15);db.row_factory=sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE");yield db;db.commit()
        except BaseException:
            db.rollback();raise
        finally:
            db.close()

    @asynccontextmanager
    async def _exclusive(self):
        # Shared-volume process lock survives awaits and is released on crash.
        # Refuse concurrent writers rather than racing an apply and reversal.
        async with self.lock:
            fd=os.open(self.path+".lock",os.O_CREAT|os.O_RDWR,0o600)
            try:
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                yield
            finally:
                os.close(fd)

    def _prepare(self,placement,approved_policy,approval,staff,council):
        valid_object(placement,("discord_id","primary_wom_id","from_rank","to_rank","final","holds"))
        valid_object(approval,("placement_digest","policy_digest","council_actor","approval_ref","allow_lower_rank"))
        if (approved_policy.get("approved") is not True or approved_policy.get("activation",{}).get("promote") is not True
                or str(approved_policy.get("version","")).startswith(("draft-","council-draft-"))
                or approval["policy_digest"]!=digest(approved_policy)
                or approval["placement_digest"]!=digest(placement)):
            raise ValueError("Exact final placement and approved promotion policy required")
        actor=approval["council_actor"]
        if not positive_int(actor) or actor not in council or actor not in staff:
            raise PermissionError("Current Council role required")
        if not isinstance(approval["approval_ref"],str) or not 1<=len(approval["approval_ref"])<=200:
            raise ValueError("Approval reference required")
        did,wid,old,new=(placement[k] for k in ("discord_id","primary_wom_id","from_rank","to_rank"))
        if (not positive_int(did) or not positive_int(wid) or old not in self.roles or new not in self.roles
                or old==new or placement["final"] is not True or placement["holds"]!=[]):
            raise ValueError("Only distinct, unheld final placements are executable")
        if RANKS.index(new)<RANKS.index(old):
            transition=approved_policy.get("transition",{})
            if (approval["allow_lower_rank"] is not True
                    or transition.get("grandfather") is not False
                    or transition.get("preserve_tenure") is not True
                    or transition.get("require_cp_all_membership_ranks") is not True):
                raise PermissionError("Lower rank requires explicit approval and CP requalification policy")
        if type(approval["allow_lower_rank"]) is not bool:
            raise ValueError("Explicit lower-rank decision required")
        record={"placement":placement,"approval":approval,"role_ids":self.roles}
        # Stable ID for this exact decision, role catalogue and member.
        return digest(record),json.dumps(record,sort_keys=True,separators=(",",":")),did,wid,self.roles[old],self.roles[new]

    async def _current(self,did,wid):
        # Transport authenticates current guild member & primary WOM identity.
        # Missing/trial/guest membership or ambiguous primary must fail closed.
        observed=await self.transport.observe(did)
        if (not isinstance(observed,dict) or observed.get("guild_id")!=GUILD_ID
                or observed.get("discord_id")!=did or observed.get("primary_wom_id")!=wid
                or observed.get("bot") is not False):
            raise ValueError("Member or primary account changed")
        ids=observed.get("role_ids")
        if not isinstance(ids,set) or any(not positive_int(r) for r in ids):
            raise ValueError("Unverified current Discord roles")
        if (not {MEMBER_ROLE_ID,VERIFIED_ROLE_ID}<=ids
                or ids&{TRIAL_MEMBER_ROLE_ID,CLAN_FRIEND_ROLE_ID}):
            raise ValueError("Full verified clan member required")
        return ids&self.rank_ids

    async def _transition(self,did,wid,source,target,reason):
        current=await self._current(did,wid)
        if current not in ({source},{source,target},{target}):
            raise ValueError("Unexpected tenure roles; hold for staff reconciliation")
        # Add target first. No full-role replacement, no membership/staff/skill
        # modifications, and no transient loss of all tenure roles.
        if target not in current:
            await self.transport.add(did,target,reason)
            current=await self._current(did,wid)
            if current!={source,target}:
                raise ValueError("Target role addition not independently confirmed")
        if source in current:
            await self.transport.remove(did,source,reason)
        if await self._current(did,wid)!={target}:
            raise ValueError("Final tenure role not independently confirmed")

    async def apply(self,placement,*,approved_policy,approval,staff,council):
        """One final placement, resumable if a role API call has unknown outcome.
        Approval and policy are trusted inputs from a future authenticated adapter.
        No production caller exists.
        """
        cid,raw,did,wid,old,new=self._prepare(placement,approved_policy,approval,staff,council)
        async with self._exclusive():
            with self._transaction() as db:
                row=db.execute("SELECT * FROM rank_migration_changes WHERE change_id=?",(cid,)).fetchone()
                if row and (row["record_json"]!=raw or row["status"] in ("reversing","reversed")):
                    raise ValueError("Conflicting or reversed placement")
                status=row["status"] if row else None
            if status=="applied":
                if await self._current(did,wid)!={new}:
                    raise ValueError("Applied role no longer matches; hold")
                return {"change_id":cid,"status":"already_applied"}
            if status is None:
                if await self._current(did,wid)!={old}:
                    raise ValueError("Original tenure rank changed")
                with self._transaction() as db:
                    db.execute("INSERT INTO rank_migration_changes VALUES (?,?,?,'prepared',NULL)",(cid,did,raw))
            await self._transition(did,wid,old,new,"Novus rank migration "+cid)
            with self._transaction() as db:
                if db.execute("UPDATE rank_migration_changes SET status='applied' WHERE change_id=? AND status='prepared'",(cid,)).rowcount!=1:
                    raise ValueError("Journal state changed")
            return {"change_id":cid,"status":"applied"}

    async def reverse(self,change_id,*,reversal,staff,council):
        """Separate authenticated approval required; restore only the old tenure
        rank. Unexpected external rank changes, membership loss or identity
        changes require human reconciliation rather than blind overwrite.
        """
        valid_object(reversal,("change_id","council_actor","approval_ref"))
        actor=reversal["council_actor"]
        if (not positive_int(actor) or actor not in council or actor not in staff
                or reversal["change_id"]!=change_id or not isinstance(reversal["approval_ref"],str)
                or not 1<=len(reversal["approval_ref"])<=200):
            raise PermissionError("Separate Council reversal approval required")
        ref=json.dumps(reversal,sort_keys=True,separators=(",",":"))
        async with self._exclusive():
            with self._transaction() as db:
                row=db.execute("SELECT * FROM rank_migration_changes WHERE change_id=?",(change_id,)).fetchone()
                if not row:
                    raise ValueError("Unknown rank change")
                record=json.loads(row["record_json"]);p=record["placement"]
                if digest(record)!=change_id or record["role_ids"]!=self.roles:
                    raise ValueError("Rank journal/catalogue mismatch")
                status=row["status"]
                if status in ("reversing","reversed") and row["reversal_ref"]!=ref:
                    raise ValueError("Conflicting reversal decision")
                if status not in ("reversing","reversed"):
                    db.execute("UPDATE rank_migration_changes SET status='reversing',reversal_ref=? WHERE change_id=?",(ref,change_id))
            did,wid=p["discord_id"],p["primary_wom_id"];old,new=self.roles[p["from_rank"]],self.roles[p["to_rank"]]
            if status=="reversed":
                if await self._current(did,wid)!={old}:
                    raise ValueError("Reversed role no longer matches")
                return {"change_id":change_id,"status":"already_reversed"}
            await self._transition(did,wid,new,old,"Novus rank reversal "+change_id)
            with self._transaction() as db:
                if db.execute("UPDATE rank_migration_changes SET status='reversed' WHERE change_id=? AND status='reversing'",(change_id,)).rowcount!=1:
                    raise ValueError("Journal state changed")
            return {"change_id":change_id,"status":"reversed"}
