import unittest
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock, patch
import discord
from contributions_manual_achievement_discord import AchievementRankView,ProofModal,ReviewActions,AchievementService,ACHIEVEMENTS
from contributions_policy import GUILD_ID

class AchievementComponentTests(unittest.IsolatedAsyncioTestCase):
    async def test_existing_rank_button_and_staff_queue(self):
        service=Obj(picker=AsyncMock(),queue=AsyncMock())
        ordinary=AchievementRankView(service,10)
        self.assertEqual([item.label for item in ordinary.children],['Submit Achievement'])
        staff=AchievementRankView(service,10,staff=True)
        self.assertEqual([item.label for item in staff.children],['Submit Achievement','Review Achievements'])
        interaction=Obj(guild_id=GUILD_ID,user=Obj(id=10,bot=False),response=Obj(send_message=AsyncMock()))
        self.assertTrue(await ordinary.interaction_check(interaction))
        await ordinary.children[0].callback(interaction)
        service.picker.assert_awaited_once_with(interaction,10)
        interaction.user.id=11
        self.assertFalse(await ordinary.interaction_check(interaction))
        interaction.response.send_message.assert_awaited_once()
    async def test_upload_modal_and_staff_verify(self):
        service=Obj(decide=AsyncMock())
        modal=ProofModal(service,10,'ancient fabric')
        self.assertIsInstance(modal.proof,discord.ui.FileUpload)
        self.assertEqual(modal.title,'Submit Achievement')
        review=ReviewActions(service,99,'achievement:ancient_fabric:10',1)
        self.assertEqual([item.label for item in review.children],['Verify Proof','Deny'])
        interaction=Obj(user=Obj(id=99,bot=False),guild_id=GUILD_ID)
        await review.children[0].callback(interaction)
        service.decide.assert_awaited_once_with(interaction,99,'achievement:ancient_fabric:10',1,'verified')

    async def test_picker_holds_claims_from_changed_primary(self):
        service=Obj(member=AsyncMock(return_value=Obj()),claims=Obj(current=Mock()))
        interaction=Obj(response=Obj(defer=AsyncMock()),followup=Obj(send=AsyncMock()))
        for state in ('pending','verified','denied'):
            with self.subTest(state=state):
                interaction.followup.send.reset_mock()
                service.claims.current.return_value={
                    'ancient fabric':{'wom_id':1,'state':state,'reason':'old reason'},
                    'radiant oathplate':None,
                }
                with patch('contributions_manual_achievement_discord.primary',return_value=(2,'New Primary')):
                    await AchievementService.picker(service,interaction,10)
                kwargs=interaction.followup.send.await_args.kwargs
                self.assertTrue(kwargs['ephemeral'])
                self.assertIn('Primary changed · Staff review required',[f.name for f in kwargs['embed'].fields])
                self.assertIn('Available to submit',[f.name for f in kwargs['embed'].fields])
                self.assertNotIn('old reason','\n'.join(f.value for f in kwargs['embed'].fields))
                self.assertEqual(set(o.value for o in kwargs['view'].children[0].options),set(ACHIEVEMENTS)-{'ancient fabric'})
                self.assertIn('New Primary', kwargs['embed'].description)


    async def test_picker_hides_automatic_positives_and_preserves_manual_fallback(self):
        automatic=set(ACHIEVEMENTS)-{"ancient fabric","radiant oathplate"}
        service=Obj(member=AsyncMock(return_value=Obj()),claims=Obj(current=Mock(return_value={})),
            load_automatic=AsyncMock(return_value=automatic))
        interaction=Obj(response=Obj(defer=AsyncMock()),followup=Obj(send=AsyncMock()))
        with patch('contributions_manual_achievement_discord.primary',return_value=(2,'Vecs')):
            await AchievementService.picker(service,interaction,10)
            kwargs=interaction.followup.send.await_args.kwargs
            self.assertEqual({o.value for o in kwargs['view'].children[0].options},{"ancient fabric","radiant oathplate"})
            self.assertIn("14 already verified",kwargs['embed'].description)
            self.assertIsNone(kwargs['embed'].footer.text)
            service.load_automatic.assert_awaited_once_with(10,2,"Vecs")
            service.load_automatic.side_effect=ValueError("unavailable")
            await AchievementService.picker(service,interaction,10)
            kwargs=interaction.followup.send.await_args.kwargs
            self.assertEqual({o.value for o in kwargs['view'].children[0].options},set(ACHIEVEMENTS))
            self.assertIn("RuneProfile unavailable",kwargs['embed'].description)
