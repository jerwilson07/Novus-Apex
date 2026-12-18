"""Legacy diary buttons must not bypass the CP ranking release boundary."""
import os
import unittest
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, Mock, patch

import diary


class DiaryGrantIsolation(unittest.IsolatedAsyncioTestCase):
    async def test_only_explicit_legacy_snapshot_authorizes_legacy_writer(self):
        for local in ("true","false"):
            for remote in (True,False,None,0,"false"):
                with self.subTest(local=local,remote=remote):
                    evidence=diary.DiaryEvidence({})
                    evidence.ranking_membership_mode=remote
                    self.assertEqual(
                        diary.legacy_diary_grant_allowed(evidence,{"CP_MEMBERSHIP_APPROVAL_ENABLED":local}),
                        local=="false" and remote is False,
                    )

    async def test_stale_button_cannot_grant_with_local_ranking_mode(self):
        cog=S(store=Mock(),ticket_applicant=AsyncMock(),best=AsyncMock())
        with patch.dict(os.environ,{"CP_MEMBERSHIP_APPROVAL_ENABLED":"true"}), patch.object(diary,"notice",new_callable=AsyncMock) as notice:
            await diary.DiaryCog.approve_rank(cog,S(),123,0,{})
            self.assertIn("CP ranking review",notice.await_args.args[2])
        cog.ticket_applicant.assert_not_awaited()
        cog.best.assert_not_awaited()
        self.assertEqual(cog.store.mock_calls,[])

    async def test_remote_ranking_mode_or_missing_signal_blocks_all_tiers(self):
        for mode in (True,None):
            for tier in range(3):
                with self.subTest(mode=mode,tier=tier):
                    evidence=diary.DiaryEvidence({})
                    evidence.ranking_membership_mode=mode
                    cog=S(store=Mock(),award_locks={},ticket_applicant=AsyncMock(return_value=123),
                          membership_snapshot=AsyncMock(),best=AsyncMock(return_value=evidence))
                    i=S(guild_id=diary.GUILD,guild=S(fetch_member=AsyncMock()),user=S(id=456),
                        channel=S(topic=None),response=S(defer=AsyncMock()))
                    with patch.dict(os.environ,{"CP_MEMBERSHIP_APPROVAL_ENABLED":"false"}), patch.object(diary,"staff",return_value=True), patch.object(diary,"notice",new_callable=AsyncMock) as notice:
                        await diary.DiaryCog.approve_rank(cog,i,123,tier,{})
                        self.assertIn("CP ranking review",notice.await_args.args[2])
                    cog.membership_snapshot.assert_awaited_once_with(force=True)
                    i.guild.fetch_member.assert_not_awaited()
                    self.assertEqual(cog.store.mock_calls,[])

    async def test_evidence_without_mode_remains_readable(self):
        evidence=diary.DiaryEvidence({"example":{"id":1}})
        self.assertEqual(evidence["example"]["id"],1)
        self.assertFalse(diary.legacy_diary_grant_allowed(evidence,{}))
