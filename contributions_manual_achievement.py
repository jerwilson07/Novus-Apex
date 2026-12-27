"""Private, prelaunch manual achievement evidence. Verification never grants CP.

One canonical achievement per Discord owner; retries after denial retain each
revision and proof. The receipt also binds the current verified primary WOM ID.
"""
import sqlite3
import time
from contributions_evidence_archive import EvidenceArchive
from contributions_membership import MembershipSnapshot, MAX_AGE_SECONDS
from contributions_policy import positive_int
from contributions_ranking_preview import load_draft

ACHIEVEMENTS={
    "infernal cape": ("Infernal cape",100,"Show the Infernal cape unlock or Inferno completion."),
    "dizana's quiver": ("Dizana's quiver",100,"Show the quiver unlock or Colosseum completion."),
    "fang ornament kit": ("Fang ornament kit",100,"Show the Fang ornament kit unlock or ornamented Fang."),
    "blorva": ("Blorva",200,"Show the Blood torva unlock from completed awakened bosses."),
    "radiant oathplate": ("Radiant oathplate",200,"Show the completed Purifying sigil or radiant armour, not individual fragments."),
    "master ca": ("Master Combat Achievements",500,"Show Master or Grandmaster tier completed on the Combat Achievements interface."),
    "grandmaster ca": ("Grandmaster Combat Achievements",1000,"Show Grandmaster tier completed on the Combat Achievements interface."),
    "masori crafting kit": ("Masori crafting kit",50,"Show the Masori crafting kit unlock or assembled cosmetic."),
    "menaphite ornament kit": ("Menaphite ornament kit",50,"Show the Menaphite ornament kit unlock or ornamented ward."),
    "ancient remnant": ("Ancient remnant",75,"Show the Ancient remnant unlock or corresponding pet transformation."),
    "remnant of akkha": ("Remnant of Akkha",75,"Show the Akkha remnant unlock or corresponding pet transformation."),
    "remnant of ba-ba": ("Remnant of Ba-Ba",75,"Show the Ba-Ba remnant unlock or corresponding pet transformation."),
    "remnant of kephri": ("Remnant of Kephri",75,"Show the Kephri remnant unlock or corresponding pet transformation."),
    "remnant of zebak": ("Remnant of Zebak",75,"Show the Zebak remnant unlock or corresponding pet transformation."),
    "jalrek-jad": ("Jalrek-Jad",50,"Show the Jalrek-Jad pet transformation unlock."),
    "ancient fabric": ("Ancient fabric (Pete Kayer)",50,"Show the final challenge completion, Ancient fabric or imbued ancient cape."),
}



def primary(snapshot,did,now):
    if (not isinstance(snapshot,MembershipSnapshot) or not positive_int(did)
            or type(now) is not int or not 0<=now-snapshot.generated_at<=MAX_AGE_SECONDS):
        raise ValueError("Fresh membership required")
    wid=snapshot.primary_wom_ids.get(did)
    if wid is None or did not in snapshot.active_members|snapshot.active_trials:
        raise ValueError("Verified primary required")
    identity=snapshot.identity(wid,now=now)
    if not identity or identity.discord_id!=did or not identity.eligible_for_cp():
        raise ValueError("Unresolved primary")
    return wid,snapshot.account_names[wid]


def event_key(did,item):
    if not positive_int(did) or item not in ACHIEVEMENTS:
        raise ValueError("Unknown achievement")
    return "achievement:"+item.replace(chr(39),"").replace(" ","_")+":"+str(did)


def validate_achievement_policy(policy):
    """Reject disagreement between the approved migration whitelist and draft."""
    if set(ACHIEVEMENTS) != set(policy["transition"]["retroactive_achievement_keys"]):
        raise ValueError("Manual migration whitelist drift")
    for item, (_, points, _) in ACHIEVEMENTS.items():
        configured = policy["fixed_points"].get(item)
        if type(configured) is not int or configured != points:
            raise ValueError(f"Manual achievement policy drift: {item}")


