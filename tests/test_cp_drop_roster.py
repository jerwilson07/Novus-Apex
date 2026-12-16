import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from contributions_drop_catalogue import ItemCatalogue
from contributions_drop_roster import RosterSelection,InteractiveRosterView,GuestModal,estimate_selection
from contributions_valuation import CatalogueEntry,Quote
from contributions_manual_drop import DropDraft
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID

def snapshot(now):
    return MembershipSnapshot({"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,
        "complete":True,"generated_at":now,"active_discord_ids":[1,2],"trial_discord_ids":[],
        "ineligible_wom_ids":[],"roster":[{"wom_id":11,"rsn":"alice"},{"wom_id":22,"rsn":"bob"}],
        "links":[{"wom_id":11,"discord_id":1,"primary":True},{"wom_id":22,"discord_id":2,"primary":True}]},now=now)

class RosterTests(unittest.IsolatedAsyncioTestCase):
    async def test_roster_validation(self):
        now=int(time.time())
        s=snapshot(now)
        self.assertTrue(RosterSelection(1).eligible_size)
        self.assertFalse(RosterSelection(1,(),1).eligible_size)
        r=RosterSelection(1,(2,),1)
        self.assertTrue(r.eligible_size)
        self.assertEqual(r.size,3)
        self.assertEqual([p.rsn for p in r.resolve(s,now=now)],["alice","bob"])
        with self.assertRaises(ValueError):
            r.resolve(s,now=now+121)
        with self.assertRaises(ValueError):
            RosterSelection(1,(3,)).resolve(s,now=now)
        for ids,count in [((1,),0),((2,2),0),((2,),99),((),-1)]:
            with self.assertRaises(ValueError):
                RosterSelection(1,ids,count)

    async def test_view_updates_only_verified_selection(self):
        draft=DropDraft(1,ItemCatalogue([{"id":20997,"name":"Twisted bow"}]).resolve("item:20997"),99)
        provider=AsyncMock(return_value=snapshot(int(time.time())))
        view=InteractiveRosterView(draft,provider)
        self.assertEqual(len(view.children),5)
        self.assertEqual(GuestModal(view).count.default,"0")
        i=SimpleNamespace(guild_id=GUILD_ID,user=SimpleNamespace(id=1),
            response=SimpleNamespace(defer=AsyncMock(),send_message=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),edit_original_response=AsyncMock())
        await view.change(i,member_ids=(2,),guest_count=1)
        self.assertEqual(view.selection.size,3)
        i.edit_original_response.assert_awaited_once()
        await view.change(i,member_ids=(3,))
        self.assertEqual(view.selection.ids,(1,2))
        i.followup.send.assert_awaited_once()
        i.user.id=99
        await view.change(i,guest_count=0)
        self.assertEqual(view.selection.guest_count,1)
        i.response.send_message.assert_awaited_once()

    async def test_provisional_estimate(self):
        draft=DropDraft(1,ItemCatalogue([{"id":20997,"name":"Twisted bow"}]).resolve("item:20997"),99)
        provider=AsyncMock(return_value=(CatalogueEntry(20997,"fixture"),Quote(20997,300_000_000,1,1)))
        now=int(time.time())
        roster=RosterSelection(1,(2,),1)
        result=await estimate_selection(draft,roster,roster.resolve(snapshot(now),now=now),provider)
        self.assertEqual(result["awards"],{1:100,2:100})
        self.assertEqual(result["effective_gp"],300_000_000)
        result=await estimate_selection(draft,roster,roster.resolve(snapshot(now),now=now),provider,distribution="ffa")
        self.assertEqual(result["status"],"ffa_review_required")
        self.assertEqual(result["awards"],{})
        invalid=RosterSelection(1,(),1)
        result=await estimate_selection(draft,invalid,invalid.resolve(snapshot(now),now=now),provider)
        self.assertEqual(result["status"],"insufficient_clan_participants")
        provider.return_value=(CatalogueEntry(999,"fixture"),Quote(999,300_000_000,1,1))
        self.assertIsNone(await estimate_selection(draft,roster,roster.resolve(snapshot(now),now=now),provider))
