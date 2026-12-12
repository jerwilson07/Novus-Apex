import unittest
from datetime import datetime, timezone
from copy import deepcopy
from contributions_membership import decode_snapshot, membership_url
from contributions_party import preview_allocation
from contributions_policy import GUILD_ID

NOW = datetime(2026,12,12,18,tzinfo=timezone.utc)
DOC = {"schema_version":1,"guild_id":GUILD_ID,"group_id":25802,
       "generated_at":int(NOW.timestamp()),"complete":True,
       "roster":[{"wom_id":1,"rsn":"Main"},{"wom_id":2,"rsn":"Alt"},
                 {"wom_id":3,"rsn":"Former"},{"wom_id":4,"rsn":"Unknown"}],
       "links":[{"wom_id":1,"discord_id":101,"primary":True},
                {"wom_id":2,"discord_id":101,"primary":False}],
       "active_discord_ids":[101],"ineligible_wom_ids":[3]}

class MembershipTests(unittest.TestCase):
    def test_verified_snapshot_preview(self):
        snapshot=decode_snapshot(DOC,NOW)
        evidence={"rsn":"Alt","party_status":"reported","party":["Alt","Former","Guest"]}
        result=preview_allocation(evidence,300_000_000,snapshot,NOW,party_verified=True)
        self.assertEqual(result.status,"preview")
        self.assertEqual(result.shares[0].discord_id,101)
        self.assertEqual(result.shares[0].gp,100_000_000)
        self.assertEqual(result.uncredited_gp,200_000_000)
        evidence["party"].append("Unknown")
        self.assertEqual(preview_allocation(evidence,300_000_000,snapshot,NOW,party_verified=True).status,"membership_unresolved")

    def test_scope_and_freshness(self):
        for change in ({"group_id":1},{"complete":False},{"generated_at":int(NOW.timestamp())-901},
                       {"generated_at":int(NOW.timestamp())+1},{"schema_version":True}):
            with self.assertRaises(ValueError):
                decode_snapshot(dict(DOC,**change),NOW)

    def test_conflicting_links(self):
        for change in ({"ineligible_wom_ids":[1]}, {"active_discord_ids":[101,999]},
                       {"links":[DOC["links"][1]]},{"links":DOC["links"]+[DOC["links"][0]]}):
            with self.assertRaises(ValueError):
                decode_snapshot(dict(DOC,**change),NOW)

    def test_only_private_origin(self):
        self.assertEqual(membership_url("http://novus-sync.railway.internal:8091"),
                         "http://novus-sync.railway.internal:8091/contributions/membership")
        for url in ("https://example.com:443","http://localhost:8091",
                    "http://novus-sync.railway.internal:8091/other",
                    "http://user@novus-sync.railway.internal:8091",
                    "http://novus-sync.railway.internal"):
            with self.assertRaises(ValueError):
                membership_url(url)
