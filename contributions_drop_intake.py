"""Draft-only intake. Claims and screenshots are NOT staff-verified evidence.

A dedicated SQLite database stores the original image and claim atomically.
No public cards, reviewed ledger mutations, Discord registration or CP awards.
"""
from contextlib import closing
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
import asyncio
import hashlib
import json
import os
import sqlite3
import warnings
from PIL import Image
from contributions_policy import positive_int
from contributions_drop_roster import RosterSelection
from contributions_manual_drop import DropDraft
from contributions_membership import MembershipSnapshot
from proof_archive import archive_discord_proof, archive_path, discord_attachment_key, MAX_PROOF_BYTES

class DuplicateProof(ValueError):
    pass

def image_digest(data):
    if not isinstance(data,bytes) or not 0<len(data)<=MAX_PROOF_BYTES:
        raise ValueError("Invalid screenshot size")
    with warnings.catch_warnings():
        warnings.simplefilter("error",Image.DecompressionBombWarning)
        with Image.open(BytesIO(data)) as im:
            if im.format not in ("PNG","JPEG","WEBP") or im.width*im.height>25_000_000 or getattr(im,"is_animated",False):
                raise ValueError("Unsupported screenshot")
            im.verify()
    return hashlib.sha256(data).hexdigest()

class ManualIntake:
    def __init__(self,path):
        self.path=Path(path).resolve()
        self.path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        fd=os.open(self.path,os.O_CREAT|os.O_RDWR,0o600)
        os.close(fd)
        os.chmod(self.path,0o600)
        with closing(sqlite3.connect(self.path,timeout=15)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS manual_intake (
                id INTEGER PRIMARY KEY, attachment_id INTEGER NOT NULL, owner_id INTEGER NOT NULL,
                item_key TEXT NOT NULL, claim_json TEXT NOT NULL, digest TEXT NOT NULL,
                screenshot BLOB NOT NULL, created_at TEXT NOT NULL,
                state TEXT NOT NULL DEFAULT 'pending_attestation',
                UNIQUE(attachment_id,item_key), UNIQUE(digest,item_key))""")
            db.execute("DROP INDEX IF EXISTS pending_permanent_reward")
            db.execute("""CREATE UNIQUE INDEX pending_permanent_reward
                ON manual_intake(owner_id,item_key)
                WHERE item_key LIKE 'reward:%' AND state IN ('pending_attestation','proof_requested','ready_for_ledger')""")

    def stage(self,draft,selection,snapshot,data):
        if (not isinstance(draft,DropDraft) or not isinstance(selection,RosterSelection)
                or selection.owner_id!=draft.owner_id or not isinstance(snapshot,MembershipSnapshot)):
            raise ValueError("Invalid authenticated draft")
        if not selection.eligible_size or (draft.item.reward is not None and selection.size!=1):
            raise ValueError("Ineligible party composition")
        people=selection.resolve(snapshot)
        item=draft.item
        if item.reward is not None:
            from contributions_ranking_preview import load_draft
            if item.reward in ("pvm pet","skilling pet"):
                from contributions_pet_registry import resolve_pet
                if resolve_pet(item.key)!=(item.name,item.reward):
                    raise ValueError("Unrecognized named pet")
            elif item.key!="reward:"+item.reward or item.reward not in load_draft()["fixed_points"]:
                raise ValueError("Unrecognized permanent reward")
        elif not positive_int(item.item_id) or item.key!=f"item:{item.item_id}":
            raise ValueError("Unrecognized item identity")
        digest=image_digest(data)
        claim=json.dumps({"item_key":item.key,"item_name":item.name,
            "participants":[{"discord_id":p.identity.discord_id,"wom_id":p.identity.wom_id,"rsn":p.rsn} for p in people],
            "guest_count":selection.guest_count,"party_size":selection.size},
            sort_keys=True,separators=(",",":"))
        with closing(sqlite3.connect(self.path,timeout=15)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing=db.execute("""SELECT id,owner_id,claim_json,digest FROM manual_intake
                WHERE attachment_id=? AND item_key=?""",(draft.proof_id,item.key)).fetchone()
            if existing:
                if existing[1:]==(draft.owner_id,claim,digest):
                    return {"id":existing[0],"status":"already_received"}
                raise DuplicateProof("Conflicting submission")
            try:
                cur=db.execute("""INSERT INTO manual_intake
                    (attachment_id,owner_id,item_key,claim_json,digest,screenshot,created_at)
                    VALUES (?,?,?,?,?,?,?)""",(draft.proof_id,draft.owner_id,item.key,claim,digest,data,
                    datetime.now(timezone.utc).isoformat()))
            except sqlite3.IntegrityError:
                raise DuplicateProof("Evidence or reward already submitted") from None
            return {"id":cur.lastrowid,"status":"pending_attestation"}

    def evidence(self,intake_id):
        """Trusted staff adapter only. Never expose storage paths or raw data publicly."""
        if not positive_int(intake_id):
            raise ValueError("Invalid intake reference")
        with closing(sqlite3.connect(self.path,timeout=15)) as db:
            row=db.execute("SELECT claim_json,digest,screenshot,state FROM manual_intake WHERE id=?",(intake_id,)).fetchone()
        if not row:
            return None
        if image_digest(row[2])!=row[1]:
            raise ValueError("Stored evidence integrity mismatch")
        return {"claim":json.loads(row[0]),"digest":row[1],"screenshot":row[2],"state":row[3]}

async def archive_and_stage(intake,session,draft,selection,snapshot,url):
    """Archive through the existing restricted Discord CDN helper, then commit atomically."""
    key=discord_attachment_key(url)
    if not key or key[2]!=str(draft.proof_id):
        raise ValueError("Attachment identity mismatch")
    ref=await archive_discord_proof(intake.path,session,url)
    path=archive_path(intake.path,ref)
    try:
        data=await asyncio.to_thread(path.read_bytes)
        return await asyncio.to_thread(intake.stage,draft,selection,snapshot,data)
    finally:
        await asyncio.to_thread(path.unlink,missing_ok=True)
