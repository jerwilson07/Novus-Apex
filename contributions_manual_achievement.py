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
    "ancient fabric": ("Ancient fabric (Pete Kayer)",50,"Final challenge completion, Ancient fabric or imbued ancient cape."),
    "radiant oathplate": ("Radiant oathplate",200,"Completed Purifying sigil or verified radiant armour; not individual sigil fragments."),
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
    return f"achievement:{item.replace(' ','_')}:{did}"


class AchievementClaims(EvidenceArchive):
    def __init__(self,path,**kwargs):
        super().__init__(path,**kwargs)
        policy=load_draft()
        for item,(_,points,_) in ACHIEVEMENTS.items():
            if policy['fixed_points'].get(item)!=points or item not in policy['transition']['retroactive_achievement_keys']:
                raise ValueError("Manual achievement policy drift")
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
            if old and old['state']!='denied':
                return old,False
            # Never rebind an existing achievement to a different account.
            if old and old['wom_id']!=wid:
                raise ValueError("Primary changed; staff reconciliation required")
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
