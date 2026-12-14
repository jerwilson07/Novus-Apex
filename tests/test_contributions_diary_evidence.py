import unittest
from datetime import datetime,timezone
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock,patch
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID
from contributions_launch_preview import MemberRankEvidence
from contributions_diary_evidence import enrich_diary_evidence

class DiaryEvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_current_verified_diary_proof_counts(self):
        now=datetime.now(timezone.utc)
        stamp=int(now.timestamp())
        snapshot=MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":stamp,"complete":True,"roster":[{"wom_id":1,"rsn":"Main"}],
            "links":[{"wom_id":1,"discord_id":10,"primary":True}],
            "active_discord_ids":[10],"trial_discord_ids":[],"ineligible_wom_ids":[]},now=stamp)
        evidence=MemberRankEvidence(10,"squire",3,verified_achievements=frozenset({"master_ca","diary_10"}))
        best=Obj(snapshot_available=True,membership={"joined":"2026-01-01"},verified={},proof_review_pending=False)
        cog=Obj(best=AsyncMock(return_value=best))
        with patch("diary.rank_ready",side_effect=[True,False,False]):
            result=await enrich_diary_evidence(cog,snapshot,evidence,now=now)
        self.assertEqual(result.verified_achievements,frozenset({"master_ca","diary_4"}))
        cog.best.assert_awaited_once_with(10,resolve_links=False)
        best.proof_review_pending=True
        with patch("diary.rank_ready") as ready:
            held=await enrich_diary_evidence(cog,snapshot,evidence,now=now)
            ready.assert_not_called()
        self.assertEqual(held.verified_achievements,frozenset({"master_ca"}))
