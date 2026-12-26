import unittest
from unittest.mock import AsyncMock
import discord
from types import SimpleNamespace as NS
from datetime import date
from cp_council_rank_pilot import allowed,render,validate_document,estimated_rank_up,validate_audit_document,audit_embed,audit_page_count,RankView,EvidenceAuditView,fresh_council,achievement_projection_policy,cooldown_message
from contributions_policy import GUILD_ID
from novus_roles import COUNCIL_IDS

class CouncilRankTests(unittest.TestCase):
    def test_projection_uses_canonical_values_and_rejects_drift(self):
        from contributions_ranking_preview import load_draft
        from contributions_manual_achievement import ACHIEVEMENTS
        policy = load_draft()
        projected = achievement_projection_policy(policy)
        self.assertEqual(projected["fixed_points"]["menaphite ornament kit"], 50)
        for key, row in ACHIEVEMENTS.items():
            self.assertEqual(projected["fixed_points"][key], row[1])
        projected["fixed_points"]["menaphite ornament kit"] = 75
        self.assertEqual(policy["fixed_points"]["menaphite ornament kit"], 50)
        with self.assertRaisesRegex(ValueError, "Manual achievement policy drift"):
            achievement_projection_policy(projected)

    def test_access(self):
        for role in COUNCIL_IDS:
            user=NS(id=1,bot=False,roles=[NS(id=role)])
            self.assertTrue(allowed(NS(guild_id=GUILD_ID,user=user)))
            self.assertFalse(allowed(NS(guild_id=1,user=user)))
            user.bot=True
            self.assertFalse(allowed(NS(guild_id=GUILD_ID,user=user)))
        self.assertFalse(allowed(NS(guild_id=GUILD_ID,user=NS(bot=False,roles=[]))))
    def test_nonce(self):
        with self.assertRaises(ValueError):
            validate_document({"nonce":"wrong","snapshot":{},"evidence":None},"right",1)
    def test_render_and_missing_evidence(self):
        p={"username":"Vecs","current_rank":"inquisitor","completed_months":4,"tenure_extra_days":9,"lifetime":0}
        board={"cp":1015,"items":[],"official_podium_counts":{"firsts":14,"seconds":7,"thirds":2}}
        ach={"cp":2550,"ca_tier":"Grandmaster","items":[{"achievement":"master ca","cp":500},{"achievement":"grandmaster ca","cp":1000}],"unverified_unlocks":["radiant oathplate"]}
        row={"effective_tenure_date":date(2026,8,6)}
        for section in ("overview","breakdown","achievements","pbs"):
            embed=render(p,board,ach,row,None,section)
            self.assertIsNone(embed.footer.text)
            if section != "overview":
                self.assertIn("projected",embed.description)
            else:
                self.assertIn("Projected Clan Points",[f.name for f in embed.fields])
            self.assertTrue(len(embed.fields)>0)
        e=render(p,board,ach,row,None)
        self.assertIn("3,565 CP",e.fields[1].value)
        e=render(p,board,None,row,None)
        self.assertIn("partial",e.fields[2].value)
        self.assertIn("🟨",e.fields[2].value)
        self.assertIn("Missing evidence is not zero",e.fields[-1].value)

    def test_mobile_format_and_no_leaderboard_score(self):
        p={"username":"Vecs","current_rank":"inquisitor","completed_months":4,"tenure_extra_days":10,"lifetime":0}
        board={"cp":10,"items":[{"place":4,"cp":10}],"official_podium_counts":{"firsts":0,"seconds":0,"thirds":0}}
        ach={"cp":600,"ca_tier":"Master","items":[{"achievement":"master ca","cp":500},{"achievement":"dizana's quiver","cp":100}],"unverified_unlocks":[]}
        row={"effective_tenure_date":date(2026,8,6)}
        pb=render(p,board,ach,row,None,"pbs")
        self.assertNotIn("Leaderboard points",[f.name for f in pb.fields])
        self.assertIn("4th × 1 · **10 CP**",pb.fields[0].value)
        self.assertNotIn("1 placements",pb.fields[0].value)
        unlocks=render(p,board,ach,row,None,"achievements")
        self.assertIn("Master CA",unlocks.fields[0].value)
        self.assertIn("Dizana's Quiver",unlocks.fields[1].value)
        self.assertIn("600 CP",unlocks.description)
        self.assertIn("10 CP",pb.description)
        self.assertNotIn("1st",pb.fields[0].value)
        self.assertEqual(unlocks.title,"NOVUS | Achievements")
        self.assertIsNone(render(p,board,ach,row,"https://example.com/avatar.png","achievements").thumbnail.url)
        overview=render(p,board,ach,row,None)
        self.assertIn("Inquisitor",overview.fields[0].value)
        self.assertNotIn("■",overview.fields[-2].value)
        self.assertIn("🟨",next(f.value for f in overview.fields if f.name=="Next Rank"))
        self.assertTrue(all(f.value.endswith("\n\u200b") for f in overview.fields if f.name in ("Current Rank","Projected Clan Points","Next Rank")))
        self.assertEqual(cooldown_message(3.2),"Rank progress is available again in 4s.")
        self.assertEqual(next(f.value for f in overview.fields if f.name=="Estimated Rank Up"),"Pending")
        self.assertNotIn("Approved CP",[f.name for f in overview.fields])
        self.assertNotIn("Awarded CP",[f.name for f in overview.fields])
        breakdown=render(p,board,ach,row,None,"breakdown")
        self.assertIn("Awarded CP",[f.name for f in breakdown.fields])
        self.assertIn("Combat Achievements · **500 CP**",breakdown.fields[0].value)
        self.assertIn("Personal Bests · **10 CP**",breakdown.fields[0].value)
        full=render({**p}, {**board,"cp":2000},ach,row,None)
        self.assertIn("🟩"*5+"  100%",full.fields[-2].value)

    def test_estimated_rank_up_later_of_pace_and_tenure(self):
        today=date(2026,12,16)
        row={"effective_tenure_date":date(2026,8,6)}
        req={"points":{"remaining":0},"tenure":{"remaining":2,"required":6},"approval_required":False}
        self.assertEqual(estimated_rank_up(req,{},row,complete=True,today=today),"Feb 6, 2027")
        req["points"]["remaining"]=600
        self.assertEqual(estimated_rank_up(req,{"weekly_pace":300},row,complete=True,today=today),"Feb 6, 2027")
        self.assertEqual(estimated_rank_up(req,{"weekly_pace":50},row,complete=True,today=today),"Mar 10, 2027")
        self.assertEqual(estimated_rank_up(req,{},row,complete=True,today=today),"Pending")
        self.assertEqual(estimated_rank_up(req,{"weekly_pace":300},row,complete=False,today=today),"Awaiting complete CP evidence")
        req["ca"]={"required":"master","current":None,"met":None}
        self.assertEqual(estimated_rank_up(req,{"weekly_pace":300},row,complete=True,today=today),"Pending CA / raid KC requirements")
    def test_evidence_audit_validation_and_privacy(self):
        issue={"discord_id":123456789012345678,"membership":"member","issue":"primary_outside_roster"}
        stamp=1800000000
        payload={"schema_version":1,"nonce":"abc","generated_at":stamp,"issues":[issue]}
        rows=validate_audit_document(payload,"abc",stamp+2)
        self.assertEqual(rows,[issue])
        e=audit_embed(rows)
        self.assertIn("1 unresolved evidence record",e.description)
        self.assertIn("not in the current WOM clan roster",e.fields[0].value)
        self.assertIn("Council only",e.footer.text)
        self.assertIn("No unresolved",audit_embed([]).description)
        for malformed in (
            dict(payload,nonce="bad"),
            dict(payload,generated_at=stamp-31),
            dict(payload,issues=[issue,issue]),
            dict(payload,issues=[dict(issue,issue="unknown")]),
            dict(payload,issues=[dict(issue,issue="trial_start_unverified")]),
            dict(payload,issues=[dict(issue,rsn="private")]),
            dict(payload,issues=[dict(issue,discord_id=True)]),
        ):
            with self.assertRaises(ValueError):
                validate_audit_document(malformed,"abc",stamp)
        many=[dict(issue,discord_id=issue["discord_id"]+i) for i in range(40)]
        card=audit_embed(many)
        self.assertLessEqual(len(card.fields[0].value),1024)
        self.assertEqual(audit_page_count(many),5)
        ids=[f"<@{x['discord_id']}>" for x in many]
        rendered="\n".join(field.value for page in range(5) for field in audit_embed(many,page).fields)
        self.assertTrue(all(uid in rendered for uid in ids))

