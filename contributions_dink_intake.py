"""Route imported Dink loot into the same review cards as manual drops.

Only a complete reported roster that resolves to current membership may be
staged automatically. Staff still verify actual participants and proof.
Missing or ambiguous evidence is held, never assumed to be a solo drop.
"""
import json
from contextlib import closing
import sqlite3
from contributions_policy import positive_int,normalize_rsn
from contributions_drop_catalogue import ItemCatalogue
from contributions_drop_intake import ManualIntake,DuplicateProof,image_digest
from contributions_dink_bridge import read_observation
from contributions_membership import MembershipSnapshot
from contributions_drop_roster import RosterSelection
from contributions_manual_drop import DropDraft

class DinkIntakeRouter:
    def __init__(self,intake):
        if not isinstance(intake,ManualIntake):
            raise TypeError("Durable intake required")
        self.intake=intake
        with closing(sqlite3.connect(intake.path,timeout=15)) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS dink_party_resolutions (
                record_id INTEGER NOT NULL,item_id INTEGER NOT NULL,actor_id INTEGER NOT NULL,
                members_json TEXT NOT NULL,guests_json TEXT NOT NULL,PRIMARY KEY(record_id,item_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS dink_intake_sources (
                record_id INTEGER NOT NULL,item_id INTEGER NOT NULL,
                digest TEXT NOT NULL,intake_id INTEGER,
                state TEXT NOT NULL CHECK(state IN ('staged','held','duplicate_candidate')),
                reason TEXT NOT NULL,
                PRIMARY KEY(record_id,item_id))""")

    def route(self,queue,record_id,item_id,snapshot,catalogue):
        return self._route(queue,record_id,item_id,snapshot,catalogue)

    def resolve_held(self,queue,record_id,item_id,snapshot,catalogue,*,actor_id,staff_ids,member_ids,guest_names):
        """Trusted staff adapter must check screenshot and actual active party."""
        if not positive_int(actor_id) or actor_id not in staff_ids:
            raise PermissionError("Staff authorization required")
        if not isinstance(member_ids,tuple) or not member_ids or len(set(member_ids))!=len(member_ids) or actor_id in member_ids:
            raise ValueError("Independent complete party verification required")
        if not isinstance(guest_names,tuple):
            raise ValueError("Verified guest identities required")
        guests=tuple(normalize_rsn(n) for n in guest_names)
        if len(guests)!=len(set(guests)) or set(guests)&set(snapshot.account_names.values()):
            raise ValueError("Known or ambiguous guest identity")
        return self._route(queue,record_id,item_id,snapshot,catalogue,resolved=(actor_id,member_ids,guests))

    def _route(self,queue,record_id,item_id,snapshot,catalogue,*,resolved=None):
        if not all(positive_int(v) for v in (record_id,item_id)) or not isinstance(snapshot,MembershipSnapshot) or not isinstance(catalogue,ItemCatalogue):
            raise ValueError("Verified source, membership and catalogue required")
        obs=read_observation(queue,record_id)
        meta=obs["metadata"]
        digest=obs["digest"]
        item=catalogue.resolve(f"item:{item_id}")
        matches=[r for r in meta.get("extra",{}).get("items",[]) if r.get("id")==item_id]
        if meta.get("type")!="LOOT" or item is None or len(matches)!=1 or matches[0].get("quantity")!=1:
            raise ValueError("Canonical single loot item required")
        with closing(sqlite3.connect(self.intake.path,timeout=15)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            prior=db.execute("SELECT digest,intake_id,state,reason FROM dink_intake_sources WHERE record_id=? AND item_id=?",
                             (record_id,item_id)).fetchone()
            if prior:
                if prior[0]!=digest:
                    raise ValueError("Conflicting Dink source identity")
                if resolved is None or prior[2]!="held":
                    return {"state":prior[2],"intake_id":prior[1],"reason":prior[3]}
                db.execute("DELETE FROM dink_intake_sources WHERE record_id=? AND item_id=? AND state='held'",(record_id,item_id))
            elif resolved is not None:
                raise ValueError("Only an existing held submission can be resolved")
            def hold(reason):
                db.execute("INSERT INTO dink_intake_sources VALUES (?,?,?,NULL,'held',?)",(record_id,item_id,digest,reason))
                return {"state":"held","intake_id":None,"reason":reason}
            identity=snapshot.identity(meta["wom_id"])
            recipient=normalize_rsn(meta["rsn"])
            if identity is None or not identity.eligible_for_cp() or snapshot.account_names.get(identity.wom_id)!=recipient:
                return hold("Recipient identity requires verification")
            if resolved is not None:
                actor_id,member_ids,guest_names=resolved
                if identity.discord_id not in member_ids:
                    raise ValueError("Actual recipient must be in verified party")
                selection=RosterSelection(identity.discord_id,tuple(d for d in member_ids if d!=identity.discord_id),len(guest_names))
                if not selection.eligible_size:
                    raise ValueError("Team drops require two eligible Novus participants")
                people=selection.resolve(snapshot)
            else:
                names=meta.get("extra",{}).get("reported_party")
                if not isinstance(names,list) or not names or len(names)>100:
                    return hold("Actual party size requires verification")
                names=[normalize_rsn(n) for n in names]
                if len(set(names))!=len(names) or recipient not in names:
                    return hold("Reported party requires verification")
                by_name={name:wid for wid,name in snapshot.account_names.items()}
                member_ids=[]
                guests=0
                for name in names:
                    wid=by_name.get(name)
                    if wid is None:
                        # Absence from the current roster is not proof of guest
                        # status; staff must resolve this before scoring.
                        return hold("Unresolved participant requires guest verification")
                    person=snapshot.identity(wid)
                    if person is None or not person.eligible_for_cp() or snapshot.primary_wom_ids.get(person.discord_id)!=wid:
                        return hold("Participant account requires verification")
                    member_ids.append(person.discord_id)
                if len(set(member_ids))!=len(member_ids) or len(member_ids)>25:
                    return hold("Ambiguous participant identity")
                selection=RosterSelection(identity.discord_id,tuple(d for d in member_ids if d!=identity.discord_id),guests)
                people=selection.resolve(snapshot)
            claim=json.dumps({"item_key":item.key,"item_name":item.name,
                "participants":[{"discord_id":p.identity.discord_id,"wom_id":p.identity.wom_id,"rsn":p.rsn} for p in people],
                "guest_count":selection.guest_count,"party_size":selection.size},sort_keys=True,separators=(",",":"))
            proof_digest=image_digest(obs["screenshot"])
            # Negative attachment IDs are reserved internally for Dink only;
            # Discord attachment IDs must be positive at manual intake.
            existing=db.execute("SELECT id FROM manual_intake WHERE digest=? AND item_key=?",(proof_digest,item.key)).fetchone()
            if existing:
                db.execute("INSERT INTO dink_intake_sources VALUES (?,?,?,?,'duplicate_candidate',?)",
                           (record_id,item_id,digest,existing[0],"Matching proof requires source correlation"))
                return {"state":"duplicate_candidate","intake_id":existing[0],"reason":"Matching proof requires source correlation"}
            cursor=db.execute("""INSERT INTO manual_intake(attachment_id,owner_id,item_key,claim_json,digest,screenshot,created_at)
                VALUES (?,?,?,?,?,?,?)""",(-record_id,identity.discord_id,item.key,claim,proof_digest,obs["screenshot"],obs["received"].isoformat()))
            db.execute("INSERT INTO dink_intake_sources VALUES (?,?,?,?,'staged','')",(record_id,item_id,digest,cursor.lastrowid))
            if resolved is not None:
                db.execute("INSERT INTO dink_party_resolutions VALUES (?,?,?,?,?)",(record_id,item_id,actor_id,json.dumps(member_ids),json.dumps(guest_names)))
            return {"state":"staged","intake_id":cursor.lastrowid,"reason":""}
