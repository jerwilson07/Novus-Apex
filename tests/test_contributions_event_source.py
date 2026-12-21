import tempfile
import unittest
from pathlib import Path
from datetime import datetime,timezone,timedelta
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock
from dataclasses import replace
import discord
from contributions_event_source import StaffEventAttestation,queue_scheduled_event
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID
from contributions_review_ledger import ReviewLedger
from novus_roles import STAFF_IDS

class EventSourceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger=ReviewLedger(Path(tmp.name)/"ledger.sqlite3")
        self.now=datetime(2026,12,14,15,tzinfo=timezone.utc)
        self.snapshot=MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":int(self.now.timestamp()),"complete":True,
            "roster":[{"wom_id":1,"rsn":"Main"},{"wom_id":2,"rsn":"Alt"},{"wom_id":3,"rsn":"Trial"},{"wom_id":4,"rsn":"Staff"}],
            "links":[{"wom_id":1,"discord_id":10,"primary":True},{"wom_id":2,"discord_id":10,"primary":False},
                     {"wom_id":3,"discord_id":20,"primary":True},{"wom_id":4,"discord_id":99,"primary":True}],
            "active_discord_ids":[10,99],"trial_discord_ids":[20],"ineligible_wom_ids":[]},now=int(self.now.timestamp()))
        self.event=Obj(id=42,guild_id=GUILD_ID,status=discord.EventStatus.completed,
            start_time=self.now-timedelta(hours=4),end_time=self.now-timedelta(hours=1),
            description="GEOTW week 2026-12-07\nHost: <@10>",creator_id=555,name="Novus | Group PvM",location="OSRS | W346")
        self.guild=Obj(id=GUILD_ID,fetch_member=AsyncMock(return_value=Obj(id=99,bot=False,roles=[Obj(id=next(iter(STAFF_IDS)))])),
                       fetch_scheduled_event=AsyncMock(return_value=self.event))
        self.attestation=StaffEventAttestation(42,99,(1,2,3,4),1,"staff:event:42",True)

    async def queue(self,attestation=None):
        return await queue_scheduled_event(self.guild,self.ledger,self.snapshot,attestation or self.attestation,
                    launch_at=self.now-timedelta(days=10),raider_bot_id=555,now=self.now)

    async def test_completed_event_attendance_and_host_with_no_double_credit(self):
        result=await self.queue()
        self.assertEqual([(r["discord_id"],r["points"]) for r in result["queued"]],[(10,20),(20,20),(10,30)])
        self.assertEqual(result["held"],[{"wom_id":4,"reason":"independent staff attestation required"}])
        self.assertEqual(await self.queue(),result)
        self.assertEqual(self.ledger.totals(10)["points"],0)

    async def test_polished_group_event_title_preserves_geotw_classification(self):
        self.event.name="Group Event of the Week"
        self.event.location="W346"
        self.event.description="<:hueycoatl:123456> **Hueycoatl Mass**\n\n**Host:** <@10>"
        result=await self.queue()
        self.assertEqual([(r["discord_id"],r["points"]) for r in result["queued"]],[(10,20),(20,20),(10,30)])
        self.assertEqual(self.ledger.totals(10)["points"],0)

    async def test_malformed_or_untrusted_reserved_group_event_never_queues(self):
        self.event.name="Group Event of the Week"
        self.event.description="Not a verified Raider layout"
        with self.assertRaises(ValueError):
            await self.queue()
        self.event.description="**Hueycoatl Mass**\n\n**Host:** <@10>"
        self.event.location="W347"
        with self.assertRaises(ValueError):
            await self.queue()
        self.event.location="W346"
        self.event.creator_id=123
        with self.assertRaises(ValueError):
            await self.queue()

    async def test_scheduled_cancelled_or_wrong_creator_never_awarded(self):
        for status in (discord.EventStatus.scheduled,discord.EventStatus.cancelled):
            self.event.status=status
            with self.assertRaises(ValueError):
                await self.queue()
        self.event.status=discord.EventStatus.completed
        self.event.creator_id=123
        with self.assertRaises(ValueError):
            await self.queue()
        self.assertEqual(self.ledger.totals(10)["points"],0)

    async def test_unverified_history_and_revoked_staff(self):
        self.assertEqual((await self.queue(replace(self.attestation,membership_at_event_verified=False)))["status"],"needs_review")
        self.guild.fetch_scheduled_event.assert_not_awaited()
        self.guild.fetch_member.return_value.roles=[]
        with self.assertRaises(PermissionError):
            await self.queue()


    async def test_proof_retained_before_proposal_and_failure_holds(self):
        retain=AsyncMock(side_effect=ValueError("archive unavailable"))
        with self.assertRaises(ValueError):
            await queue_scheduled_event(self.guild,self.ledger,self.snapshot,self.attestation,
                launch_at=self.now-timedelta(days=10),raider_bot_id=555,now=self.now,retain_attestation=retain)
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],0)
        retain.side_effect=None
        retain.return_value="event-attestation:fixture"
        result=await queue_scheduled_event(self.guild,self.ledger,self.snapshot,self.attestation,
            launch_at=self.now-timedelta(days=10),raider_bot_id=555,now=self.now,retain_attestation=retain)
        self.assertEqual(len(result["queued"]),3)
        with self.ledger.transaction() as db:
            refs={r[0] for r in db.execute("SELECT evidence_ref FROM reviewed_proposals")}
        self.assertEqual(refs,{"event-attestation:fixture"})


    async def test_original_attestor_cannot_review_own_evidence_after_restart(self):
        result=await self.queue()
        key=result["queued"][0]["event_key"]
        ledger=ReviewLedger(self.ledger.path)
        with self.assertRaises(PermissionError):
            ledger.decide(key,"attestor:deny",99,"deny",1,
                staff_ids={99},active_recipient_ids={10},reason="Test")
        self.assertEqual(ledger.decide(key,"independent:deny",98,"deny",1,
                staff_ids={98},active_recipient_ids={10},reason="Independent review"),"denied")
        self.assertEqual(ledger.totals(10)["points"],0)

    async def test_archived_event_requires_bound_attestor(self):
        with self.assertRaises(ValueError):
            self.ledger.submit("community:attendance:discord-event:42:10",10,"events",
                self.event.end_time,{10:20},"council-draft-test","event-attestation:fixture")
        await self.queue()
        key="community:attendance:discord-event:42:10"
        with self.ledger.transaction() as db:
            row=db.execute("SELECT attestor_id FROM reviewed_source_attestors WHERE event_key=?",(key,)).fetchone()
            self.assertEqual(row[0],99)


    async def test_attested_correction_cannot_replace_original_evidence(self):
        result=await self.queue()
        key=result["queued"][0]["event_key"]
        self.ledger.decide(key,"correct:request",98,"correction",1,staff_ids={98},
                           active_recipient_ids={10},reason="Clarify attendance")
        with self.assertRaises(ValueError):
            self.ledger.correct(key,10,1,{10:100},"test-policy","different-proof")
        with self.ledger.transaction() as db:
            row=db.execute("SELECT state,revision FROM reviewed_submissions WHERE event_key=?",(key,)).fetchone()
            self.assertEqual(tuple(row),("correction",1))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_proposals WHERE event_key=?",(key,)).fetchone()[0],1)

    async def test_role_revocation_after_archive_prevents_proposals(self):
        staff=self.guild.fetch_member.return_value
        self.guild.fetch_member.side_effect=[staff,Obj(id=99,bot=False,roles=[])]
        retain=AsyncMock(return_value="event-attestation:fixture")
        with self.assertRaises(PermissionError):
            await queue_scheduled_event(self.guild,self.ledger,self.snapshot,self.attestation,
                launch_at=self.now-timedelta(days=10),raider_bot_id=555,now=self.now,retain_attestation=retain)
        retain.assert_awaited_once()
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],0)

    async def test_live_snapshot_expiry_during_archive_prevents_proposals(self):
        from unittest.mock import patch
        retain=AsyncMock(return_value="event-attestation:fixture")
        class Clock:
            @staticmethod
            def now(tz):
                return self.now if not retain.await_count else self.now+timedelta(seconds=121)
        with patch("contributions_event_source.datetime",Clock):
            with self.assertRaises(ValueError):
                await queue_scheduled_event(self.guild,self.ledger,self.snapshot,self.attestation,
                    launch_at=self.now-timedelta(days=10),raider_bot_id=555,retain_attestation=retain)
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],0)



    def retained_raider(self,**overrides):
        import json,hashlib
        self.event.name="Group Event of the Week"
        self.event.location="W346"
        self.event.description="<:hueycoatl:123456> **Hueycoatl Mass**\n\n**Host:** <@10>"
        proof=b"\x89PNG\r\n\x1a\nfixture"
        record={"guild_id":GUILD_ID,"event_id":42,"event_start":self.event.start_time.isoformat(),
            "event_end":self.event.end_time.isoformat(),"activity":"Hueycoatl Mass","reviewer_id":99,
            "attendee_discord_ids":[10,20],"actual_host_discord_id":10,
            "proof_sha256":hashlib.sha256(proof).hexdigest()}
        record.update(overrides)
        raw=json.dumps(record,sort_keys=True,separators=(",",":"),allow_nan=False)
        return {"record_json":raw,"digest":hashlib.sha256(raw.encode()).hexdigest(),
                "media_type":"image/png","proof":proof}

    async def retained_queue(self,receipts,history=None,archive=None):
        from contributions_event_source import queue_retained_geotw
        return await queue_retained_geotw(self.guild,self.ledger,self.snapshot,receipts,
            historical_primaries={10:1,20:3} if history is None else history,
            launch_at=self.now-timedelta(days=10),raider_bot_id=555,now=self.now,
            archive_receipt=archive or AsyncMock(return_value="raider:archive:42"))

    async def test_retained_raider_contract_queues_exact_primary_once(self):
        receipt=self.retained_raider()
        result=await self.retained_queue([receipt])
        self.assertEqual([(r["discord_id"],r["points"]) for r in result["queued"]],[(10,20),(20,20),(10,30)])
        self.assertEqual(await self.retained_queue([receipt]),result)
        self.assertEqual(self.ledger.totals(10)["points"],0)
        self.assertEqual(self.ledger.totals(20)["points"],0)

    async def test_retained_raider_conflicts_and_unverified_history_hold(self):
        receipt=self.retained_raider()
        archive=AsyncMock()
        for receipts,history in (([],{10:1,20:3}),([receipt,receipt],{10:1,20:3}),
            ([receipt],{10:2,20:3}),([receipt],{10:1}),([receipt],{10:1,20:4}),
            ([self.retained_raider(actual_host_discord_id=99)],{10:1,20:3}),
            ([self.retained_raider(attendee_discord_ids=[10,20,99])],{10:1,20:3,99:4}),
            ([dict(receipt,proof=b"tampered")],{10:1,20:3}),
            ([dict(receipt,digest="0"*64)],{10:1,20:3})):
            with self.assertRaises(ValueError):
                await self.retained_queue(receipts,history,archive)
        archive.assert_not_awaited()
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],0)

    async def test_retained_raider_event_binding_and_archive_required(self):
        archive=AsyncMock(return_value="")
        receipt=self.retained_raider(activity="Different activity")
        with self.assertRaises(ValueError):
            await self.retained_queue([receipt],archive=archive)
        archive.assert_not_awaited()
        receipt=self.retained_raider()
        with self.assertRaises(ValueError):
            await self.retained_queue([receipt],archive=archive)
        archive.assert_awaited_once()
        with self.ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],0)
