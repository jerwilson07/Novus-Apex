import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock,AsyncMock
from aiohttp import web
from contributions_trial_projection import ReadOnlyLedger,TrialProjection,configured_projection
from contributions_review_ledger import ReviewLedger

class ProjectionTests(unittest.IsolatedAsyncioTestCase):
    def test_disabled_and_existing_read_only_database(self):
        self.assertIsNone(configured_projection(Obj(),{}))
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"review.sqlite3"
            with self.assertRaises(ValueError):
                ReadOnlyLedger(path)
            ReviewLedger(path)
            ledger=ReadOnlyLedger(path)
            with ledger.transaction() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)
                with self.assertRaises(sqlite3.OperationalError):
                    db.execute("CREATE TABLE forbidden (id INTEGER)")
            with sqlite3.connect(path) as db:
                self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='forbidden'").fetchone())

    async def test_route_authentication_and_exact_episode(self):
        token="a"*64
        reports=Obj(trial_notice_snapshot=Mock(return_value={"trial_points":250}))
        loader=Mock()
        server=TrialProjection(Obj(),reports,loader,token,8096)
        request=Obj(headers={},query={},content_type="application/json",json=AsyncMock(return_value={"discord_id":20,"episode_id":7}))
        with self.assertRaises(web.HTTPNotFound):
            await server.handle(request)
        request.json.assert_not_awaited()
        request.headers={"Authorization":"Bearer "+token}
        with self.assertRaises(web.HTTPServiceUnavailable):
            await server.handle(request)
        server.snapshot=object()
        response=await server.handle(request)
        self.assertEqual(response.status,200)
        self.assertEqual(response.headers["Cache-Control"],"no-store")
        reports.trial_notice_snapshot.assert_called_once_with(20,server.snapshot,episode_id=7)
        loader.assert_not_called()
        request.json.return_value={"discord_id":20,"episode_id":7,"extra":True}
        with self.assertRaises(web.HTTPBadRequest):
            await server.handle(request)
        request.json.return_value={"discord_id":20,"episode_id":8}
        reports.trial_notice_snapshot.side_effect=ValueError("Episode mismatch")
        with self.assertRaises(web.HTTPServiceUnavailable):
            await server.handle(request)
