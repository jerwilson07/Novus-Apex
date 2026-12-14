"""Offline staff-review ledger for Clan Points.

No Discord listener, role mutation, external calls or production entrypoint.
The future adapter must supply authenticated, current staff/member identities,
verified source event keys, approved valuations and validated evidence refs.
This ledger is intentionally separate from the legacy auto-award draft.
"""
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from contributions_policy import CATEGORIES, positive_int, stamp

def text(value, limit, name):
    if not isinstance(value,str) or not value.strip() or len(value)>limit:
        raise ValueError(f"Invalid {name}")
    return value.strip()

def identifier(value, limit, name):
    value=text(value,limit,name)
    if not re.fullmatch(r"[A-Za-z0-9:._-]+",value):
        raise ValueError(f"Invalid {name}")
    return value

def allocation(awards):
    if not isinstance(awards,dict) or not 1<=len(awards)<=100:
        raise ValueError("Expected a verified recipient allocation")
    if any(not positive_int(k) or not positive_int(v) or v>1_000_000 for k,v in awards.items()):
        raise ValueError("Invalid recipient or points")
    return json.dumps(sorted(awards.items()),separators=(",",":"))

class ReviewLedger:
    def __init__(self,path):
        self.path=str(path)
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS reviewed_submissions (
                event_key TEXT PRIMARY KEY, submitter INTEGER NOT NULL,
                category TEXT NOT NULL, occurred_at TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('pending','correction','denied','approved','reversed')),
                revision INTEGER NOT NULL CHECK(revision>=1)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS reviewed_proposals (
                event_key TEXT NOT NULL REFERENCES reviewed_submissions(event_key),
                revision INTEGER NOT NULL, allocation TEXT NOT NULL,
                policy_version TEXT NOT NULL, evidence_ref TEXT NOT NULL,
                PRIMARY KEY(event_key,revision)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS reviewed_actions (
                event_key TEXT NOT NULL REFERENCES reviewed_submissions(event_key),
                action_id TEXT NOT NULL UNIQUE, revision INTEGER NOT NULL,
                action TEXT NOT NULL, actor INTEGER NOT NULL, reason TEXT NOT NULL,
                occurred_at TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS reviewed_points (
                event_key TEXT NOT NULL REFERENCES reviewed_submissions(event_key),
                discord_id INTEGER NOT NULL, category TEXT NOT NULL,
                direction INTEGER NOT NULL CHECK(direction IN (1,-1)),
                points INTEGER NOT NULL CHECK(points>0), revision INTEGER NOT NULL,
                occurred_at TEXT NOT NULL, policy_version TEXT NOT NULL,
                PRIMARY KEY(event_key,discord_id,direction)
            )""")

    @contextmanager
    def transaction(self):
        db=sqlite3.connect(self.path,timeout=15)
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def submit(self,event_key,submitter,category,occurred_at,awards,policy_version,evidence_ref):
        """A replay cannot replace the original proposal or award any points."""
        event_key=identifier(event_key,160,"event key")
        if not positive_int(submitter) or category not in CATEGORIES:
            raise ValueError("Invalid submission identity or category")
        proposal=(allocation(awards),identifier(policy_version,80,"policy version"),text(evidence_ref,500,"evidence reference"))
        at=stamp(occurred_at)
        with self.transaction() as db:
            old=db.execute("SELECT * FROM reviewed_submissions WHERE event_key=?",(event_key,)).fetchone()
            if old:
                prior=db.execute("SELECT allocation,policy_version,evidence_ref FROM reviewed_proposals WHERE event_key=? AND revision=1",(event_key,)).fetchone()
                if (old["submitter"],old["category"],old["occurred_at"])!=(submitter,category,at) or tuple(prior)!=proposal:
                    raise ValueError("Conflicting duplicate evidence")
                return old["state"]
            db.execute("INSERT INTO reviewed_submissions VALUES (?,?,?,?,'pending',1)",(event_key,submitter,category,at))
            db.execute("INSERT INTO reviewed_proposals VALUES (?,1,?,?,?)",(event_key,*proposal))
            return "pending"

    def correct(self,event_key,submitter,expected_revision,awards,policy_version,evidence_ref):
        """Retain every prior revision; only the original submitter may resubmit."""
        proposal=(allocation(awards),identifier(policy_version,80,"policy version"),text(evidence_ref,500,"evidence reference"))
        with self.transaction() as db:
            row=db.execute("SELECT * FROM reviewed_submissions WHERE event_key=?",(event_key,)).fetchone()
            if not row or row["state"]!="correction" or row["submitter"]!=submitter or row["revision"]!=expected_revision:
                raise ValueError("Stale or unauthorized correction")
            revision=expected_revision+1
            db.execute("INSERT INTO reviewed_proposals VALUES (?,?,?,?,?)",(event_key,revision,*proposal))
            db.execute("UPDATE reviewed_submissions SET state='pending',revision=? WHERE event_key=?",(revision,event_key))
            return revision

    def decide(self,event_key,action_id,actor,decision,expected_revision,*,staff_ids,active_recipient_ids,reason="",approved_policy_versions=()):
        """Atomic explicit staff decision. Authorization is supplied by a trusted adapter.
        No self-approval; no awarding under a draft/unapproved policy.
        """
        action_id=identifier(action_id,160,"action ID")
        if not positive_int(actor) or actor not in staff_ids:
            raise PermissionError("Staff authorization required")
        if decision not in ("approve","deny","correction","reverse"):
            raise ValueError("Unknown review decision")
        if decision!="approve":
            reason=text(reason,500,"review reason")
        elif reason:
            reason=text(reason,500,"review reason")
        now=stamp(datetime.now(timezone.utc))
        with self.transaction() as db:
            prior=db.execute("SELECT * FROM reviewed_actions WHERE action_id=?",(action_id,)).fetchone()
            if prior:
                if (prior["event_key"],prior["actor"],prior["action"],prior["revision"],prior["reason"])!=(event_key,actor,decision,expected_revision,reason):
                    raise ValueError("Conflicting action replay")
                return "duplicate"
            row=db.execute("SELECT * FROM reviewed_submissions WHERE event_key=?",(event_key,)).fetchone()
            if not row or row["revision"]!=expected_revision:
                raise ValueError("Unknown or stale review")
            proposal=db.execute("SELECT * FROM reviewed_proposals WHERE event_key=? AND revision=?",(event_key,expected_revision)).fetchone()
            awards=dict(json.loads(proposal["allocation"]))
            if actor==row["submitter"] or actor in awards:
                raise PermissionError("Reviewer cannot be submitter or recipient")
            if decision=="reverse":
                if row["state"]!="approved":
                    raise ValueError("Only an approved award can be reversed")
                original=db.execute("SELECT * FROM reviewed_points WHERE event_key=? AND direction=1",(event_key,)).fetchall()
                if not original:
                    raise ValueError("Missing original award")
                for entry in original:
                    db.execute("INSERT INTO reviewed_points VALUES (?,?,?,-1,?,?,?,?)",
                        (event_key,entry["discord_id"],entry["category"],entry["points"],entry["revision"],entry["occurred_at"],entry["policy_version"]))
                state="reversed"
            else:
                if row["state"]!="pending":
                    raise ValueError("Only pending submissions can be reviewed")
                state={"approve":"approved","deny":"denied","correction":"correction"}[decision]
                if decision=="approve":
                    if (proposal["policy_version"].startswith(("council-draft-", "draft-"))
                            or proposal["policy_version"] not in approved_policy_versions):
                        raise ValueError("Policy is not approved")
                    if not set(awards)<=set(active_recipient_ids):
                        raise ValueError("Recipient eligibility changed; request correction")
                    for recipient,points in awards.items():
                        db.execute("INSERT INTO reviewed_points VALUES (?,?,?,1,?,?,?,?)",
                            (event_key,recipient,row["category"],points,expected_revision,row["occurred_at"],proposal["policy_version"]))
            db.execute("INSERT INTO reviewed_actions VALUES (?,?,?,?,?,?,?)",
                (event_key,action_id,expected_revision,decision,actor,reason,now))
            db.execute("UPDATE reviewed_submissions SET state=? WHERE event_key=?",(state,event_key))
            return state

    def totals(self,discord_id):
        if not positive_int(discord_id):
            raise ValueError("Invalid recipient")
        with self.transaction() as db:
            rows=db.execute("SELECT category,SUM(direction*points) AS points FROM reviewed_points WHERE discord_id=? GROUP BY category",(discord_id,)).fetchall()
        categories={r["category"]:r["points"] for r in rows}
        return {"points":sum(categories.values()),"categories":categories}
