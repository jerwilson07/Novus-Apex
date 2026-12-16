"""Draft intake moderation, separate from the actual CP award ledger.

An accepted intake is only ready for canonical event/valuation attestation.
No points, public messages, Discord registration or delivery side effects.
"""
from contextlib import closing
from datetime import datetime,timezone
import json
import sqlite3
from contributions_policy import positive_int, DROPS_CHANNEL_ID
from contributions_drop_intake import ManualIntake,image_digest

DECISIONS={"approve":"ready_for_ledger","deny":"denied","request_proof":"proof_requested"}

class IntakeReview:
    def __init__(self,intake):
        if not isinstance(intake,ManualIntake):
            raise TypeError("Durable intake required")
        self.intake=intake
        with closing(sqlite3.connect(intake.path,timeout=15)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS manual_intake_review_actions (
                action_id INTEGER PRIMARY KEY,intake_id INTEGER NOT NULL REFERENCES manual_intake(id),
                actor_id INTEGER NOT NULL,decision TEXT NOT NULL,reason TEXT NOT NULL,
                evidence_revision INTEGER NOT NULL,created_at TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS manual_intake_additional_proof (
                intake_id INTEGER NOT NULL REFERENCES manual_intake(id),revision INTEGER NOT NULL,
                attachment_id INTEGER NOT NULL UNIQUE,digest TEXT NOT NULL,screenshot BLOB NOT NULL,
                created_at TEXT NOT NULL,PRIMARY KEY(intake_id,revision))""")
            db.execute("""CREATE TABLE IF NOT EXISTS manual_intake_cards (
                intake_id INTEGER NOT NULL REFERENCES manual_intake(id),revision INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,message_id INTEGER NOT NULL UNIQUE,bot_id INTEGER NOT NULL,
                PRIMARY KEY(intake_id,revision))""")
            db.execute("""CREATE TABLE IF NOT EXISTS manual_intake_delivery_claims (
                action_id INTEGER PRIMARY KEY REFERENCES manual_intake_review_actions(action_id),
                state TEXT NOT NULL CHECK(state IN ('sending','unknown')))""")
            db.execute("""CREATE TABLE IF NOT EXISTS manual_intake_denial_cleanup (
                action_id INTEGER PRIMARY KEY REFERENCES manual_intake_review_actions(action_id),
                state TEXT NOT NULL CHECK(state IN ('done')))""")
            db.execute("""CREATE TABLE IF NOT EXISTS manual_intake_private_delivery (
                action_id INTEGER PRIMARY KEY REFERENCES manual_intake_review_actions(action_id),
                state TEXT NOT NULL CHECK(state IN ('pending','sent','unavailable')))""")

    def bind_card(self,intake_id,revision,*,channel_id,message_id,bot_id):
        """Trusted publisher binds a bot-owned card to its exact evidence revision."""
        if channel_id!=DROPS_CHANNEL_ID or not all(positive_int(x) for x in (intake_id,revision,message_id,bot_id)):
            raise ValueError("Invalid review card identity")
        with closing(sqlite3.connect(self.intake.path,timeout=15)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            state=db.execute("SELECT state FROM manual_intake WHERE id=?",(intake_id,)).fetchone()
            rev=db.execute("SELECT COALESCE(MAX(revision),1) FROM manual_intake_additional_proof WHERE intake_id=?",(intake_id,)).fetchone()[0]
            if state!=("pending_attestation",) or rev!=revision:
                raise ValueError("Review card revision is stale")
            old=db.execute("SELECT channel_id,message_id,bot_id FROM manual_intake_cards WHERE intake_id=? AND revision=?",(intake_id,revision)).fetchone()
            if old:
                if old!=(channel_id,message_id,bot_id):
                    raise ValueError("Review card already bound")
                return False
            db.execute("INSERT INTO manual_intake_cards VALUES (?,?,?,?,?)",(intake_id,revision,channel_id,message_id,bot_id))
            return True

    def review(self,intake_id,*,actor_id,staff_ids,action_id,decision,reason="",expected_revision=1,bound_card=None):
        if not all(positive_int(x) for x in (intake_id,actor_id,action_id,expected_revision)) or actor_id not in staff_ids:
            raise PermissionError("Independent staff authorization required")
        if decision not in DECISIONS or not isinstance(reason,str):
            raise ValueError("Invalid review action")
        reason=reason.strip()
        if len(reason)>500 or (decision!="approve" and not reason):
            raise ValueError("Provide a reason up to 500 characters")
        with closing(sqlite3.connect(self.intake.path,timeout=15)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT owner_id,claim_json,state FROM manual_intake WHERE id=?",(intake_id,)).fetchone()
            if row is None:
                raise ValueError("Unknown intake")
            binding=db.execute("SELECT channel_id,message_id,bot_id FROM manual_intake_cards WHERE intake_id=? AND revision=?",(intake_id,expected_revision)).fetchone()
            if binding!=bound_card:
                raise ValueError("Review action does not match the bound card")
            participants={p["discord_id"] for p in json.loads(row[1])["participants"]}
            if actor_id==row[0] or actor_id in participants:
                raise PermissionError("Participants cannot review their own drop")
            old=db.execute("SELECT intake_id,actor_id,decision,reason,evidence_revision FROM manual_intake_review_actions WHERE action_id=?",(action_id,)).fetchone()
            if old:
                if old!=(intake_id,actor_id,decision,reason,expected_revision):
                    raise ValueError("Conflicting action replay")
                return {"status":"already_recorded","state":row[2]}
            revision=db.execute("SELECT COALESCE(MAX(revision),1) FROM manual_intake_additional_proof WHERE intake_id=?",(intake_id,)).fetchone()[0]
            if row[2]!="pending_attestation" or revision!=expected_revision:
                raise ValueError("Submission state or proof has changed")
            state=DECISIONS[decision]
            db.execute("INSERT INTO manual_intake_review_actions VALUES (?,?,?,?,?,?,?)",
                       (action_id,intake_id,actor_id,decision,reason,revision,datetime.now(timezone.utc).isoformat()))
            db.execute("UPDATE manual_intake SET state=? WHERE id=?",(state,intake_id))
            if decision!="approve":
                db.execute("INSERT INTO manual_intake_private_delivery VALUES (?,'pending')",(action_id,))
            return {"status":"recorded","state":state}

    def add_proof(self,intake_id,*,owner_id,attachment_id,data,request_action_id=None):
        if not all(positive_int(x) for x in (intake_id,owner_id,attachment_id)):
            raise ValueError("Invalid proof identity")
        if request_action_id is not None and not positive_int(request_action_id):
            raise ValueError("Invalid proof request")
        digest=image_digest(data)
        with closing(sqlite3.connect(self.intake.path,timeout=15)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT owner_id,state,digest FROM manual_intake WHERE id=?",(intake_id,)).fetchone()
            if not row or row[0]!=owner_id:
                raise PermissionError("Original submitter required")
            existing=db.execute("SELECT intake_id,revision,digest FROM manual_intake_additional_proof WHERE attachment_id=?",(attachment_id,)).fetchone()
            if existing:
                if existing[0]!=intake_id or existing[2]!=digest:
                    raise ValueError("Conflicting proof replay")
                return {"status":"already_received","revision":existing[1]}
            if row[1]!="proof_requested":
                raise ValueError("Additional proof was not requested")
            if request_action_id is not None:
                latest=db.execute("""SELECT action_id,decision FROM manual_intake_review_actions
                    WHERE intake_id=? ORDER BY evidence_revision DESC,created_at DESC LIMIT 1""",(intake_id,)).fetchone()
                if latest!=(request_action_id,"request_proof"):
                    raise ValueError("This proof request is no longer current")
            if row[2]==digest or db.execute("SELECT 1 FROM manual_intake_additional_proof WHERE intake_id=? AND digest=?",(intake_id,digest)).fetchone():
                raise ValueError("Submit new evidence rather than the same screenshot")
            rev=db.execute("SELECT COALESCE(MAX(revision),1)+1 FROM manual_intake_additional_proof WHERE intake_id=?",(intake_id,)).fetchone()[0]
            db.execute("INSERT INTO manual_intake_additional_proof VALUES (?,?,?,?,?,?)",
                       (intake_id,rev,attachment_id,digest,data,datetime.now(timezone.utc).isoformat()))
            db.execute("UPDATE manual_intake SET state='pending_attestation' WHERE id=?",(intake_id,))
            return {"status":"pending_attestation","revision":rev}

    def evidence_revision(self,intake_id):
        original=self.intake.evidence(intake_id)
        if original is None:
            return None
        with closing(sqlite3.connect(self.intake.path,timeout=15)) as db:
            rows=db.execute("SELECT revision,digest,screenshot FROM manual_intake_additional_proof WHERE intake_id=? ORDER BY revision",(intake_id,)).fetchall()
        for _,digest,data in rows:
            if image_digest(data)!=digest:
                raise ValueError("Additional proof integrity mismatch")
        return {**original,"revision":rows[-1][0] if rows else 1,
                "additional_proof":[{"revision":rev,"screenshot":data} for rev,_,data in rows]}

    def current_proof_requests(self,*,after=0,limit=100):
        if type(after) is not int or after<0 or not positive_int(limit) or limit>100:
            raise ValueError("Invalid cursor")
        with closing(sqlite3.connect(self.intake.path,timeout=15)) as db:
            db.row_factory=sqlite3.Row
            rows=db.execute("""SELECT a.action_id,a.intake_id,i.owner_id
                FROM manual_intake i JOIN manual_intake_review_actions a ON a.intake_id=i.id
                WHERE i.state='proof_requested' AND a.decision='request_proof' AND a.action_id>?
                AND a.evidence_revision=(SELECT COALESCE(MAX(p.revision),1)
                    FROM manual_intake_additional_proof p WHERE p.intake_id=i.id)
                ORDER BY a.action_id LIMIT ?""",(after,limit)).fetchall()
            return [dict(row) for row in rows]

    def pending_notifications(self,limit=50):
        if not positive_int(limit) or limit>100:
            raise ValueError("Invalid notification limit")
        with closing(sqlite3.connect(self.intake.path,timeout=15)) as db:
            db.row_factory=sqlite3.Row
            rows=db.execute("""SELECT a.action_id,a.intake_id,a.decision,a.reason,i.owner_id
                FROM manual_intake_private_delivery d JOIN manual_intake_review_actions a USING(action_id)
                JOIN manual_intake i ON i.id=a.intake_id WHERE d.state='pending' AND NOT EXISTS (SELECT 1 FROM manual_intake_delivery_claims c WHERE c.action_id=d.action_id)
                ORDER BY a.action_id LIMIT ?""",(limit,)).fetchall()
            return [dict(row) for row in rows]

    def record_notification(self,action_id,state):
        if not positive_int(action_id) or state not in ("sent","unavailable"):
            raise ValueError("Invalid delivery status")
        with closing(sqlite3.connect(self.intake.path,timeout=15)) as db, db:
            cur=db.execute("UPDATE manual_intake_private_delivery SET state=? WHERE action_id=? AND state='pending'",(state,action_id))
            return cur.rowcount==1

    def claim_notification(self,action_id):
        if not positive_int(action_id):
            raise ValueError("Invalid notification identity")
        with closing(sqlite3.connect(self.intake.path,timeout=15)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT state FROM manual_intake_private_delivery WHERE action_id=?",(action_id,)).fetchone()
            if row!=("pending",):
                return False
            return db.execute("INSERT OR IGNORE INTO manual_intake_delivery_claims VALUES (?,'sending')",(action_id,)).rowcount==1

    def uncertain_notification(self,action_id):
        with closing(sqlite3.connect(self.intake.path,timeout=15)) as db,db:
            return db.execute("UPDATE manual_intake_delivery_claims SET state='unknown' WHERE action_id=? AND state='sending'",(action_id,)).rowcount==1

    def unresolved_notifications(self,limit=50):
        if not positive_int(limit) or limit>100:
            raise ValueError("Invalid limit")
        with closing(sqlite3.connect(self.intake.path,timeout=15)) as db:
            return db.execute("""SELECT c.action_id,c.state FROM manual_intake_delivery_claims c
                JOIN manual_intake_private_delivery d USING(action_id)
                WHERE d.state='pending' ORDER BY c.action_id LIMIT ?""",(limit,)).fetchall()

    def denial_cards(self,limit=50):
        if not positive_int(limit) or limit>100:
            raise ValueError("Invalid limit")
        with closing(sqlite3.connect(self.intake.path,timeout=15)) as db:
            return db.execute("""SELECT a.action_id,c.channel_id,c.message_id,c.bot_id
                FROM manual_intake_review_actions a JOIN manual_intake i ON i.id=a.intake_id
                JOIN manual_intake_cards c ON c.intake_id=a.intake_id AND c.revision=a.evidence_revision
                WHERE a.decision='deny' AND i.state='denied'
                AND NOT EXISTS(SELECT 1 FROM manual_intake_denial_cleanup x WHERE x.action_id=a.action_id)
                ORDER BY a.action_id LIMIT ?""",(limit,)).fetchall()

    def mark_denial_removed(self,action_id):
        with closing(sqlite3.connect(self.intake.path,timeout=15)) as db,db:
            return db.execute("INSERT OR IGNORE INTO manual_intake_denial_cleanup VALUES (?,'done')",(action_id,)).rowcount==1
