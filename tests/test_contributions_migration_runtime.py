from unittest import TestCase
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
import json
from datetime import datetime,timezone,timedelta
from contributions_migration_runtime import validate_environment,validate_recovery,existing_ledger,existing_archive,install,WRITERS
from contributions_migration_executor import digest
from contributions_policy import stamp

class MigrationRuntimeTests(TestCase):
    def setUp(self):
        self.policy=json.loads((Path(__file__).parent.parent/"contributions_ranking_draft.json").read_text())
        self.policy.update(approved=True,version="approved-fixture-only")
        self.policy["activation"].update(award=True,promote=True)
        self.env={"CP_MIGRATION_EXECUTION_ENABLED":"true","CP_MIGRATION_MAINTENANCE":"true",
                  "CP_MIGRATION_REVIEW_ENABLED":"true","CP_MIGRATION_REVIEW_FINGERPRINT":"a"*64,
                  "CP_MIGRATION_APPROVED_POLICY_DIGEST":digest(self.policy),
                  "CP_MIGRATION_SIGNING_KEY":"0123456789abcdef"*4,
                  "CP_MIGRATION_APPROVED_POLICY_JSON":json.dumps(self.policy),
                  "CP_MIGRATION_CUTOFF":stamp(datetime.now(timezone.utc)-timedelta(days=1)),
                  "CP_MIGRATION_EXECUTOR_READ_TOKEN":"1234567890abcdef"*4,
                  "NOVUS_RECOVERY_SCOPE":"a"*64,"NOVUS_RECOVERY_TOKEN":"b"*64,
                  "NOVUS_RECOVERY_KEY":"c"*64,"NOVUS_RECOVERY_EXCHANGE_ENABLED":"false"}
        self.attestation={"manifest_fingerprint":self.env["CP_MIGRATION_REVIEW_FINGERPRINT"],
                          "policy_digest":digest(self.policy),"verified_at":stamp(datetime.now(timezone.utc)),
                          "apex_backup_ref":"sha256:"+"1"*64,
                          "sync_backup_ref":"sha256:"+"2"*64,
                          "role_snapshot_sha256":"abcdef0123456789"*4,
                          "off_volume_restore_verified":True,"role_snapshot_verified":True}
        self.env["CP_MIGRATION_RECOVERY_ATTESTATION"]=json.dumps(self.attestation)
        self.pair={"verified_at":self.attestation["verified_at"],
                   "apex":{"sha256":"1"*64,"created_at":self.attestation["verified_at"]},
                   "sync":{"sha256":"2"*64,"created_at":self.attestation["verified_at"],
                           "role_snapshot_sha256":self.attestation["role_snapshot_sha256"]}}
        patcher=patch("contributions_migration_runtime.load_pair",return_value=self.pair)
        self.load_pair=patcher.start()
        self.addCleanup(patcher.stop)
    def test_disabled_by_default(self):
        self.assertIsNone(validate_environment({}))
        self.assertFalse(install(None,{}))
    def test_explicit_maintenance_and_secret(self):
        self.assertIsNotNone(validate_environment(self.env))
        for changes in [{"CP_MIGRATION_MAINTENANCE":"false"},{"CP_MIGRATION_REVIEW_ENABLED":"false"},
                        {"CP_MIGRATION_EXECUTOR_READ_TOKEN":self.env["CP_MIGRATION_SIGNING_KEY"]}]+[{k:"true"} for k in WRITERS]:
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError): validate_environment({**self.env,**changes})
    def test_recovery_attestation_checks_scope_freshness_and_independence(self):
        review,_=validate_environment(self.env)
        self.assertEqual(validate_recovery(self.env,review),self.attestation)
        bad=[{"manifest_fingerprint":"e"*64},{"policy_digest":"e"*64},
             {"off_volume_restore_verified":False},{"role_snapshot_verified":False},
             {"apex_backup_ref":"local:/data/checkpoint"},
             {"apex_backup_ref":"sha256:"+"3"*64},
             {"role_snapshot_sha256":"1234567890abcdef"*4},
             {"sync_backup_ref":self.attestation["apex_backup_ref"]},
             {"role_snapshot_sha256":"e"*64},
             {"verified_at":stamp(datetime.now(timezone.utc)+timedelta(minutes=1))},
             {"verified_at":stamp(datetime.now(timezone.utc)-timedelta(days=2))}]
        for change in bad:
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    validate_environment({**self.env,"CP_MIGRATION_RECOVERY_ATTESTATION":
                                          json.dumps({**self.attestation,**change})})
        for raw in ("","{}","[]","not json","x"*4097):
            with self.assertRaises(ValueError):
                validate_environment({**self.env,"CP_MIGRATION_RECOVERY_ATTESTATION":raw})
        with self.assertRaises(ValueError):
            validate_recovery(self.env,review,now=datetime.now(timezone.utc)+timedelta(hours=25))

    def test_recovery_missing_tampered_stale_or_wrong_scope_fails_closed(self):
        for change in ({"NOVUS_RECOVERY_SCOPE":"e"*64},{"NOVUS_RECOVERY_KEY":""},
                       {"NOVUS_RECOVERY_EXCHANGE_ENABLED":"true"}):
            with self.assertRaises(ValueError):
                validate_environment({**self.env,**change})
        self.load_pair.side_effect=ValueError("Receipt authentication failed")
        with self.assertRaises(ValueError):validate_environment(self.env)
        self.load_pair.side_effect=None
        self.pair["apex"]["created_at"]=stamp(datetime.now(timezone.utc)-timedelta(days=2))
        with self.assertRaises(ValueError):validate_environment(self.env)

    def test_never_creates_missing_ledger_or_archive(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/"clan_points").mkdir()
            with self.assertRaises(ValueError): existing_ledger(root)
            with self.assertRaises(ValueError): existing_archive(root)
            self.assertEqual(list((root/"clan_points").iterdir()),[])
            blank=root/"clan_points"/"review.sqlite3"
            blank.touch()
            with self.assertRaises(ValueError): existing_ledger(root)
            self.assertEqual(blank.stat().st_size,0)
    def test_registration_if_discord_available(self):
        from importlib.util import find_spec
        if find_spec("discord") is None:self.skipTest("discord.py not installed locally")
        import discord
        from discord import app_commands
        from types import SimpleNamespace as NS
        from contributions_policy import GUILD_ID
        client=discord.Client(intents=discord.Intents.none())
        bot=NS(tree=app_commands.CommandTree(client))
        async def load():raise AssertionError("No startup data access")
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/"clan_points").mkdir()
            (root/"clan_points"/"manual_achievements.sqlite3").touch()
            with patch("contributions_report_commands.configured_evidence_loader",return_value=(root,load)),patch(
                    "contributions_report_commands.configured_manual_membership",return_value=(root,load)):
                env={**self.env,"CP_MIGRATION_RANK_EXECUTION_ENABLED":"true","CP_MANUAL_MEMBERSHIP_TOKEN":"f"*64,
                     "CP_MIGRATION_RANK_ROLLBACK_ENABLED":"true"}
                self.assertTrue(install(bot,env))
            group=bot.tree.get_command("migrationexecute",guild=discord.Object(id=GUILD_ID))
            self.assertEqual({c.name for c in group.commands},{"cp","preview","sign_rank","rank","sign_ranks","ranks"})
            self.assertIsNone(bot.tree.get_command("migrationexecute"))
            self.assertFalse((root/"clan_points"/"review.sqlite3").exists())


    def test_cp_command_fails_before_writer_when_backup_unavailable(self):
        import asyncio
        import discord
        from discord import app_commands
        from types import SimpleNamespace as NS
        from unittest.mock import AsyncMock
        from contributions_policy import GUILD_ID
        client=discord.Client(intents=discord.Intents.none())
        bot=NS(tree=app_commands.CommandTree(client))
        async def load():
            raise AssertionError("No live evidence read expected")
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/"clan_points").mkdir()
            (root/"clan_points"/"manual_achievements.sqlite3").touch()
            with patch("contributions_report_commands.configured_evidence_loader",return_value=(root,load)):
                self.assertTrue(install(bot,self.env))
            group=bot.tree.get_command("migrationexecute",guild=discord.Object(id=GUILD_ID))
            cmd=next(c for c in group.commands if c.name=="cp")
            interaction=NS(response=NS(defer=AsyncMock()),followup=NS(send=AsyncMock()),guild=NS())
            with patch("contributions_migration_runtime._actor",new=AsyncMock(return_value=(None,99))), \
                 patch("contributions_migration_runtime.read_attachment",new=AsyncMock(side_effect=[{},{}])), \
                 patch("contributions_migration_discord.MigrationReview.validate"), \
                 patch("contributions_migration_runtime.ticket_actor"), \
                 patch("contributions_migration_backup.capture_checkpoint",side_effect=OSError("No backup space")) as backup, \
                 patch("contributions_migration_runtime.existing_ledger") as ledger, \
                 patch("contributions_migration_runtime.apply_authorized",new=AsyncMock()) as apply:
                asyncio.run(cmd.callback(interaction,None,None,"APPLY CP"))
                backup.assert_called_once_with(root,self.env["CP_MIGRATION_REVIEW_FINGERPRINT"])
                ledger.assert_not_called()
                apply.assert_not_awaited()
                interaction.followup.send.assert_awaited_once()

    def test_cp_command_holds_before_checkpoint_if_previous_worker_still_active(self):
        import asyncio
        import discord
        from discord import app_commands
        from types import SimpleNamespace as NS
        from unittest.mock import AsyncMock
        from contributions_policy import GUILD_ID
        from contributions_volume_lease import VolumeLease
        client=discord.Client(intents=discord.Intents.none())
        bot=NS(tree=app_commands.CommandTree(client))
        async def load():
            raise AssertionError("No live evidence read expected")
        with TemporaryDirectory() as tmp:
            root=Path(tmp);directory=root/"clan_points";directory.mkdir()
            (directory/"manual_achievements.sqlite3").touch()
            with patch("contributions_report_commands.configured_evidence_loader",return_value=(root,load)):
                self.assertTrue(install(bot,self.env))
            group=bot.tree.get_command("migrationexecute",guild=discord.Object(id=GUILD_ID))
            cmd=next(c for c in group.commands if c.name=="cp")
            interaction=NS(response=NS(defer=AsyncMock()),followup=NS(send=AsyncMock()),guild=NS())
            lease=VolumeLease(directory/"review-runtime.lock")
            try:
                with patch("contributions_migration_runtime._actor",new=AsyncMock(return_value=(None,99))), \
                     patch("contributions_migration_runtime.read_attachment",new=AsyncMock(side_effect=[{},{}])), \
                     patch("contributions_migration_discord.MigrationReview.validate"), \
                     patch("contributions_migration_runtime.ticket_actor"), \
                     patch("contributions_migration_backup.capture_checkpoint") as backup, \
                     patch("contributions_migration_runtime.existing_ledger") as ledger, \
                     patch("contributions_migration_runtime.apply_authorized",new=AsyncMock()) as apply:
                    asyncio.run(cmd.callback(interaction,None,None,"APPLY CP"))
                    backup.assert_not_called()
                    ledger.assert_not_called()
                    apply.assert_not_awaited()
                    interaction.followup.send.assert_awaited_once()
            finally:
                lease.close()
            # Failure releases the separate maintenance lock as well.
            VolumeLease(directory/"migration_maintenance.lock").close()
