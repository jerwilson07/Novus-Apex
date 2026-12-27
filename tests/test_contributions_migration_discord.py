import copy
import json
from datetime import datetime, timezone, timedelta
from unittest import IsolatedAsyncioTestCase
from importlib.util import find_spec
from contributions_migration_discord import configuration, parse_json, MigrationReview
from contributions_migration_executor import digest
from contributions_policy import stamp
from test_contributions_migration_authorization import Guild
import test_contributions_migration_executor as fixture

class MigrationDiscordTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.fx=fixture.MigrationExecutorTests()
        self.fx.setUp(); self.addCleanup(self.fx.doCleanups)
        self.guild=Guild()
        self.policy=copy.deepcopy(self.fx.policy)
        self.policy["transition"].update(grandfather=False,preserve_tenure=True,require_cp_all_membership_ranks=True)
        self.env={"CP_MIGRATION_REVIEW_ENABLED":"true",
                  "CP_MIGRATION_REVIEW_FINGERPRINT":self.fx.manifest["fingerprint"],
                  "CP_MIGRATION_APPROVED_POLICY_DIGEST":digest(self.policy),
                  "CP_MIGRATION_SIGNING_KEY":"0123456789abcdef"*4,
                  "CP_MIGRATION_APPROVED_POLICY_JSON":json.dumps(self.policy),
                  "CP_MIGRATION_CUTOFF":stamp(datetime.now(timezone.utc)-timedelta(days=1))}
        self.review=configuration(self.env)
    async def test_sign_and_defer_without_writes(self):
        ticket=await self.review.staff(self.guild.interaction(91),self.fx.manifest,"all-except-own","REVIEW")
        final=await self.review.council(self.guild.interaction(90),self.fx.manifest,[ticket],"defer-all-held","AUTHORIZE")
        self.assertEqual(final["payload"]["body"]["deferred_placement_ids"],[20])
        self.fx.assert_baseline()
    async def test_self_excluded_and_partial_requires_second_review(self):
        ticket=await self.review.staff(self.guild.interaction(10),self.fx.manifest,"all-except-own","REVIEW")
        self.assertEqual(len(ticket["payload"]["body"]["receipt_keys"]),16)
        with self.assertRaises(ValueError):
            await self.review.council(self.guild.interaction(90),self.fx.manifest,[ticket],"defer-all-held","AUTHORIZE")
        own=[r["event_key"] for r in self.fx.recs if r["discord_id"]==10]
        second=await self.review.staff(self.guild.interaction(91),self.fx.manifest,own,"REVIEW")
        await self.review.council(self.guild.interaction(90),self.fx.manifest,[ticket,second],"defer-all-held","AUTHORIZE")
        self.fx.assert_baseline()
    async def test_reject_wrong_roles_and_unpinned_manifest(self):
        with self.assertRaises(PermissionError):
            await self.review.staff(self.guild.interaction(20),self.fx.manifest,"all-except-own","REVIEW")
        modified=copy.deepcopy(self.fx.manifest)
        modified["simulation"]["summary"]["proposed_cp"]+=1
        modified["fingerprint"]=digest(modified["simulation"])
        with self.assertRaises(ValueError):
            await self.review.staff(self.guild.interaction(91),modified,"all-except-own","REVIEW")
        with self.assertRaises(ValueError):
            await self.review.staff(self.guild.interaction(91),self.fx.manifest,"all-except-own","yes")
        self.fx.assert_baseline()
    def test_default_and_policy_guards(self):
        self.assertIsNone(configuration({}))
        for patch in ({"CP_MIGRATION_APPROVED_POLICY_DIGEST":"a"*64},
                      {"CP_MIGRATION_SIGNING_KEY":"a"*64},
                      {"OTHER_SECRET":self.env["CP_MIGRATION_SIGNING_KEY"]}):
            with self.assertRaises(ValueError): configuration({**self.env,**patch})
        with self.assertRaises(ValueError): parse_json(b'{"a":1,"a":2}')
    def test_draft_preserves_tenure_requires_points_without_activation(self):
        self.assertFalse(self.fx.draft["approved"])
        self.assertFalse(any(self.fx.draft["activation"].values()))
        transition=self.fx.draft["transition"]
        self.assertFalse(transition["grandfather"])
        self.assertTrue(transition["preserve_tenure"])
        self.assertTrue(transition["require_cp_all_membership_ranks"])

    def test_discord_registration_if_dependency_available(self):
        if find_spec("discord") is None:
            self.skipTest("discord.py not installed in local rehearsal")
        import discord
        from discord import app_commands
        from contributions_migration_discord import install
        from contributions_policy import GUILD_ID
        client=discord.Client(intents=discord.Intents.none())
        tree=app_commands.CommandTree(client)
        self.assertFalse(install(tree,{}))
        self.assertTrue(install(tree,self.env))
        group=tree.get_command("migrationreview",guild=discord.Object(id=GUILD_ID))
        self.assertEqual({c.name for c in group.commands},{"staff","council","check"})
        self.assertIsNone(tree.get_command("migrationreview"))

    async def test_check_partial_then_complete_without_manual_json_edit(self):
        first=await self.review.staff(self.guild.interaction(10),self.fx.manifest,"all-except-own","REVIEW")
        partial=await self.review.check(self.guild.interaction(90),self.fx.manifest,[first])
        self.assertEqual(partial["covered"],16)
        self.assertEqual(partial["missing"],sorted(r["event_key"] for r in self.fx.recs if r["discord_id"]==10))
        second=await self.review.staff(self.guild.interaction(91),self.fx.manifest,partial["missing"],"REVIEW")
        complete=await self.review.check(self.guild.interaction(90),self.fx.manifest,[[first],second])
        self.assertEqual(complete["covered"],32)
        self.assertEqual(complete["missing"],[])
        self.assertEqual(complete["reviews"],[first,second])
        await self.review.council(self.guild.interaction(90),self.fx.manifest,complete["reviews"],"defer-all-held","AUTHORIZE")
        self.fx.assert_baseline()

    async def test_check_rejects_overlap_tamper_or_lost_staff_access(self):
        first=await self.review.staff(self.guild.interaction(91),self.fx.manifest,"all-except-own","REVIEW")
        with self.assertRaises(PermissionError):
            await self.review.check(self.guild.interaction(90),self.fx.manifest,[first,first])
        tampered=copy.deepcopy(first)
        tampered["payload"]["body"]["receipt_keys"].pop()
        with self.assertRaises(PermissionError):
            await self.review.check(self.guild.interaction(90),self.fx.manifest,[tampered])
        with self.assertRaises(PermissionError):
            await self.review.check(self.guild.interaction(20),self.fx.manifest,[first])
        self.guild.roles[91]=set()
        with self.assertRaises(PermissionError):
            await self.review.check(self.guild.interaction(90),self.fx.manifest,[first])
        self.fx.assert_baseline()