class AchievementClaims(EvidenceArchive):
    def __init__(self,path,**kwargs):
        super().__init__(path,**kwargs)
        policy=load_draft()
        validate_achievement_policy(policy)
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS manual_achievement_claims(
                event_key TEXT NOT NULL, revision INTEGER NOT NULL, discord_id INTEGER NOT NULL,
                wom_id INTEGER NOT NULL, rsn TEXT NOT NULL, item TEXT NOT NULL, archive_ref TEXT NOT NULL,
                submitted_at INTEGER NOT NULL, state TEXT NOT NULL CHECK(state IN ('pending','verified','denied')),
                reviewer INTEGER, reviewed_at INTEGER, reason TEXT,
                PRIMARY KEY(event_key,revision))""")
            db.execute("CREATE INDEX IF NOT EXISTS manual_achievement_pending ON manual_achievement_claims(state,submitted_at)")

    def _latest(self,db,key):
        db.row_factory=sqlite3.Row
        row=db.execute("SELECT * FROM manual_achievement_claims WHERE event_key=? ORDER BY revision DESC LIMIT 1",(key,)).fetchone()
        db.row_factory=None
        return dict(row) if row else None

    def submit(self,snapshot,did,item,images,*,now=None):
        now=int(time.time()) if now is None else now
        wid,rsn=primary(snapshot,did,now)
        key=event_key(did,item)
        with self.transaction() as db:
            old=self._latest(db,key)
            # Never rebind or present an existing claim as a duplicate on a
            # different primary, regardless of its review state.
            if old and old['wom_id']!=wid:
                raise ValueError("Primary changed; staff reconciliation required")
            if old and old['state']!='denied':
                return old,False
            revision=old['revision']+1 if old else 1
            ref=self._retain_in_transaction(db,key,revision,images)
            db.execute("INSERT INTO manual_achievement_claims VALUES (?,?,?,?,?,?,?,?, 'pending',NULL,NULL,NULL)",
                (key,revision,did,wid,rsn,item,ref,now))
            return self._latest(db,key),True

    def current(self,did):
        with self.transaction() as db:
            return {item:self._latest(db,event_key(did,item)) for item in ACHIEVEMENTS}

    def pending(self,*,exclude,limit=25):
        if not positive_int(exclude) or type(limit) is not int or not 1<=limit<=25:
            raise ValueError("Invalid queue scope")
        with self.transaction() as db:
            db.row_factory=sqlite3.Row
            return [dict(r) for r in db.execute("SELECT * FROM manual_achievement_claims WHERE state='pending' AND discord_id<>? ORDER BY submitted_at,event_key LIMIT ?",(exclude,limit))]

    def get_pending(self,key,revision):
        with self.transaction() as db:
            row=self._latest(db,key)
            if not row or row['state']!='pending' or row['revision']!=revision:
                raise ValueError("Claim is no longer pending")
            return row

    def decide(self,key,revision,*,reviewer,staff_ids,decision,reason,snapshot,now=None):
        now=int(time.time()) if now is None else now
        if not positive_int(reviewer) or reviewer not in staff_ids or decision not in ('verified','denied'):
            raise PermissionError("Independent staff review required")
        if not isinstance(reason,str) or len(reason)>500 or (decision=='denied' and not reason.strip()):
            raise ValueError("Denial reason required")
        row=self.get_pending(key,revision)
        if row['discord_id']==reviewer:
            raise PermissionError("No self-review")
        if decision=='verified':
            wid,_=primary(snapshot,row['discord_id'],now)
            if wid!=row['wom_id']:
                raise ValueError("Primary changed; staff reconciliation required")
        if not self.verify(key,revision,row['archive_ref']):
            raise ValueError("Archived proof unavailable")
        # Verify before the compare-and-set; archive is immutable and never purged.
        with self.transaction() as db:
            changed=db.execute("UPDATE manual_achievement_claims SET state=?,reviewer=?,reviewed_at=?,reason=? WHERE event_key=? AND revision=? AND state='pending'",
                (decision,reviewer,now,reason.strip(),key,revision)).rowcount
            if changed!=1:
                raise ValueError("Claim already reviewed")
            return self._latest(db,key)

    def verified_for_migration(self,snapshot,*,now=None):
        """Read-only verified proof candidates; not ledger balances or rank grants."""
        now=int(time.time()) if now is None else now
        with self.transaction() as db:
            db.row_factory=sqlite3.Row
            rows=[dict(r) for r in db.execute("SELECT * FROM manual_achievement_claims WHERE state='verified' ORDER BY event_key")]
        result=[]
        for row in rows:
            try:
                wid,_=primary(snapshot,row['discord_id'],now)
                if (wid!=row['wom_id'] or row['reviewer']==row['discord_id']
                        or not positive_int(row['reviewer']) or row['item'] not in ACHIEVEMENTS
                        or row['event_key']!=event_key(row['discord_id'],row['item'])
                        or not self.verify(row['event_key'],row['revision'],row['archive_ref'])):
                    continue
                result.append({**row,'candidate_cp':ACHIEVEMENTS[row['item']][1],'diagnostic_only':True})
            except ValueError:
                continue
        return result


def read_manual_migration(path,snapshot,*,now,verified_refs=None):
    """Query-only readback of the latest claim revision and retained proof.

    Returns only current eligible owners' claim states. No proof bytes, archive
    pointers, reviewer IDs, or names leave the default return. An explicit
    private collector may retain verified immutable archive references for execution.
    Missing files and
    schema failures are errors rather than an empty/complete inventory.
    """
    import json
    from pathlib import Path
    from contributions_evidence_archive import Screenshot,image_digest,MAX_IMAGES,MAX_IMAGE_BYTES
    if (not isinstance(snapshot,MembershipSnapshot) or type(now) is not int
            or not 0<=now-snapshot.generated_at<=MAX_AGE_SECONDS):
        raise ValueError("Fresh membership required")
    if verified_refs is not None and (type(verified_refs) is not dict or verified_refs):
        raise ValueError("Empty private proof reference collector required")
    path=Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("Existing private achievement archive required")
    db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)
    db.row_factory=sqlite3.Row
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        rows=db.execute("""SELECT c.* FROM manual_achievement_claims c
            JOIN (SELECT event_key,MAX(revision) revision FROM manual_achievement_claims GROUP BY event_key) latest
            ON latest.event_key=c.event_key AND latest.revision=c.revision
            ORDER BY c.event_key LIMIT 2001""").fetchall()
        if len(rows)>2000:
            raise ValueError("Achievement archive exceeds bounded readback")
        result={}
        for row in rows:
            did,item=row["discord_id"],row["item"]
            if did not in snapshot.active_members|snapshot.active_trials:
                continue
            if item not in ACHIEVEMENTS or row["event_key"]!=event_key(did,item):
                raise ValueError("Invalid canonical claim identity")
            states=result.setdefault(did,{})
            if item in states:
                raise ValueError("Duplicate canonical claim")
            status="held"
            try:
                wid,_=primary(snapshot,did,now)
                if wid!=row["wom_id"] or not positive_int(row["revision"]):
                    raise ValueError("Primary or revision mismatch")
                if row["state"] in ("pending","denied"):
                    status=row["state"]
                elif (row["state"]=="verified" and positive_int(row["reviewer"])
                        and row["reviewer"]!=did and positive_int(row["submitted_at"])
                        and positive_int(row["reviewed_at"])
                        and row["submitted_at"]<=row["reviewed_at"]<=now):
                    manifest=db.execute("SELECT archive_ref,digests FROM evidence_manifests WHERE event_key=? AND revision=?",
                        (row["event_key"],row["revision"])).fetchone()
                    if manifest is None or manifest["archive_ref"]!=row["archive_ref"]:
                        raise ValueError("Missing proof")
                    digests=json.loads(manifest["digests"])
                    if (not isinstance(digests,list) or not 1<=len(digests)<=MAX_IMAGES
                            or any(not isinstance(d,str) or len(d)!=64 for d in digests)
                            or len(set(digests))!=len(digests)
                            or EvidenceArchive._manifest(row["event_key"],row["revision"],digests)!=row["archive_ref"]):
                        raise ValueError("Invalid proof manifest")
                    for digest in digests:
                        blob=db.execute("SELECT media_type,data FROM evidence_blobs WHERE digest=? AND length(data) BETWEEN 1 AND ?",(digest,MAX_IMAGE_BYTES)).fetchone()
                        if blob is None or image_digest(Screenshot(blob["media_type"],blob["data"]))!=digest:
                            raise ValueError("Missing or corrupt proof")
                    status="verified"
                    if verified_refs is not None:
                        verified_refs[row["event_key"]]=row["archive_ref"]
            except (ValueError,TypeError):
                status="held"
            states[item]=status
        return result
    finally:
        db.close()


