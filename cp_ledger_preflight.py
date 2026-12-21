"""Non-mutating check of existing reviewed CP storage; absence is not zero CP."""
from contextlib import closing
from pathlib import Path
import os
import sqlite3
from contributions_review_ledger import current_points_view_matches

REQUIRED={
    "reviewed_points":{"event_key","discord_id","category","direction","points","revision","occurred_at","policy_version"},
    "reviewed_proposals":{"event_key","revision","evidence_ref"},
    "reviewed_unlock_acquisitions":{"event_key","revision","acquired_at","evidence_ref"},
    "reviewed_submissions":{"event_key","state","revision"},
    "reviewed_rejoin_episodes":{"discord_id","wom_id","departed_at","rejoined_at","resets","evidence_ref"},
    "reviewed_departure_resets":{"discord_id","wom_id","departed_at","verified_at","evidence_ref","reason"},
}

def inspect_ledger(root=Path("/data"),*,require_mount=True):
    root=Path(root)
    if require_mount and not os.path.ismount(root):
        return {"status":"persistent_volume_unverified"}
    directory=root/"clan_points"
    path=directory/"review.sqlite3"
    if directory.is_symlink() or path.is_symlink():
        return {"status":"unsafe_path"}
    if not path.is_file():
        return {"status":"ledger_absent"}
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=2)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            for table,columns in REQUIRED.items():
                actual={row[1] for row in db.execute("PRAGMA table_info("+table+")")}
                if not columns<=actual:
                    if (table=="reviewed_departure_resets" and not actual
                            and current_points_view_matches(db,legacy=True)):
                        return {"status":"departure_schema_upgrade_required"}
                    return {"status":"schema_incomplete"}
            if not current_points_view_matches(db):
                return {"status":"reset_view_incompatible"}
            count=db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0]
            return {"status":"readable_schema","reviewed_point_rows":count}
    except (sqlite3.Error,OSError):
        return {"status":"ledger_unavailable"}

