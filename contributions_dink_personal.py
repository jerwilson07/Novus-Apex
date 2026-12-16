"""Personal Dink events are claims, not ownership or acquisition proof.
Use an exact supported reward identity and retain the original screenshot.
"""
import json
import sqlite3
from contextlib import closing
from contributions_dink_bridge import read_observation
from contributions_drop_intake import image_digest
from contributions_pet_registry import pet_key,resolve_pet
from contributions_achievement_review import canonical_achievement
from contributions_policy import normalize_rsn
from contributions_drop_roster import RosterSelection

def personal_keys(meta):
    kind=meta.get("type")
    extra=meta.get("extra",{})
    if kind=="PET":
        name=extra.get("petName")
        if isinstance(name,str):
            key=pet_key(name)
            if resolve_pet(key):
                return (key,)
    if kind=="CHAT" and extra=={"achievement":"radiant oathplate","evidence":"creation_game_message"}:
        return ("reward:radiant oathplate",)
    if kind=="COMBAT_ACHIEVEMENT":
        tier=extra.get("justCompletedTier")
        if isinstance(tier,str) and tier.casefold() in ("master","grandmaster"):
            return ("reward:"+tier.casefold()+" ca",)
    if kind=="COLLECTION":
        name=extra.get("itemName")
        if isinstance(name,str):
            try:
                reward=canonical_achievement(name)
                # A single sigil is not the completed radiant unlock.
                if reward not in ("radiant oathplate","master ca","grandmaster ca","blorva"):
                    return ("reward:"+reward,)
            except ValueError:
                pass
    return ()

class PersonalDinkRouter:
    def __init__(self,intake):
        self.intake=intake
        with closing(sqlite3.connect(intake.path,timeout=15)) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS dink_personal_sources (
                record_id INTEGER NOT NULL,reward_key TEXT NOT NULL,digest TEXT NOT NULL,
                intake_id INTEGER,state TEXT NOT NULL,PRIMARY KEY(record_id,reward_key))""")
    def route(self,queue,record_id,key,snapshot,catalogue):
        obs=read_observation(queue,record_id)
        meta=obs["metadata"]
        if key not in personal_keys(meta):
            raise ValueError("Exact supported personal event required")
        item=catalogue.resolve(key)
        if item is None or item.reward is None:
            raise ValueError("Canonical reward missing")
        identity=snapshot.identity(meta["wom_id"])
        if (identity is None or not identity.eligible_for_cp()
                or snapshot.primary_wom_ids.get(identity.discord_id)!=identity.wom_id
                or snapshot.account_names.get(identity.wom_id)!=normalize_rsn(meta["rsn"])):
            raise PermissionError("Verified primary account required")
        people=RosterSelection(identity.discord_id).resolve(snapshot)
        claim=json.dumps({"item_key":key,"item_name":item.name,"guest_count":0,"party_size":1,
            "participants":[{"discord_id":p.identity.discord_id,"wom_id":p.identity.wom_id,"rsn":p.rsn} for p in people]},
            sort_keys=True,separators=(",",":"))
        digest=image_digest(obs["screenshot"])
        with closing(sqlite3.connect(self.intake.path,timeout=15)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            old=db.execute("SELECT digest,intake_id,state FROM dink_personal_sources WHERE record_id=? AND reward_key=?",(record_id,key)).fetchone()
            if old:
                if old[0]!=obs["digest"]:
                    raise ValueError("Conflicting personal source")
                return {"state":old[2],"intake_id":old[1]}
            match=db.execute("SELECT id FROM manual_intake WHERE digest=? AND item_key=?",(digest,key)).fetchone()
            if not match and key.startswith("reward:"):
                match=db.execute("""SELECT id FROM manual_intake WHERE owner_id=? AND item_key=?
                    AND state IN ('pending_attestation','proof_requested','ready_for_ledger')""",(identity.discord_id,key)).fetchone()
            if match:
                ident=match[0]
                state="duplicate_candidate"
            else:
                cur=db.execute("""INSERT INTO manual_intake(attachment_id,owner_id,item_key,claim_json,digest,screenshot,created_at)
                    VALUES (?,?,?,?,?,?,?)""",(-record_id,identity.discord_id,key,claim,digest,obs["screenshot"],obs["received"].isoformat()))
                ident=cur.lastrowid
                state="staged"
            db.execute("INSERT INTO dink_personal_sources VALUES (?,?,?,?,?)",(record_id,key,obs["digest"],ident,state))
            return {"state":state,"intake_id":ident}
