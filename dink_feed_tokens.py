"""Revocable, per-account pilot tokens. No public enrollment endpoint.

Tokens authorize a particular stable WOM account, not the truth of a client event.
Only a trusted enrollment workflow should call issue/revoke.
"""
import hashlib
import hmac
import re
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path


class AccountTokens:
    def __init__(self, path, *, key):
        self.path = Path(path)
        if self.path.name != "dink_feed_tokens.sqlite3":
            raise ValueError("Dedicated token database required")
        if not isinstance(key, bytes) or len(key) < 32:
            raise ValueError("Private token key required")
        self.key = key
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS tokens (wom_id INTEGER PRIMARY KEY, digest TEXT NOT NULL UNIQUE)")

    def _digest(self, token):
        return hmac.new(self.key, token.encode("ascii"), hashlib.sha256).hexdigest()

    def issue(self, wom_id):
        if type(wom_id) is not int or not 0 < wom_id < 2**63:
            raise ValueError("Stable WOM ID required")
        token = secrets.token_urlsafe(32)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO tokens VALUES (?,?) ON CONFLICT(wom_id) DO UPDATE SET digest=excluded.digest",
                       (wom_id, self._digest(token)))
        return token

    def resolve(self, token):
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", token):
            return None
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT wom_id FROM tokens WHERE digest=?", (self._digest(token),)).fetchone()
        return row[0] if row else None

    def revoke(self, wom_id):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM tokens WHERE wom_id=?", (wom_id,))