class EvidenceAuditViewTests(unittest.IsolatedAsyncioTestCase):
    async def test_fallback_and_pages_require_current_council(self):
        did=123456789012345678
        roles=[NS(id=next(iter(COUNCIL_IDS)))]
        member=NS(id=did,bot=False,roles=roles)
        guild=NS(fetch_member=AsyncMock(return_value=member))
        interaction=NS(guild_id=GUILD_ID,user=member,guild=guild,
            response=NS(send_message=AsyncMock(),edit_message=AsyncMock(),defer=AsyncMock()),
            edit_original_response=AsyncMock(),followup=NS(send=AsyncMock()))
        issues=[{"discord_id":did+i,"membership":"member","issue":"tenure_unverified"} for i in range(12)]
        loader=AsyncMock(return_value=issues)
        fallback=RankView(did,None,audit_loader=loader)
        self.assertEqual([child.label for child in fallback.children],["Evidence Audit"])
        self.assertTrue(await fresh_council(interaction,did))
        await fallback.show(interaction,"audit")
        loader.assert_awaited_once_with(interaction)
        view=interaction.edit_original_response.await_args.kwargs["view"]
        self.assertIsInstance(view,EvidenceAuditView)
        self.assertTrue(await view.interaction_check(interaction))
        await view.show_page(interaction,1)
        self.assertIn("Page 2/2",interaction.response.edit_message.await_args.kwargs["embed"].footer.text)
        guild.fetch_member.return_value=NS(id=did,bot=False,roles=[])
        self.assertFalse(await view.interaction_check(interaction))
        interaction.response.send_message.assert_awaited_once()

    async def test_rank_progression_opens_with_achievement_actions(self):
        did=123456789012345678
        member=NS(id=did,bot=False,roles=[NS(id=next(iter(COUNCIL_IDS)))])
        interaction=NS(guild_id=GUILD_ID,user=member,guild=NS(fetch_member=AsyncMock(return_value=member)),
            response=NS(send_message=AsyncMock(),edit_message=AsyncMock(),defer=AsyncMock()),
            edit_original_response=AsyncMock(),followup=NS(send=AsyncMock()))
        service=NS(picker=AsyncMock(),queue=AsyncMock())
        loader=AsyncMock(return_value=[])
        renderer=lambda section: discord.Embed(title=section)
        view=RankView(did,renderer,audit_loader=loader,rank_actions=(service,True,True))
        self.assertEqual([child.label for child in view.children],
                         ["View Breakdown","Submit Achievement","Review Achievements"])
        await view.children[1].callback(interaction)
        service.picker.assert_awaited_once_with(interaction,did)
        await view.children[2].callback(interaction)
        service.queue.assert_awaited_once_with(interaction,did)
        await view.show(interaction,"breakdown")
        breakdown=interaction.response.edit_message.await_args.kwargs["view"]
        self.assertIn("Evidence Audit",[getattr(child,"label",None) for child in breakdown.children])
        await breakdown.show(interaction,"overview")
        restored=interaction.response.edit_message.await_args.kwargs["view"]
        self.assertEqual([child.label for child in restored.children],
                         ["View Breakdown","Submit Achievement","Review Achievements"])
        no_submit=RankView(did,renderer,rank_actions=(service,False,True))
        self.assertEqual([child.label for child in no_submit.children],
                         ["View Breakdown","Review Achievements"])
