"""Offline staff-review ledger for Clan Points.

No Discord listener, role mutation, external calls or production entrypoint.
The future adapter must supply authenticated, current staff/member identities,
verified source event keys, approved valuations and validated evidence refs.
This ledger is intentionally separate from the legacy auto-award draft.
"""
import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from contributions_policy import CATEGORIES, DROPS_CHANNEL_ID, positive_int, stamp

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
            db.execute("""CREATE TABLE IF NOT EXISTS reviewed_source_attestors (
                event_key TEXT PRIMARY KEY REFERENCES reviewed_submissions(event_key),
                attestor_id INTEGER NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS reviewed_drop_valuations (
                event_key TEXT PRIMARY KEY REFERENCES reviewed_submissions(event_key),
                digest TEXT NOT NULL, record_json TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS reviewed_actions (
                event_key TEXT NOT NULL REFERENCES reviewed_submissions(event_key),
                action_id TEXT NOT NULL UNIQUE, revision INTEGER NOT NULL,
                action TEXT NOT NULL, actor INTEGER NOT NULL, reason TEXT NOT NULL,
                occurred_at TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS reviewed_event_notifications (
                action_id TEXT PRIMARY KEY REFERENCES reviewed_actions(action_id),
                state TEXT NOT NULL CHECK(state IN ('pending','sending','sent','failed','unknown'))
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS reviewed_points (
                event_key TEXT NOT NULL REFERENCES reviewed_submissions(event_key),
                discord_id INTEGER NOT NULL, category TEXT NOT NULL,
                direction INTEGER NOT NULL CHECK(direction IN (1,-1)),
                points INTEGER NOT NULL CHECK(points>0), revision INTEGER NOT NULL,
                occurred_at TEXT NOT NULL, policy_version TEXT NOT NULL,
                PRIMARY KEY(event_key,discord_id,direction)
            )""")

            db.execute("""CREATE TABLE IF NOT EXISTS reviewed_unlock_acquisitions (
                event_key TEXT PRIMARY KEY REFERENCES reviewed_submissions(event_key),
                revision INTEGER NOT NULL, acquired_at TEXT NOT NULL,
                evidence_ref TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS reviewed_message_bindings (
                event_key TEXT NOT NULL REFERENCES reviewed_submissions(event_key),
                revision INTEGER NOT NULL, channel_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL UNIQUE, bot_id INTEGER NOT NULL,
                original_embed TEXT NOT NULL, archive_ref TEXT NOT NULL,
                PRIMARY KEY(event_key,revision)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS reviewed_delivery (
                action_id TEXT PRIMARY KEY REFERENCES reviewed_actions(action_id),
                event_key TEXT NOT NULL, revision INTEGER NOT NULL,
                kind TEXT NOT NULL CHECK(kind IN ('approve','deny')),
                reviewer_name TEXT NOT NULL,
                dm_state TEXT NOT NULL DEFAULT 'not_required',
                card_state TEXT NOT NULL DEFAULT 'pending',
                FOREIGN KEY(event_key,revision) REFERENCES reviewed_message_bindings(event_key,revision)
            )""")

            db.execute("""CREATE TABLE IF NOT EXISTS reviewed_card_values (
                event_key TEXT NOT NULL, revision INTEGER NOT NULL,
                drop_value_gp INTEGER, fixed_reward INTEGER NOT NULL CHECK(fixed_reward IN (0,1)),
                PRIMARY KEY(event_key,revision),
                FOREIGN KEY(event_key,revision) REFERENCES reviewed_message_bindings(event_key,revision)
            )""")

    def bind_message(self,event_key,revision,*,channel_id,message_id,bot_id,original_embed,archive_ref,
                     drop_value_gp=None,fixed_reward=False):
        """Persist the exact bot-owned card and an independently retained evidence reference.

        The caller must verify bot ownership and archive durability before binding.
        No Discord calls occur here. Never replace an existing binding.
        """
        if (channel_id!=DROPS_CHANNEL_ID or not all(positive_int(v) for v in
                                                    (revision,message_id,bot_id))):
            raise ValueError("Invalid drop card identity")
        if not isinstance(original_embed,dict):
            raise ValueError("Original embed required")
        raw=json.dumps(original_embed,sort_keys=True,separators=(",",":"),allow_nan=False)
        if len(raw)>64000:
            raise ValueError("Original embed too large")
        archive_ref=text(archive_ref,500,"durable evidence archive")
        if type(fixed_reward) is not bool or (drop_value_gp is not None and
                (not positive_int(drop_value_gp) or fixed_reward)):
            raise ValueError("Invalid immutable card valuation")
        card_value=(drop_value_gp,int(fixed_reward))
        values=(event_key,revision,channel_id,message_id,bot_id,raw,archive_ref)
        with self.transaction() as db:
            row=db.execute("SELECT state,revision FROM reviewed_submissions WHERE event_key=?",(event_key,)).fetchone()
            if not row or row["state"]!="pending" or row["revision"]!=revision:
                raise ValueError("Unknown or stale pending submission")
            retained=db.execute("SELECT digest,record_json FROM reviewed_drop_valuations WHERE event_key=?",(event_key,)).fetchone()
            if retained:
                if hashlib.sha256(retained[1].encode()).hexdigest()!=retained[0] or card_value!=(json.loads(retained[1])["effective_gp"],0):
                    raise ValueError("Card valuation differs from retained drop evidence")
            old=db.execute("SELECT * FROM reviewed_message_bindings WHERE event_key=? AND revision=?",(event_key,revision)).fetchone()
            if old:
                prior_value=db.execute("SELECT drop_value_gp,fixed_reward FROM reviewed_card_values WHERE event_key=? AND revision=?",(event_key,revision)).fetchone()
                if tuple(old)!=values or (tuple(prior_value) if prior_value else (None,0))!=card_value:
                    raise ValueError("Conflicting message binding")
                return
            if db.execute("SELECT 1 FROM reviewed_message_bindings WHERE message_id=?",(message_id,)).fetchone():
                raise ValueError("Message already bound")
            db.execute("INSERT INTO reviewed_message_bindings VALUES (?,?,?,?,?,?,?)",values)
            db.execute("INSERT INTO reviewed_card_values VALUES (?,?,?,?)",(event_key,revision,*card_value))

    def pending_cards(self, *, after=0, limit=100):
        """Page current bound pending revisions for persistent view registration."""
        if type(after) is not int or after<0 or type(limit) is not int or not 1<=limit<=500:
            raise ValueError("Invalid pending page")
        with self.transaction() as db:
            rows=db.execute("""SELECT b.event_key,b.revision,b.channel_id,b.message_id,b.bot_id,b.archive_ref
                FROM reviewed_message_bindings b JOIN reviewed_submissions s
                ON s.event_key=b.event_key AND s.revision=b.revision
                WHERE s.state='pending' AND b.message_id>?
                ORDER BY b.message_id LIMIT ?""",(after,limit)).fetchall()
            return [dict(row) for row in rows]

    def pending_card(self, message_id):
        """Read only the current revision; stale and terminal cards cannot be reviewed."""
        if not positive_int(message_id):
            raise ValueError("Invalid message ID")
        with self.transaction() as db:
            row=db.execute("""SELECT b.event_key,b.revision,b.channel_id,b.message_id,b.bot_id,b.archive_ref,
                b.original_embed,s.submitter,p.allocation,p.policy_version,
                v.drop_value_gp,COALESCE(v.fixed_reward,0) AS fixed_reward
                FROM reviewed_message_bindings b JOIN reviewed_submissions s
                ON s.event_key=b.event_key AND s.revision=b.revision
                JOIN reviewed_proposals p ON p.event_key=b.event_key AND p.revision=b.revision
                LEFT JOIN reviewed_card_values v ON v.event_key=b.event_key AND v.revision=b.revision
                WHERE b.message_id=? AND s.state='pending'""",(message_id,)).fetchone()
            if row is None:
                return None
            result=dict(row)
            result["allocation"]=dict(json.loads(result["allocation"]))
            result["original_embed"]=json.loads(result["original_embed"])
            result["fixed_reward"]=bool(result["fixed_reward"])
            return result

    def delivery(self,action_id):
        """Return committed delivery work, including private denial reason."""
        with self.transaction() as db:
            row=db.execute("""SELECT d.*,b.channel_id,b.message_id,b.bot_id,b.original_embed,
                b.archive_ref,a.actor,a.reason,a.occurred_at,s.submitter,s.state,p.allocation,
                v.drop_value_gp,COALESCE(v.fixed_reward,0) AS fixed_reward
                FROM reviewed_delivery d JOIN reviewed_message_bindings b
                ON b.event_key=d.event_key AND b.revision=d.revision
                JOIN reviewed_actions a ON a.action_id=d.action_id
                JOIN reviewed_submissions s ON s.event_key=d.event_key
                JOIN reviewed_proposals p ON p.event_key=d.event_key AND p.revision=d.revision
                LEFT JOIN reviewed_card_values v ON v.event_key=d.event_key AND v.revision=d.revision
                WHERE d.action_id=?""",(action_id,)).fetchone()
            if not row:
                return None
            result=dict(row)
            result["fixed_reward"]=bool(result["fixed_reward"])
            result["original_embed"]=json.loads(result["original_embed"])
            result["allocation"]=dict(json.loads(result["allocation"]))
            return result

    def unfinished_deliveries(self, *, after=None, limit=100):
        """Read a bounded, ordered recovery page without sending or editing anything.

        A runtime worker must reconcile sending/unknown DMs without blind replay.
        Failed private DMs remain visible for staff follow-up even after card removal.
        Use the last returned action_id as the next page cursor.
        """
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("Invalid recovery page size")
        cursor = "" if after is None else identifier(after,160,"recovery cursor")
        with self.transaction() as db:
            rows=db.execute("""SELECT action_id,event_key,revision,kind,dm_state,card_state
                FROM reviewed_delivery WHERE action_id > ?
                AND (card_state != 'done' OR dm_state IN ('pending','sending','unknown','failed'))
                ORDER BY action_id LIMIT ?""",(cursor,limit)).fetchall()
            return [dict(row) for row in rows]

    def record_delivery(self,action_id,step,expected,new):
        """Compare-and-set durable delivery receipts. An ambiguous DM is not retried blindly."""
        transitions={
            "dm_state":{("pending","sending"),("sending","sent"),("sending","failed"),
                        ("sending","unknown"),("unknown","sent"),("unknown","failed")},
            "card_state":{("pending","done"),("pending","failed"),("failed","done")},
        }
        if step not in transitions or (expected,new) not in transitions[step]:
            raise ValueError("Invalid delivery transition")
        with self.transaction() as db:
            row=db.execute("SELECT * FROM reviewed_delivery WHERE action_id=?",(action_id,)).fetchone()
            if not row or row[step]!=expected:
                return False
            if step=="dm_state" and row["kind"]!="deny":
                raise ValueError("No DM for approval")
            if step=="card_state" and row["kind"]=="deny" and row["dm_state"] not in ("sent","failed","unknown"):
                raise ValueError("Record private DM outcome before removing denied card")
            db.execute(f"UPDATE reviewed_delivery SET {step}=? WHERE action_id=?",(new,action_id))
            return True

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

    def submit(self,event_key,submitter,category,occurred_at,awards,policy_version,evidence_ref,*,attestor_id=None,drop_valuation=None,verified_unlock_acquisition=False):
        """A replay cannot replace the original proposal or award any points."""
        event_key=identifier(event_key,160,"event key")
        if not positive_int(submitter) or category not in CATEGORIES:
            raise ValueError("Invalid submission identity or category")
        proposal=(allocation(awards),identifier(policy_version,80,"policy version"),text(evidence_ref,500,"evidence reference"))
        if attestor_id is not None and (not positive_int(attestor_id) or attestor_id==submitter or attestor_id in awards):
            raise ValueError("Independent source attestor required")
        if proposal[2].startswith(("event-attestation:","competition-evidence:")) and attestor_id is None:
            raise ValueError("Event evidence requires recorded source attestor")
        if type(verified_unlock_acquisition) is not bool:
            raise ValueError("Explicit acquisition evidence flag required")
        if verified_unlock_acquisition and (category not in ("cosmetics","progression")
                or attestor_id is None):
            raise ValueError("Independently attested acquisition evidence required")
        retained=None
        if drop_valuation is not None:
            if category!="drops" or not isinstance(drop_valuation,dict) or attestor_id is None:
                raise ValueError("Independent drop valuation required")
            if (drop_valuation.get("policy_version")!=policy_version
                    or drop_valuation.get("evidence_ref")!=proposal[2]
                    or drop_valuation.get("awards")!=json.loads(proposal[0])
                    or not positive_int(drop_valuation.get("effective_gp"))):
                raise ValueError("Drop valuation does not match proposal")
            raw=json.dumps(drop_valuation,sort_keys=True,separators=(",",":"),allow_nan=False)
            if len(raw)>32000:
                raise ValueError("Drop valuation too large")
            retained=(hashlib.sha256(raw.encode()).hexdigest(),raw)
        at=stamp(occurred_at)
        with self.transaction() as db:
            old=db.execute("SELECT * FROM reviewed_submissions WHERE event_key=?",(event_key,)).fetchone()
            if old:
                prior=db.execute("SELECT allocation,policy_version,evidence_ref FROM reviewed_proposals WHERE event_key=? AND revision=1",(event_key,)).fetchone()
                if (old["submitter"],old["category"],old["occurred_at"])!=(submitter,category,at) or tuple(prior)!=proposal:
                    raise ValueError("Conflicting duplicate evidence")
                existing=db.execute("SELECT attestor_id FROM reviewed_source_attestors WHERE event_key=?",(event_key,)).fetchone()
                if (existing[0] if existing else None)!=attestor_id:
                    raise ValueError("Conflicting source attestor")
                saved=db.execute("SELECT digest,record_json FROM reviewed_drop_valuations WHERE event_key=?",(event_key,)).fetchone()
                if (tuple(saved) if saved else None)!=retained:
                    raise ValueError("Conflicting drop valuation evidence")
                acquisition=db.execute("SELECT revision,acquired_at,evidence_ref FROM reviewed_unlock_acquisitions WHERE event_key=?",(event_key,)).fetchone()
                if (tuple(acquisition) if acquisition else None)!=((1,at,proposal[2]) if verified_unlock_acquisition else None):
                    raise ValueError("Conflicting unlock acquisition evidence")
                return old["state"]
            db.execute("INSERT INTO reviewed_submissions VALUES (?,?,?,?,'pending',1)",(event_key,submitter,category,at))
            db.execute("INSERT INTO reviewed_proposals VALUES (?,1,?,?,?)",(event_key,*proposal))
            if attestor_id is not None:
                db.execute("INSERT INTO reviewed_source_attestors VALUES (?,?)",(event_key,attestor_id))
            if retained is not None:
                db.execute("INSERT INTO reviewed_drop_valuations VALUES (?,?,?)",(event_key,*retained))
            if verified_unlock_acquisition:
                db.execute("INSERT INTO reviewed_unlock_acquisitions VALUES (?,1,?,?)",(event_key,at,proposal[2]))
            return "pending"

    def drop_valuation(self,event_key):
        """Read the immutable valuation captured with the original proposal."""
        with self.transaction() as db:
            row=db.execute("SELECT digest,record_json FROM reviewed_drop_valuations WHERE event_key=?",(event_key,)).fetchone()
        if row is None:
            return None
        if hashlib.sha256(row[1].encode()).hexdigest()!=row[0]:
            raise ValueError("Drop valuation integrity mismatch")
        return json.loads(row[1])

    def correct(self,event_key,submitter,expected_revision,awards,policy_version,evidence_ref):
        """Retain every prior revision; only the original submitter may resubmit."""
        if isinstance(event_key,str) and event_key.startswith("achievement:"):
            raise ValueError("Permanent achievements require dedicated proof correction")
        proposal=(allocation(awards),identifier(policy_version,80,"policy version"),text(evidence_ref,500,"evidence reference"))
        with self.transaction() as db:
            row=db.execute("SELECT * FROM reviewed_submissions WHERE event_key=?",(event_key,)).fetchone()
            if not row or row["state"]!="correction" or row["submitter"]!=submitter or row["revision"]!=expected_revision:
                raise ValueError("Stale or unauthorized correction")
            prior=db.execute("SELECT evidence_ref FROM reviewed_proposals WHERE event_key=? AND revision=?",(event_key,expected_revision)).fetchone()
            attestor=db.execute("SELECT attestor_id FROM reviewed_source_attestors WHERE event_key=?",(event_key,)).fetchone()
            # The generic submitter-only correction flow cannot authenticate
            # a fresh independent source attestation. Keep these rows held until
            # the dedicated staff correction workflow is implemented.
            if attestor is not None or prior[0].startswith(("event-attestation:","competition-evidence:")) or proposal[2].startswith(("event-attestation:","competition-evidence:")):
                raise ValueError("Staff-attested evidence requires a dedicated correction workflow")
            revision=expected_revision+1
            db.execute("INSERT INTO reviewed_proposals VALUES (?,?,?,?,?)",(event_key,revision,*proposal))
            db.execute("UPDATE reviewed_submissions SET state='pending',revision=? WHERE event_key=?",(revision,event_key))
            return revision

    def correct_attested_achievement(self,event_key,actor,expected_revision,*,staff_ids,
                                     expected_evidence_ref,new_evidence_ref):
        """Replace independently verified proof only; preserve permanent award identity.

        Trusted staff adapter must inspect archived replacement evidence and verify
        that it supports the same recipient, achievement and acquisition date.
        No bound Discord card or award is changed here.
        """
        if not positive_int(actor) or actor not in staff_ids or not positive_int(expected_revision):
            raise PermissionError("Current source attestor required")
        new_ref=text(new_evidence_ref,500,"new evidence")
        if not new_ref.startswith("achievement-proof:") or not new_ref.removeprefix("achievement-proof:").strip() or new_ref==expected_evidence_ref:
            raise ValueError("New archived achievement proof required")
        match=re.fullmatch(r"achievement:([1-9][0-9]*):[a-z0-9-]+",event_key)
        if not match:
            raise ValueError("Permanent achievement key required")
        with self.transaction() as db:
            row=db.execute("SELECT * FROM reviewed_submissions WHERE event_key=?",(event_key,)).fetchone()
            attestor=db.execute("SELECT attestor_id FROM reviewed_source_attestors WHERE event_key=?",(event_key,)).fetchone()
            if not row or row["category"] not in ("cosmetics","progression") or not attestor or attestor[0]!=actor or actor==row["submitter"]:
                raise PermissionError("Original independent source attestor required")
            if row["state"]!="correction" or row["revision"]!=expected_revision:
                raise ValueError("Stale correction request")
            prior=db.execute("SELECT * FROM reviewed_proposals WHERE event_key=? AND revision=?",(event_key,expected_revision)).fetchone()
            if not prior or prior["evidence_ref"]!=expected_evidence_ref or not expected_evidence_ref.startswith("achievement-proof:"):
                raise ValueError("Correction evidence changed")
            if set(dict(json.loads(prior["allocation"])))!={int(match[1])} or row["submitter"]!=int(match[1]):
                raise ValueError("Achievement recipient mismatch")
            if db.execute("SELECT 1 FROM reviewed_message_bindings WHERE event_key=?",(event_key,)).fetchone():
                raise ValueError("Bound cards require a dedicated delivery workflow")
            if db.execute("SELECT 1 FROM reviewed_points WHERE event_key=?",(event_key,)).fetchone():
                raise ValueError("Previously awarded achievement cannot be resubmitted")
            if not db.execute("SELECT 1 FROM reviewed_actions WHERE event_key=? AND revision=? AND action='correction'",(event_key,expected_revision)).fetchone():
                raise ValueError("Independent correction request required")
            acquisition=db.execute("SELECT * FROM reviewed_unlock_acquisitions WHERE event_key=?",(event_key,)).fetchone()
            if acquisition and (acquisition["revision"]!=expected_revision or acquisition["acquired_at"]!=row["occurred_at"] or acquisition["evidence_ref"]!=expected_evidence_ref):
                raise ValueError("Acquisition evidence changed")
            revision=expected_revision+1
            db.execute("INSERT INTO reviewed_proposals VALUES (?,?,?,?,?)",(event_key,revision,prior["allocation"],prior["policy_version"],new_ref))
            if acquisition:
                db.execute("UPDATE reviewed_unlock_acquisitions SET revision=?,evidence_ref=? WHERE event_key=?",(revision,new_ref,event_key))
            db.execute("UPDATE reviewed_submissions SET state='pending',revision=? WHERE event_key=?",(revision,event_key))
            return revision

    def correct_attested_event(self,event_key,actor,expected_revision,*,staff_ids,expected_evidence_ref,new_evidence_ref):
        """Replace proof only, preserving the original attestor, award and policy.
        The trusted staff adapter verifies the archived replacement before calling.
        """
        if not positive_int(actor) or actor not in staff_ids or not positive_int(expected_revision):
            raise PermissionError("Current source attestor required")
        new_ref=text(new_evidence_ref,500,"new evidence")
        if not new_ref.startswith("event-attestation:") or new_ref==expected_evidence_ref:
            raise ValueError("New independently retained event evidence required")
        with self.transaction() as db:
            row=db.execute("SELECT * FROM reviewed_submissions WHERE event_key=?",(event_key,)).fetchone()
            attestor=db.execute("SELECT attestor_id FROM reviewed_source_attestors WHERE event_key=?",(event_key,)).fetchone()
            if not row or row["category"]!="events" or not attestor or attestor[0]!=actor or actor==row["submitter"]:
                raise PermissionError("Original source attestor required")
            if row["state"]!="correction" or row["revision"]!=expected_revision:
                raise ValueError("Stale correction request")
            prior=db.execute("SELECT * FROM reviewed_proposals WHERE event_key=? AND revision=?",(event_key,expected_revision)).fetchone()
            if not prior or prior["evidence_ref"]!=expected_evidence_ref or not expected_evidence_ref.startswith("event-attestation:"):
                raise ValueError("Correction evidence changed")
            if db.execute("SELECT 1 FROM reviewed_message_bindings WHERE event_key=?",(event_key,)).fetchone():
                raise ValueError("Bound cards require the drop review workflow")
            if not db.execute("SELECT 1 FROM reviewed_actions WHERE event_key=? AND revision=? AND action='correction'",(event_key,expected_revision)).fetchone():
                raise ValueError("Independent correction request required")
            revision=expected_revision+1
            db.execute("INSERT INTO reviewed_proposals VALUES (?,?,?,?,?)",(event_key,revision,prior["allocation"],prior["policy_version"],new_ref))
            db.execute("UPDATE reviewed_submissions SET state='pending',revision=? WHERE event_key=?",(revision,event_key))
            return revision

    def decide(self,event_key,action_id,actor,decision,expected_revision,*,staff_ids,active_recipient_ids,reason="",approved_policy_versions=(),bound_message=None,reviewer_name=None,expected_evidence_ref=None,require_unbound=False):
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
            binding=db.execute("SELECT * FROM reviewed_message_bindings WHERE event_key=? AND revision=?",(event_key,expected_revision)).fetchone()
            if type(require_unbound) is not bool or (require_unbound and binding is not None):
                raise ValueError("Review must remain unbound")
            if expected_evidence_ref is not None and proposal["evidence_ref"]!=expected_evidence_ref:
                raise ValueError("Review evidence changed")
            if decision in ("approve","deny") and (binding is not None or bound_message is not None):
                if binding is None or bound_message!=(binding["channel_id"],binding["message_id"],binding["bot_id"]):
                    raise ValueError("Review does not match bound message")
                reviewer_name=text(reviewer_name,100,"reviewer name")
            elif bound_message is not None:
                raise ValueError("Unexpected bound message")
            awards=dict(json.loads(proposal["allocation"]))
            valuation=db.execute("SELECT digest,record_json FROM reviewed_drop_valuations WHERE event_key=?",(event_key,)).fetchone()
            if valuation:
                if hashlib.sha256(valuation[1].encode()).hexdigest()!=valuation[0]:
                    raise ValueError("Drop valuation integrity mismatch")
                record=json.loads(valuation[1])
                if (record["policy_version"]!=proposal["policy_version"]
                        or record["evidence_ref"]!=proposal["evidence_ref"]
                        or record["awards"]!=json.loads(proposal["allocation"])):
                    raise ValueError("Retained drop valuation differs from proposal")
                if any(p[1]==actor for p in record["party"]):
                    raise PermissionError("Reviewer cannot be a participant in this drop")
            attestor=db.execute("SELECT attestor_id FROM reviewed_source_attestors WHERE event_key=?",(event_key,)).fetchone()
            if proposal["evidence_ref"].startswith(("event-attestation:","competition-evidence:")) and attestor is None:
                raise ValueError("Unbound source attestation; reconcile before review")
            if actor==row["submitter"] or actor in awards or (attestor is not None and actor==attestor[0]):
                raise PermissionError("Reviewer cannot be submitter, recipient or source attestor")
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
            if binding is not None and decision in ("approve","deny"):
                db.execute("INSERT INTO reviewed_delivery VALUES (?,?,?,?,?,?,?)",
                           (action_id,event_key,expected_revision,decision,reviewer_name,
                            "pending" if decision=="deny" else "not_required","pending"))
            if binding is None and decision in ("approve","deny","correction") and proposal["evidence_ref"].startswith("event-attestation:"):
                db.execute("INSERT INTO reviewed_event_notifications VALUES (?,'pending')",(action_id,))
            return state

    def event_notification(self,action_id):
        with self.transaction() as db:
            row=db.execute("""SELECT n.state,a.action,a.revision,a.event_key,s.submitter,
                s.state AS submission_state,s.revision AS current_revision
                FROM reviewed_event_notifications n JOIN reviewed_actions a ON a.action_id=n.action_id
                JOIN reviewed_submissions s ON s.event_key=a.event_key WHERE n.action_id=?""",(action_id,)).fetchone()
            return dict(row) if row else None

    def event_notification_ids(self,*,after="",limit=100):
        if type(limit) is not int or not 1<=limit<=100:
            raise ValueError("Invalid notification page")
        if after:
            identifier(after,160,"cursor")
        with self.transaction() as db:
            return [r[0] for r in db.execute("""SELECT action_id FROM reviewed_event_notifications
                WHERE action_id>? AND state IN ('pending','sending','unknown','failed')
                ORDER BY action_id LIMIT ?""",(after,limit))]

    def record_event_notification(self,action_id,expected,state):
        transitions={"pending":{"sending","unknown"},"sending":{"sent","failed","unknown"}}
        if state not in transitions.get(expected,set()):
            raise ValueError("Invalid notification transition")
        with self.transaction() as db:
            return db.execute("UPDATE reviewed_event_notifications SET state=? WHERE action_id=? AND state=?",
                (state,action_id,expected)).rowcount==1

    def totals(self,discord_id):
        if not positive_int(discord_id):
            raise ValueError("Invalid recipient")
        with self.transaction() as db:
            rows=db.execute("SELECT category,SUM(direction*points) AS points FROM reviewed_points WHERE discord_id=? GROUP BY category",(discord_id,)).fetchall()
        categories={r["category"]:r["points"] for r in rows}
        return {"points":sum(categories.values()),"categories":categories}
