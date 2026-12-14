"""Deployment-backed, bounded Apex Top 10 branding.

The Git manifest is the desired state, not executable input. Revisions are
monotonic and immutable. Restoring old colors requires a new revision.
Invalid/stale manifests retain the last accepted revision. No network access.
"""
import json
import logging
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from novus_brand_palette import CHAMPAGNE

DEFAULT_ACCENT = CHAMPAGNE
log = logging.getLogger(__name__)


def parse_manifest(path):
    raw = Path(path).read_bytes()
    if len(raw) > 4096:
        raise ValueError("Manifest too large")
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate manifest key")
            result[key] = value
        return result
    data = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(data, dict) or set(data) != {"revision", "top10_accent"}:
        raise ValueError("Unsupported branding manifest schema")
    revision, color = data["revision"], data["top10_accent"]
    if type(revision) is not int or not 0 <= revision <= 2147483647:
        raise ValueError("Invalid branding revision")
    if not isinstance(color, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
        raise ValueError("Invalid Top 10 accent")
    return revision, int(color[1:], 16)


def load_branding(database, manifest):
    with closing(sqlite3.connect(database, timeout=15)) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS apex_branding_revisions (
            revision INTEGER PRIMARY KEY,
            accent INTEGER NOT NULL CHECK(accent BETWEEN 0 AND 16777215),
            accepted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        conn.execute("INSERT OR IGNORE INTO apex_branding_revisions(revision,accent) VALUES(0,?)",
                     (DEFAULT_ACCENT,))
        conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute("SELECT revision,accent FROM apex_branding_revisions ORDER BY revision DESC LIMIT 1").fetchone()
        try:
            proposed = parse_manifest(manifest)
            if proposed[0] < current[0] or (proposed[0] == current[0] and proposed != current):
                raise ValueError("Stale or conflicting branding revision")
            if proposed[0] > current[0]:
                conn.execute("INSERT INTO apex_branding_revisions(revision,accent) VALUES(?,?)",proposed)
                current = proposed
        except (OSError, ValueError, TypeError):
            log.warning("Apex branding manifest rejected; retaining revision %s",current[0])
        return current


def live_accent(database, *, expected_revision=None, color=None, actor_id=None, reason=None):
    """Read or atomically update the accepted branding revision without restarting.

    The caller must freshly authorize Founder/Council before writing. Live
    revisions share the deployment revision sequence, so stale Git manifests
    cannot silently undo a live update.
    """
    with closing(sqlite3.connect(database, timeout=15)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute(
            "SELECT revision,accent FROM apex_branding_revisions ORDER BY revision DESC LIMIT 1"
        ).fetchone()
        if current is None:
            raise ValueError("Branding storage not initialized")
        if color is None:
            return current
        if type(expected_revision) is not int or expected_revision != current[0]:
            raise ValueError("Branding revision changed; check status and retry")
        if not isinstance(color, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
            raise ValueError("Use a six-digit hexadecimal color")
        if not re.fullmatch(r"[1-9][0-9]{16,19}", str(actor_id)):
            raise ValueError("A valid staff ID is required")
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 200 or any(ord(c) < 32 for c in reason):
            raise ValueError("A brief single-line audit reason is required")
        accent = int(color[1:], 16)
        if accent == current[1]:
            return current
        if current[0] >= 2147483647:
            raise ValueError("Branding revision limit reached")
        updated = (current[0] + 1, accent)
        conn.execute("""CREATE TABLE IF NOT EXISTS apex_branding_live_audit (
            revision INTEGER PRIMARY KEY, actor_id TEXT NOT NULL,
            reason TEXT NOT NULL, changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        conn.execute("INSERT INTO apex_branding_revisions(revision,accent) VALUES(?,?)", updated)
        conn.execute("INSERT INTO apex_branding_live_audit(revision,actor_id,reason) VALUES(?,?,?)",
                     (updated[0], str(actor_id), reason.strip()))
        return updated
