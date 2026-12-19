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


    async def test_real_http_route_reads_ledger_and_rejects_invalid_requests(self):
        from aiohttp.test_utils import TestClient,TestServer
        from datetime import datetime,timezone,timedelta
        from contributions_membership import MembershipSnapshot
        from contributions_policy import GUILD_ID
        from contributions_reports import ContributionReports
        from contributions_trial_projection import PATH
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"review.sqlite3"
            ledger=ReviewLedger(path)
            now=datetime.now(timezone.utc).replace(microsecond=0)
            for key,category,points,occurred in (("cape","cosmetics",100,now-timedelta(seconds=2)),
                    ("drop","drops",250,now),("earlier","drops",299,now-timedelta(seconds=2))):
                ledger.submit(key,20,category,occurred,{20:points},"test-policy","fixture")
                ledger.decide(key,"approve:"+key,99,"approve",1,staff_ids={99},
                    active_recipient_ids={20},approved_policy_versions={"test-policy"})
            doc={"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
                 "generated_at":int(now.timestamp()),"complete":True,
                 "roster":[{"wom_id":2,"rsn":"Trial"}],
                 "links":[{"wom_id":2,"discord_id":20,"primary":True}],
                 "active_discord_ids":[],"trial_discord_ids":[20],"ineligible_wom_ids":[],
                 "rank_evidence":[{"discord_id":20,"current_rank":None,"completed_months":None,
                    "held_skill_ranks":[],"trial_pathway":"raid_trial","trial_episode_id":7,
                    "trial_started_at":(now-timedelta(days=7)).isoformat(),
                    "trial_deadline":(now+timedelta(days=7)).isoformat()}]}
            server=TrialProjection(Obj(),ContributionReports(ReadOnlyLedger(path)),Mock(),"a"*64,8096)
            server.snapshot=MembershipSnapshot(doc,now=int(now.timestamp()))
            before=path.read_bytes()
            async with TestClient(TestServer(server.application())) as client:
                payload={"discord_id":20,"episode_id":7}
                headers={"Authorization":"Bearer "+"a"*64}
                response=await client.post(PATH,json=payload)
                self.assertEqual(response.status,404)
                response=await client.post(PATH,json=payload,headers=headers)
                self.assertEqual(response.status,200)
                data=await response.json()
                self.assertEqual((data["trial_points"],data["lifetime_points"]),(549,649))
                response=await client.post(PATH,json=dict(payload,episode_id=8),headers=headers)
                self.assertEqual(response.status,503)
                response=await client.post(PATH,data='{"discord_id":20,"episode_id":8,"episode_id":7}',
                    headers=dict(headers,**{"Content-Type":"application/json"}))
                self.assertEqual(response.status,400)
                response=await client.post(PATH,data="x"*513,headers=dict(headers,**{"Content-Type":"application/json"}))
                self.assertEqual(response.status,413)
                response=await client.get("/contributions/membership",headers=headers)
                self.assertEqual(response.status,404)
                server.snapshot=None
                response=await client.post(PATH,json=payload,headers=headers)
                self.assertEqual(response.status,503)
            self.assertEqual(path.read_bytes(),before)

            # At the exact expired deadline, the ordinary endpoint remains
            # unavailable. Only explicit, matching review mode can read CP.
            row=doc["rank_evidence"][0]
            row.pop("trial_episode_id")
            row.pop("trial_started_at")
            row.pop("trial_deadline")
            row.update(trial_review_episode_id=7,
                trial_review_started_at=(now-timedelta(days=7)).isoformat(),
                trial_review_deadline=(now-timedelta(seconds=1)).isoformat())
            server=TrialProjection(Obj(),ContributionReports(ReadOnlyLedger(path)),Mock(),"a"*64,8096)
            server.snapshot=MembershipSnapshot(doc,now=int(now.timestamp()))
            async with TestClient(TestServer(server.application())) as client:
                response=await client.post(PATH,json=payload,headers=headers)
                self.assertEqual(response.status,503)
                deadline=int((now-timedelta(seconds=1)).timestamp())
                response=await client.post(PATH,json=dict(payload,review_deadline=deadline),headers=headers)
                self.assertEqual(response.status,200)
                data=await response.json()
                self.assertEqual(data["trial_points"],299) # Excludes later drop and earlier cosmetic.
                self.assertEqual(data["lifetime_points"],649)
                response=await client.post(PATH,json=dict(payload,review_deadline=deadline+1),headers=headers)
                self.assertEqual(response.status,503)
            self.assertEqual(path.read_bytes(),before)

            # Once an independently approved extension changes the *same*
            # trial episode back to an active window, qualifying CP accrued
            # past the original deadline counts without losing prior credit.
            row.pop("trial_review_episode_id")
            row.pop("trial_review_started_at")
            row.pop("trial_review_deadline")
            extended=now+timedelta(days=3)
            row.update(trial_episode_id=7,trial_started_at=(now-timedelta(days=7)).isoformat(),
                       trial_deadline=extended.isoformat())
            server=TrialProjection(Obj(),ContributionReports(ReadOnlyLedger(path)),Mock(),"a"*64,8096)
            server.snapshot=MembershipSnapshot(doc,now=int(now.timestamp()))
            async with TestClient(TestServer(server.application())) as client:
                response=await client.post(PATH,json=payload,headers=headers)
                self.assertEqual(response.status,200)
                data=await response.json()
                self.assertEqual((data["trial_points"],data["lifetime_points"]),(549,649))
                self.assertEqual(data["episode_id"],7)
                self.assertEqual(data["deadline"],int(extended.timestamp()))
                response=await client.post(PATH,json=dict(payload,review_deadline=deadline),headers=headers)
                self.assertEqual(response.status,503)
            self.assertEqual(path.read_bytes(),before)
