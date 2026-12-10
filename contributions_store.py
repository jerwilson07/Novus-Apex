"""Durable, silent contribution observations and immutable point awards.

Use a separate SQLite database on the existing persistent volume. No PB or Bingo
tables are touched. The runtime caller must validate the webhook, parser and
member identity before recording. Scoring is disabled by default.
"""
import sqlite3
from contextlib import contextmanager

from contributions_policy import (DropEnvelope, DropCandidate, VerifiedIdentity,
    Award, DisabledScoring, month_bounds, normalize_rsn, stamp, positive_int)

class ContributionsStore:
    def __init__(self, path):
        self.path = str(path)
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS contribution_observations_v1 (
                event_key TEXT PRIMARY KEY,
                webhook_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
                occurred_at TEXT NOT NULL, rsn TEXT NOT NULL,
                item_id INTEGER NOT NULL, quantity INTEGER NOT NULL,
                category TEXT NOT NULL, discord_id INTEGER, wom_id INTEGER,
                state TEXT NOT NULL CHECK(state IN ('unresolved','observed','awarded')),
                UNIQUE(webhook_id,message_id,event_key)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS contribution_awards_v1 (
                event_key TEXT PRIMARY KEY REFERENCES contribution_observations_v1(event_key),
                discord_id INTEGER NOT NULL, category TEXT NOT NULL,
                occurred_at TEXT NOT NULL, points INTEGER NOT NULL CHECK(points>0),
                policy_version TEXT NOT NULL
            )""")
            db.execute("""CREATE INDEX IF NOT EXISTS contribution_awards_member_v1
                ON contribution_awards_v1(discord_id,occurred_at)""")

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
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

    def observe(self, envelope, candidate, identity, *, allowed_webhooks,
                start_at, scoring=None, award_enabled=False):
        """Record only normalized evidence from an explicitly trusted source.

        Unresolved identities receive no points. Duplicate events do not change
        existing records, even if reposted or replayed with a new message ID.
        No backdating or retroactive rescoring is implied.
        """
        if not isinstance(envelope, DropEnvelope) or not envelope.trusted(allowed_webhooks,start_at):
            return "ignored"
        if not isinstance(candidate, DropCandidate):
            raise TypeError("Expected normalized drop evidence")
        eligible = isinstance(identity, VerifiedIdentity) and identity.eligible()
        key = "dink:" + candidate.event_key
        occurred = stamp(envelope.created_at)
        with self.transaction() as db:
            existing = db.execute("SELECT 1 FROM contribution_observations_v1 WHERE event_key=?", (key,)).fetchone()
            if existing:
                return "duplicate"
            state = "observed" if eligible else "unresolved"
            db.execute("""INSERT INTO contribution_observations_v1
                (event_key,webhook_id,message_id,occurred_at,rsn,item_id,quantity,category,discord_id,wom_id,state)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (key,envelope.webhook_id,envelope.message_id,occurred,normalize_rsn(candidate.rsn),
                 candidate.item_id,candidate.quantity,candidate.category,
                 identity.discord_id if eligible else None,identity.wom_id if eligible else None,state))
            award = (scoring or DisabledScoring()).evaluate(candidate) if eligible and award_enabled else None
            if award is not None:
                if not isinstance(award,Award):
                    raise ValueError("Invalid scoring result")
                db.execute("""INSERT INTO contribution_awards_v1
                    (event_key,discord_id,category,occurred_at,points,policy_version)
                    VALUES (?,?,?,?,?,?)""",
                    (key,identity.discord_id,candidate.category,occurred,award.points,award.policy_version))
                db.execute("UPDATE contribution_observations_v1 SET state='awarded' WHERE event_key=?", (key,))
                return "awarded"
            return state

    def profile(self, discord_id, *, now=None):
        if not positive_int(discord_id):
            raise ValueError("Invalid Discord ID")
        clause, args = "", [discord_id]
        if now is not None:
            clause = " AND occurred_at>=? AND occurred_at<?"
            args.extend(month_bounds(now))
        with self.transaction() as db:
            rows = db.execute("""SELECT category,SUM(points) AS points
                FROM contribution_awards_v1 WHERE discord_id=?""" + clause +
                " GROUP BY category ORDER BY category", args).fetchall()
        by_category = {r["category"]:r["points"] for r in rows}
        return {"points":sum(by_category.values()),"categories":by_category}

    def standings(self, eligible_discord_ids, *, now=None, limit=25):
        """Rank only caller-verified active members, with shared ranks for ties."""
        if type(limit) is not int or not 1<=limit<=100:
            raise ValueError("Invalid standings limit")
        eligible = set(eligible_discord_ids)
        if any(not positive_int(value) for value in eligible):
            raise ValueError("Invalid eligible member ID")
        clause, args = "", []
        if now is not None:
            clause = " WHERE occurred_at>=? AND occurred_at<?"
            args.extend(month_bounds(now))
        with self.transaction() as db:
            rows = db.execute("""SELECT discord_id,SUM(points) AS points FROM contribution_awards_v1""" +
                clause + " GROUP BY discord_id ORDER BY points DESC,discord_id", args).fetchall()
        result, previous, rank = [], None, 0
        for row in rows:
            if row["discord_id"] not in eligible:
                continue
            if row["points"] != previous:
                rank = len(result)+1
            result.append({"rank":rank,"discord_id":row["discord_id"],"points":row["points"]})
            previous = row["points"]
        return [r for r in result if r["rank"]<=limit]
