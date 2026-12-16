"""Close verified duplicate submissions without replacing canonical evidence."""
import asyncio
from contextlib import closing
from datetime import datetime,timezone
import sqlite3
import discord
from contributions_policy import positive_int,DROPS_CHANNEL_ID
from contributions_drop_publisher import check_channel
from contributions_final_review import identity,missing_message

class DuplicateCleanup:
    def __init__(self,review,ledger):
        self.review=review
        self.ledger=ledger
        self.path=review.intake.path
        with closing(sqlite3.connect(self.path,timeout=15)) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS manual_intake_duplicate_links (
                intake_id INTEGER NOT NULL,revision INTEGER NOT NULL,event_key TEXT NOT NULL,
                actor_id INTEGER NOT NULL,created_at TEXT NOT NULL,
                cleanup_state TEXT NOT NULL CHECK(cleanup_state IN ('pending','done')),
                PRIMARY KEY(intake_id,revision))""")
    def record(self,intake_id,revision,event_key,actor_id):
        if not all(positive_int(v) for v in (intake_id,revision,actor_id)):
            raise ValueError("Invalid duplicate proof identity")
        from contributions_drop_ledger_bridge import verified_intake
        evidence,owner,_,digest=verified_intake(self.review,intake_id,actor_id,{actor_id},revision)
        key=evidence["claim"]["item_key"]
        with self.ledger.transaction() as db:
            canonical=db.execute("""SELECT p.evidence_ref,s.submitter,s.state
                FROM reviewed_submissions s JOIN reviewed_proposals p
                ON s.event_key=p.event_key AND s.revision=p.revision WHERE s.event_key=?""",(event_key,)).fetchone()
            if not canonical:
                raise ValueError("Canonical proposal unavailable")
            prefix="manual-drop:" if key.startswith("item:") else "pet-proof:manual:" if key.startswith("pet:") else "achievement-proof:manual:"
            if canonical[0]==f"{prefix}{intake_id}:{revision}:{digest}":
                raise ValueError("Cannot close original canonical proof")
            if key.startswith("item:"):
                sources=[f"manual:{intake_id}:{key[5:]}"]
                with closing(sqlite3.connect(self.path,timeout=15)) as intake:
                    if intake.execute("SELECT 1 FROM sqlite_master WHERE name='dink_intake_sources'").fetchone():
                        sources.extend(f"dink:{r[0]}:{r[1]}" for r in intake.execute(
                            "SELECT record_id,item_id FROM dink_intake_sources WHERE intake_id=? AND state='staged'",(intake_id,)))
                valid=any(db.execute("SELECT 1 FROM canonical_drop_sources WHERE source_ref=? AND event_key=? AND attestor_id=?",(source,event_key,actor_id)).fetchone() for source in sources)
            elif key.startswith("pet:"):
                sources=[f"manual:{intake_id}"]
                with closing(sqlite3.connect(self.path,timeout=15)) as intake:
                    if intake.execute("SELECT 1 FROM sqlite_master WHERE name='dink_personal_sources'").fetchone():
                        sources.extend(f"dink:{r[0]}" for r in intake.execute(
                            "SELECT record_id FROM dink_personal_sources WHERE intake_id=? AND state='staged'",(intake_id,)))
                valid=any(db.execute("SELECT 1 FROM pet_acquisition_sources WHERE source_ref=? AND event_key=? AND attestor_id=?",(source,event_key,actor_id)).fetchone() for source in sources)
            else:
                from contributions_achievement_review import achievement_key
                valid=canonical[1]==owner and event_key==achievement_key(owner,key.removeprefix("reward:"))
            if not valid:
                raise ValueError("Verified canonical source linkage required")
        with closing(sqlite3.connect(self.path,timeout=15)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            binding=db.execute("SELECT message_id FROM manual_intake_cards WHERE intake_id=? AND revision=?",(intake_id,revision)).fetchone()
            if binding:
                with self.ledger.transaction() as ledger:
                    if ledger.execute("SELECT 1 FROM reviewed_message_bindings WHERE message_id=?",(binding[0],)).fetchone():
                        raise ValueError("Cannot close a final review card")
            row=db.execute("SELECT event_key,actor_id FROM manual_intake_duplicate_links WHERE intake_id=? AND revision=?",(intake_id,revision)).fetchone()
            if row:
                if row!=(event_key,actor_id):
                    raise ValueError("Conflicting duplicate link")
                return False
            db.execute("INSERT INTO manual_intake_duplicate_links VALUES (?,?,?,?,?,'pending')",
                (intake_id,revision,event_key,actor_id,datetime.now(timezone.utc).isoformat()))
            return True
    def pending(self,limit=50):
        with closing(sqlite3.connect(self.path,timeout=15)) as db:
            return db.execute("""SELECT d.intake_id,d.revision,c.channel_id,c.message_id,c.bot_id
                FROM manual_intake_duplicate_links d JOIN manual_intake_cards c USING(intake_id,revision)
                WHERE d.cleanup_state='pending' ORDER BY c.message_id LIMIT ?""",(limit,)).fetchall()
    async def recover(self,channel,bot):
        check_channel(channel)
        removed=[]
        unresolved=[]
        for ident,rev,cid,mid,bid in await asyncio.to_thread(self.pending):
            try:
                if bot.user is None or (cid,bid)!=(channel.id,bot.user.id):
                    raise ValueError("Unexpected card binding")
                with self.ledger.transaction() as db:
                    if db.execute("SELECT 1 FROM reviewed_message_bindings WHERE message_id=?",(mid,)).fetchone():
                        raise ValueError("Final review card must be preserved")
                message=await channel.fetch_message(mid)
                if identity(message)!=(cid,mid,bid):
                    raise ValueError("Unexpected duplicate card")
                await message.delete()
            except discord.NotFound as exc:
                if not missing_message(exc):
                    unresolved.append(mid)
                    continue
            except Exception:
                unresolved.append(mid)
                continue
            with closing(sqlite3.connect(self.path,timeout=15)) as db,db:
                db.execute("UPDATE manual_intake_duplicate_links SET cleanup_state='done' WHERE intake_id=? AND revision=?",(ident,rev))
            removed.append(mid)
        return {"removed":removed,"unresolved":unresolved}
