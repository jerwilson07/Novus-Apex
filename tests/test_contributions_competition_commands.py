import unittest
import tempfile
from pathlib import Path
from datetime import datetime,timezone,timedelta
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock
import discord
from contributions_competition_commands import CompetitionCommands,install_competition_commands
from contributions_evidence_archive import EvidenceArchive,Screenshot
from contributions_review_ledger import ReviewLedger
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID
from novus_roles import STAFF_IDS

class CompetitionCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.ledger=ReviewLedger(root/"ledger.sqlite3")
        self.archive=EvidenceArchive(root/"proof.sqlite3")
        now=datetime.now(timezone.utc)
        self.snapshot=MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":int(now.timestamp()),"complete":True,
            "roster":[{"wom_id":1,"rsn":"Main"},{"wom_id":2,"rsn":"Trial"}],
            "links":[{"wom_id":1,"discord_id":10,"primary":True},{"wom_id":2,"discord_id":20,"primary":True}],
            "active_discord_ids":[10],"trial_discord_ids":[20],"ineligible_wom_ids":[]},now=int(now.timestamp()))
        self.document={"schema_version":1,"group_id":25802,"generated_at":int(now.timestamp()),"coverage_complete":True,
            "results":[{"competition_id":42,"activity":"botw","ended_at":(now-timedelta(hours=1)).isoformat(),
            "metrics":["zulrah"],"participants":[[1,50],[2,25]],"winner_wom_ids":[1],"participant_count":2,"complete":True}]}
        self.service=CompetitionCommands(self.ledger,self.archive,AsyncMock(return_value=self.snapshot),
                                         AsyncMock(return_value=self.document),launch_at=now-timedelta(days=2))
        self.member=Obj(id=99,bot=False,roles=[Obj(id=next(iter(STAFF_IDS)))])
        self.interaction=Obj(id=123,guild_id=GUILD_ID,user=self.member,guild=Obj(fetch_member=AsyncMock(return_value=self.member)))
        self.proof=Screenshot("image/png",b"\x89PNG\r\n\x1a\nproof")

    async def submit(self):
        return await self.service.submit_evidence(self.interaction,"42","standard_boss","1,2",self.proof,True)

    async def test_review_and_decision_requires_separate_staff_and_proof(self):
        result=await self.submit()
        self.assertEqual(len(result["queued"]),2)
        self.assertEqual(await self.submit(),result)
        key="competition:42:10"
        inspected=await self.service.inspect(self.interaction,key)
        self.assertEqual(inspected["screenshot"],self.proof)
        self.assertEqual(inspected["detail"]["points"],50)
        with self.assertRaises(PermissionError):
            await self.service.decide(self.interaction,key,1,"deny","Original attestor")
        self.member.id=98
        with self.assertRaises(ValueError):
            await self.service.decide(self.interaction,key,1,"approve","Draft")
        self.assertEqual(await self.service.decide(self.interaction,key,1,"deny","Independent"),"denied")
        self.assertEqual(self.ledger.totals(10)["points"],0)

    async def test_scope_and_registration(self):
        tree=discord.app_commands.CommandTree(discord.Client(intents=discord.Intents.none()))
        guild=discord.Object(id=GUILD_ID)
        install_competition_commands(tree,self.service)
        for name in ("competitioncredit","competitionreview","competitiondecision"):
            self.assertIsNotNone(tree.get_command(name,guild=guild))
            self.assertIsNone(tree.get_command(name))
        with self.assertRaises(ValueError):
            install_competition_commands(tree,self.service)
        self.member.roles=[]
        with self.assertRaises(PermissionError):
            await self.submit()
        self.service.load_results.assert_not_awaited()
