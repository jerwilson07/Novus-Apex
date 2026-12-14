import tempfile
import unittest
from pathlib import Path
from datetime import datetime,timezone,timedelta
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock
import discord
from contributions_event_commands import EventAttestationArchive,EventCreditCommands,parse_ids,install_event_credit
from contributions_event_source import StaffEventAttestation
from contributions_evidence_archive import EvidenceArchive,Screenshot
from contributions_policy import GUILD_ID
from contributions_review_ledger import ReviewLedger

class EventAttestationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.archive=EvidenceArchive(self.root/"proof.sqlite3")
        self.store=EventAttestationArchive(self.archive)
        now=datetime.now(timezone.utc)
        self.event=Obj(id=42,start_time=now-timedelta(hours=3),end_time=now-timedelta(hours=1))
        self.attestation=StaffEventAttestation(42,99,(1,2),1,"pending",True)
        self.proof=Screenshot("image/png",b"\x89PNG\r\n\x1a\nfixture")

    def test_archived_attestation_replay_and_restart(self):
        from dataclasses import replace
        key=self.store.retain(self.event,self.attestation,self.proof)
        self.assertEqual(self.store.retain(self.event,replace(self.attestation,attended_wom_ids=(2,1)),self.proof),key)
        restarted=EventAttestationArchive(EvidenceArchive(self.root/"proof.sqlite3"))
        metadata,proof=restarted.read(key)
        self.assertEqual(metadata["reviewer_id"],99)
        self.assertEqual(metadata["attended_wom_ids"],[1,2])
        self.assertEqual(proof,self.proof)
        with self.archive.transaction() as db:
            db.execute("UPDATE event_attestations SET metadata='{}'")
        with self.assertRaises(ValueError):
            restarted.read(key)

    def test_attendee_list_is_bounded_and_unambiguous(self):
        self.assertEqual(parse_ids("12, 34\n56"),(12,34,56))
        for raw in ("", "0", "12,12", "<@12>", "12345678901234567890", "1 "*51):
            with self.subTest(raw=raw),self.assertRaises(ValueError):
                parse_ids(raw)

    async def test_registration_is_explicit_and_confirmation_required(self):
        loader=AsyncMock()
        service=EventCreditCommands(ReviewLedger(self.root/"ledger.sqlite3"),self.archive,loader,
                                    launch_at=self.event.start_time,raider_bot_id=555)
        tree=discord.app_commands.CommandTree(discord.Client(intents=discord.Intents.none()))
        guild=discord.Object(id=GUILD_ID)
        self.assertIsNone(tree.get_command("eventcredit",guild=guild))
        install_event_credit(tree,service)
        self.assertIsNotNone(tree.get_command("eventcredit",guild=guild))
        self.assertIsNone(tree.get_command("eventcredit"))
        with self.assertRaises(ValueError):
            install_event_credit(tree,service)
        interaction=Obj(guild_id=GUILD_ID,user=Obj(id=99,bot=False),
                        response=Obj(defer=AsyncMock()),followup=Obj(send=AsyncMock()))
        await service.submit(interaction,"42","12",None,False)
        loader.assert_not_awaited()
        self.assertTrue(interaction.followup.send.call_args.kwargs["ephemeral"])


    async def test_private_review_retrieves_only_pending_event_evidence(self):
        from contributions_event_commands import pending_event_proposals,EventReviewCommands,install_event_review
        from novus_roles import STAFF_IDS
        key=self.store.retain(self.event,self.attestation,self.proof)
        ledger=ReviewLedger(self.root/"review.sqlite3")
        proposal="community:attendance:discord-event:42:10"
        ledger.submit(proposal,10,"events",self.event.end_time,{10:20},"council-draft-test",key,attestor_id=99)
        ledger.submit("drop:1",10,"drops",self.event.end_time,{10:10},"council-draft-test","proof")
        self.assertEqual([r["event_key"] for r in pending_event_proposals(ledger)],[proposal])
        service=EventReviewCommands(ledger,self.archive)
        member=Obj(id=99,bot=False,roles=[Obj(id=next(iter(STAFF_IDS)))])
        interaction=Obj(guild_id=GUILD_ID,user=member,guild=Obj(fetch_member=AsyncMock(return_value=member)),
                        response=Obj(defer=AsyncMock()),followup=Obj(send=AsyncMock()))
        await service.inspect(interaction,proposal)
        args=interaction.followup.send.call_args.kwargs
        self.assertTrue(args["ephemeral"])
        self.assertEqual(args["file"].filename,"event-proof.png")
        self.assertIn("20",args["embed"].description)
        member.roles=[]
        await service.inspect(interaction,proposal)
        self.assertNotIn("file",interaction.followup.send.call_args.kwargs)
        tree=discord.app_commands.CommandTree(discord.Client(intents=discord.Intents.none()))
        install_event_review(tree,service)
        self.assertIsNotNone(tree.get_command("eventreview",guild=discord.Object(id=GUILD_ID)))


    async def test_event_decision_draft_policy_independence_and_revision(self):
        from contributions_event_commands import EventDecisionCommands
        from novus_roles import STAFF_IDS
        key=self.store.retain(self.event,self.attestation,self.proof)
        ledger=ReviewLedger(self.root/"decisions.sqlite3")
        proposal="community:attendance:discord-event:42:10"
        ledger.submit(proposal,10,"events",self.event.end_time,{10:20},"council-draft-test",key,attestor_id=99)
        loader=AsyncMock()
        service=EventDecisionCommands(ledger,self.archive,loader,approved_policy_versions={"council-draft-test"})
        member=Obj(id=98,bot=False,roles=[Obj(id=next(iter(STAFF_IDS)))])
        interaction=Obj(id=123,guild_id=GUILD_ID,user=member,guild=Obj(fetch_member=AsyncMock(return_value=member)))
        with self.assertRaises(ValueError):
            await service.decide(interaction,proposal,1,"approve")
        loader.assert_not_awaited()
        with self.assertRaises(ValueError):
            await service.decide(interaction,proposal,2,"deny","Stale")
        member.id=99
        with self.assertRaises(PermissionError):
            await service.decide(interaction,proposal,1,"deny","Self review")
        member.id=98
        self.assertEqual(await service.decide(interaction,proposal,1,"deny","Independent denial"),"denied")
        with self.assertRaises(ValueError):
            await service.decide(interaction,proposal,1,"deny","Independent denial")
        self.assertEqual(ledger.totals(10)["points"],0)

    async def test_event_decision_rejects_wrong_attestation_and_revoked_staff(self):
        from contributions_event_commands import EventDecisionCommands
        from novus_roles import STAFF_IDS
        key=self.store.retain(self.event,self.attestation,self.proof)
        ledger=ReviewLedger(self.root/"decisions.sqlite3")
        wrong="community:attendance:discord-event:43:10"
        correct="community:attendance:discord-event:42:10"
        for proposal in (wrong,correct):
            ledger.submit(proposal,10,"events",self.event.end_time,{10:20},"council-draft-test",key,attestor_id=99)
        service=EventDecisionCommands(ledger,self.archive,AsyncMock())
        member=Obj(id=98,bot=False,roles=[Obj(id=next(iter(STAFF_IDS)))])
        interaction=Obj(id=123,guild_id=GUILD_ID,user=member,guild=Obj(fetch_member=AsyncMock(return_value=member)))
        with self.assertRaises(ValueError):
            await service.decide(interaction,wrong,1,"deny","Wrong proof")
        interaction.guild.fetch_member.side_effect=[member,Obj(id=98,bot=False,roles=[])]
        with self.assertRaises(PermissionError):
            await service.decide(interaction,correct,1,"deny","Revoked")
        with ledger.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_actions").fetchone()[0],0)


    async def test_future_approved_policy_needs_matching_current_primary(self):
        from contributions_event_commands import EventDecisionCommands
        from contributions_membership import MembershipSnapshot
        from novus_roles import STAFF_IDS
        key=self.store.retain(self.event,self.attestation,self.proof)
        ledger=ReviewLedger(self.root/"decisions.sqlite3")
        proposal="community:attendance:discord-event:42:10"
        ledger.submit(proposal,10,"events",self.event.end_time,{10:20},"approved-fixture",key,attestor_id=99)
        now=int(datetime.now(timezone.utc).timestamp())
        doc={"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,"generated_at":now,"complete":True,
             "roster":[{"wom_id":3,"rsn":"Main"}],"links":[{"wom_id":3,"discord_id":10,"primary":True}],
             "active_discord_ids":[10],"trial_discord_ids":[],"ineligible_wom_ids":[]}
        loader=AsyncMock(return_value=MembershipSnapshot(doc,now=now))
        service=EventDecisionCommands(ledger,self.archive,loader,approved_policy_versions={"approved-fixture"})
        member=Obj(id=98,bot=False,roles=[Obj(id=next(iter(STAFF_IDS)))])
        interaction=Obj(id=123,guild_id=GUILD_ID,user=member,guild=Obj(fetch_member=AsyncMock(return_value=member)))
        with self.assertRaises(ValueError):
            await service.decide(interaction,proposal,1,"approve")
        self.assertEqual(ledger.totals(10)["points"],0)
        doc["roster"][0]["wom_id"]=1
        doc["links"][0]["wom_id"]=1
        loader.return_value=MembershipSnapshot(doc,now=now)
        self.assertEqual(await service.decide(interaction,proposal,1,"approve"),"approved")
        self.assertEqual(ledger.totals(10)["points"],20)
        with self.assertRaises(ValueError):
            await service.decide(interaction,proposal,1,"approve")
        self.assertEqual(ledger.totals(10)["points"],20)


    async def test_attested_proof_correction_preserves_allocation_and_original_archive(self):
        from contributions_event_commands import EventDecisionCommands
        from contributions_membership import MembershipSnapshot
        from novus_roles import STAFF_IDS
        key=self.store.retain(self.event,self.attestation,self.proof)
        ledger=ReviewLedger(self.root/"correction.sqlite3")
        proposal="community:attendance:discord-event:42:10"
        ledger.submit(proposal,10,"events",self.event.end_time,{10:20},"council-draft-test",key,attestor_id=99)
        ledger.decide(proposal,"request:1",98,"correction",1,staff_ids={98},
                      active_recipient_ids={10},reason="Clarify screenshot")
        now=int(datetime.now(timezone.utc).timestamp())
        snapshot=MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
            "generated_at":now,"complete":True,"roster":[{"wom_id":1,"rsn":"Main"}],
            "links":[{"wom_id":1,"discord_id":10,"primary":True}],
            "active_discord_ids":[10],"trial_discord_ids":[],"ineligible_wom_ids":[]},now=now)
        service=EventDecisionCommands(ledger,self.archive,AsyncMock(return_value=snapshot))
        member=Obj(id=98,bot=False,roles=[Obj(id=next(iter(STAFF_IDS)))])
        interaction=Obj(id=123,guild_id=GUILD_ID,user=member,guild=Obj(fetch_member=AsyncMock(return_value=member)))
        replacement=Screenshot("image/png",b"\x89PNG\r\n\x1a\nreplacement")
        with self.assertRaises(PermissionError):
            await service.correct_proof(interaction,proposal,1,replacement,True)
        member.id=99
        with self.assertRaises(ValueError):
            await service.correct_proof(interaction,proposal,1,self.proof,True)
        self.assertEqual(await service.correct_proof(interaction,proposal,1,replacement,True),2)
        with ledger.transaction() as db:
            rows=db.execute("SELECT allocation,policy_version,evidence_ref FROM reviewed_proposals ORDER BY revision").fetchall()
        self.assertEqual(len(rows),2)
        self.assertEqual(tuple(rows[0])[:2],tuple(rows[1])[:2])
        self.assertEqual(self.store.read(rows[0][2])[1],self.proof)
        self.assertEqual(self.store.read(rows[1][2])[1],replacement)
        self.assertEqual(ledger.totals(10)["points"],0)
        with self.assertRaises(PermissionError):
            await service.decide(interaction,proposal,2,"deny","Not independent")
        member.id=98
        self.assertEqual(await service.decide(interaction,proposal,2,"deny","Independent review"),"denied")
