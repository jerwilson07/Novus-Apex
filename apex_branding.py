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

DEFAULT_ACCENT = 0xEAC17B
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
