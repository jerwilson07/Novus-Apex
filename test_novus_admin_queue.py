import json
import unittest
from datetime import datetime, timezone

from novus_admin_queue import ACTIONS, authorized, latest_entries


class AuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.activated = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
        self.issue = {"id": 12, "number": 3, "state": "open",
                      "user": {"id": 123}, "title": "novus-admin: apex.health",
                      "body": "", "created_at": "2026-12-02T12:01:00Z"}

    def test_allowlist(self):
        for title in ACTIONS:
            self.assertTrue(authorized(dict(self.issue, title=title), 123, self.activated))

    def test_reject_untrusted_or_old(self):
        for changes in (
            {"user": {"id": 321}}, {"user": None}, {"body": "arbitrary argument"},
            {"title": "novus-admin: shell"}, {"state": "closed"},
            {"created_at": "2026-12-02T11:59:59Z"}, {"pull_request": {}},
            {"created_at": "invalid"}, {"number": -1},
        ):
            self.assertFalse(authorized(dict(self.issue, **changes), 123, self.activated))


class LatestEntriesTests(unittest.TestCase):
    def test_deduplicate_latest_timestamp(self):
        rows = [
            ("a", "vecs", "12/01/2026 13:00:00", json.dumps({"rsn": "Vecs", "pvm_rating": "8"})),
            ("b", "vecs", "12/02/2026 13:00:00", json.dumps({"rsn": "Vecs", "pvm_rating": "9"})),
            ("c", "other", "12/01/2026 09:00:00", json.dumps({"rsn": "Other"})),
        ]
        self.assertEqual(latest_entries(rows), [{"rsn": "Vecs", "pvm_rating": "9"}, {"rsn": "Other"}])


if __name__ == "__main__":
    unittest.main()
