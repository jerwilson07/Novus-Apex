import unittest
from datetime import datetime,timezone
from cp_vecs_profile_pilot import validate_snapshot,simulate,FixtureLedger
from contributions_policy import GUILD_ID
from contributions_membership import GROUP_ID

class VecsRankPilotTests(unittest.TestCase):
    def test_actual_renderer_and_isolated_fixture(self):
        now=datetime.now(timezone.utc)
        snapshot,did=validate_snapshot({"nonce":"x","snapshot":{"schema_version":2,"guild_id":GUILD_ID,
            "group_id":GROUP_ID,"generated_at":int(now.timestamp()),"complete":True,
            "roster":[{"wom_id":2,"rsn":"vecs"}],"links":[{"wom_id":2,"discord_id":1,"primary":True}],
            "active_discord_ids":[1],"trial_discord_ids":[],"ineligible_wom_ids":[],
            "rank_evidence":[{"discord_id":1,"current_rank":"inquisitor","completed_months":3,"held_skill_ranks":[]}]}}, "x")
        ledger=FixtureLedger()
        try:
            result=simulate(snapshot,did,ledger,now=now,avatar_url="https://example.invalid/avatar.png")
            self.assertEqual(result["actual_ledger"]["Clan Points"],"**0 CP**")
            self.assertEqual(result["simulation_only_1650_cp"]["Clan Points"],"**1,650 CP**")
            self.assertTrue(result["avatar_included"])
            self.assertFalse(result["live_rank_command_registered"])
            self.assertEqual(ledger.db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)
        finally:
            ledger.close()
