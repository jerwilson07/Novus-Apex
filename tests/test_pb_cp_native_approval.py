import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import bot

class NativePBApprovalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store=bot.Store()
        with patch.object(bot,"DBPATH",str(Path(self.tmp.name)/"pb.sqlite3")):
            await self.store.open()
        self.addAsyncCleanup(self.store.conn.close)
        self.guild=bot.NOVUS_GUILD_ID

    async def add(self,ids,ms,reviewer=99,approve=True):
        sid=await self.store.add(self.guild,98,"Raids","Chambers of Xeric","Duo",
                                 "Member1,Member2",ids,ms,"2026-12-14","archive:fixture")
        if approve:
            self.assertTrue(await self.store.change(sid,"pending","approved",reviewer=reviewer))
        return sid

    async def snapshot(self,sid):
        rows=await self.store.all("SELECT record_json FROM pb_cp_approval_snapshots WHERE pb_id=?",(sid,))
        return [json.loads(r[0]) for r in rows]

    async def test_enabled_native_approval_matches_board_and_personal_improvement(self):
        with patch.dict("os.environ",{"CP_PB_OBSERVATION_ENABLED":"false"}):
            prior=await self.add("10,30",5400)
        self.assertEqual(await self.snapshot(prior),[])
        with patch.dict("os.environ",{"CP_PB_OBSERVATION_ENABLED":"true"}):
            sid=await self.add("10,20",6000)
            result=(await self.snapshot(sid))[0]
            board=await self.store.ranking(self.guild,"Raids","Chambers of Xeric","Duo")
            placement=next(rank for rank,row in bot.competition_ranked(board) if row["id"]==sid)
            self.assertEqual(result["placement"],placement)
            self.assertEqual(result["proposed_cp"],{"20":35})
            self.assertEqual(result["prior_best_ms"],{"10":5400,"20":None})
            self.assertFalse(await self.store.change(sid,"pending","approved",reviewer=99))
            self.assertEqual(len(await self.snapshot(sid)),1)
            tied=await self.add("40,50",5400)
            self.assertEqual((await self.snapshot(tied))[0]["proposed_cp"],{"40":50,"50":50})
            self_review=await self.add("60,70",4800,reviewer=60)
            self.assertEqual((await self.snapshot(self_review))[0]["status"],"source_requires_review")
            self.assertEqual((await self.store.one("SELECT status FROM submissions WHERE id=?",(self_review,)))["status"],"approved")
