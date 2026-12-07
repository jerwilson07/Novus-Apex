"""Offline integration tests: actual Onyx submit/review methods, isolated SQLite,
mocked Discord transport. Never uses the production token, channels or DB."""
import io
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
import aiosqlite
from PIL import Image
import bot
from bingo_v4_scoring import board_snapshot

class V4SubmissionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db=bot.Store()
        self.db.conn=await aiosqlite.connect(":memory:")
        self.db.conn.row_factory=aiosqlite.Row
        self.app=bot.OnyxSandbox()
        self.app.allowed=Mock(return_value=True)
        self.app.review_allowed=Mock(return_value=True)
        self.app.refresh=AsyncMock()
        self.app.start_review_delivery=Mock()
        self.notice=AsyncMock()
        self.patch_store=patch.object(bot,"store",self.db)
        self.patch_notice=patch.object(bot,"onyx_notice",self.notice)
        self.patch_store.start();self.patch_notice.start()
        self.addCleanup(self.patch_notice.stop);self.addCleanup(self.patch_store.stop)
        await self.app.init()
        self.seq=0

    async def asyncTearDown(self):
        await self.db.conn.close()

    def interaction(self, member=101):
        return SimpleNamespace(user=SimpleNamespace(id=member,display_name=f"Tester {member}"),
            response=SimpleNamespace(defer=AsyncMock()))

    def attachment(self, payload=None):
        self.seq+=1
        if payload is None:
            buf=io.BytesIO()
            Image.new("RGB",(30,30),(self.seq%255,10,20)).save(buf,format="PNG")
            payload=buf.getvalue()
        return SimpleNamespace(size=len(payload),content_type="image/png",read=AsyncMock(return_value=payload))

    async def rows(self):
        return await self.db.all("SELECT * FROM bingo_test_onyx_claims ORDER BY id")

    async def submit(self,tile,note,member=101,attachment=None):
        before=len(await self.rows())
        await self.app.submit(self.interaction(member),tile,note,attachment or self.attachment())
        rows=await self.rows()
        return rows[-1]["id"] if len(rows)>before else None

    async def approve(self,id):
        await self.app.review(self.interaction(999),id,True)

    async def reject(self,id):
        await self.app.review(self.interaction(999),id,False,"Proof missing date")

    async def score(self,tile):
        return board_snapshot(await self.rows())[0][tile][0]

    async def test_weighted_gauntlet_submission_review_and_replay(self):
        a=await self.submit(30,"Enhanced crystal weapon seed | Corrupted Gauntlet")
        self.assertIsNotNone(a)
        self.assertEqual(await self.score(30),0)
        await self.approve(a)
        self.assertEqual(await self.score(30),25)
        b=await self.submit(30,"Crystal armour seed",102)
        await self.approve(b)
        self.assertEqual(await self.score(30),32)
        await self.approve(b)
        self.assertEqual(await self.score(30),32)
        c=await self.submit(30,"Crystal armour seed",103)
        await self.approve(c)
        self.assertEqual(await self.score(30),50)
        self.assertIsNone(await self.submit(30,"Crystal armour seed"))
        self.assertEqual(len(await self.db.all("SELECT * FROM onyx_review_delivery")),3)
        scores,members=board_snapshot(await self.rows())
        self.assertEqual(dict(members),{101:25,102:7,103:18})
        self.assertEqual(sum(members.values()),sum(v[0] for v in scores.values()))

    async def test_duplicate_evidence_and_distinct_items(self):
        attachment=self.attachment()
        first=await self.submit(3,"Voidwaker blade",attachment=attachment)
        await self.approve(first)
        self.assertIsNone(await self.submit(3,"Voidwaker blade",attachment=attachment))
        duplicate=await self.submit(3,"Voidwaker blade",102)
        await self.approve(duplicate)
        self.assertEqual(await self.score(3),10)
        for note,expected in [("Voidwaker hilt",20),("Voidwaker gem",40)]:
            await self.approve(await self.submit(3,note))
            self.assertEqual(await self.score(3),expected)

    async def test_alternative_sets_and_rejected_proof(self):
        for note,expected in [("Bandos boots",10),("Armadyl helmet",10),("Armadyl chestplate",20)]:
            await self.approve(await self.submit(6,note))
            self.assertEqual(await self.score(6),expected)
        claim=await self.submit(6,"Armadyl chainskirt")
        await self.reject(claim)
        self.assertEqual(await self.score(6),20)
        row=await self.db.one("SELECT * FROM bingo_test_onyx_claims WHERE id=?",(claim,))
        self.assertEqual((row["status"],row["rejection_reason"]),("rejected","Proof missing date"))
        await self.approve(await self.submit(6,"Armadyl chainskirt"))
        self.assertEqual(await self.score(6),40)

    async def test_invalid_items_and_offline_guard(self):
        self.assertFalse(bot.BINGO_ONLINE)
        self.assertFalse(bot.BINGO_DEMO_ACTIVITY)
        self.assertIsNone(await self.submit(30,"Crystal weapon seed"))
        self.assertIsNone(await self.submit(24,"Osmumten's fang"))
        self.app.allowed.return_value=False
        self.assertIsNone(await self.submit(32,"Elysian sigil"))
        self.assertEqual(len(await self.rows()),0)

    async def test_sweet_dreams_both_paths(self):
        await self.approve(await self.submit(21,"Nightmare staff"))
        self.assertEqual(await self.score(21),20)
        await self.approve(await self.submit(21,"Nightmare staff",102))
        self.assertEqual(await self.score(21),50)
        self.assertIsNone(await self.submit(21,"Harmonised orb"))

    async def test_board_and_contributions_render_from_approved_evidence(self):
        await self.approve(await self.submit(30,"Enhanced crystal weapon seed"))
        pending=await self.submit(3,"Voidwaker gem",102)
        self.assertIsNotNone(pending)
        rows=await self.rows()
        scores,contributors=board_snapshot(rows)
        complete={k for k,v in scores.items() if v[1]}
        counts={k:v[2] for k,v in scores.items() if v[2]}
        board=bot.render_onyx_fallback(complete,{3,30},counts,False,scores)
        rank=bot.onyx_rank_image(rows,[(101,"Tester 101"),(102,"Tester 102")])
        self.assertEqual(Image.open(board).size,(1800,1178))
        self.assertEqual(Image.open(rank).size,(1200,785))
        self.assertEqual(sum(contributors.values()),25)

if __name__=="__main__":
    unittest.main()
