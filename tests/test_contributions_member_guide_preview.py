import json
from datetime import datetime,timezone
from pathlib import Path
from unittest import TestCase
from contributions_member_guide import publication_policy,render,PREVIEW_BANNER,TITLES,pin_description,PIN_TITLE
from contributions_manual_achievement_discord import AchievementService
from contributions_plugin_guides import owned_update,THREADS,TITLE

class MemberGuidePreviewTests(TestCase):
    def test_read_only_preview(self):
        policy,preview=publication_policy({})
        self.assertTrue(preview)
        self.assertFalse(policy["approved"])
        self.assertFalse(any(policy["activation"].values()))
        sections=render(policy,preview=preview)
        self.assertEqual(len(sections),len(TITLES))
        self.assertTrue(sections[0][1].startswith(PREVIEW_BANNER))
        self.assertIn("January 1, 2027",sections[0][1])

    def test_branding_preserves_old_pin_and_channel_binding(self):
        from types import SimpleNamespace
        from contributions_member_guide import GUIDE_CHANNEL_ID,GUIDE_TOPIC,LEGACY_GUIDE_TOPIC,guide_channel_matches,PREVIOUS_PIN_TITLE
        self.assertEqual(PREVIOUS_PIN_TITLE,"NOVUS | Clan Points")
        for topic,name in ((LEGACY_GUIDE_TOPIC,"clan-points"),(GUIDE_TOPIC,"novus-points"),(GUIDE_TOPIC,"novus-points-system")):
            self.assertTrue(guide_channel_matches(SimpleNamespace(id=GUIDE_CHANNEL_ID,topic=topic,name=name)))
            self.assertFalse(guide_channel_matches(SimpleNamespace(id=1,topic=topic,name=name)))
        policy,preview=publication_policy({})
        body=pin_description(policy,preview)
        self.assertIn("1M GP = 1 NP",body)
        self.assertNotRegex(body,r"\bCP\b")

    def test_submission_cutoff_inclusive(self):
        svc=AchievementService.__new__(AchievementService)
        svc.submission_starts_at=datetime(2027,1,1,5,tzinfo=timezone.utc)
        self.assertFalse(svc.submissions_open(datetime(2027,1,1,4,59,59,tzinfo=timezone.utc)))
        self.assertTrue(svc.submissions_open(datetime(2027,1,1,5,tzinfo=timezone.utc)))

    def test_reference_is_short_and_points_to_dropdown(self):
        policy,preview=publication_policy({})
        body=pin_description(policy,preview)
        self.assertEqual(PIN_TITLE,"Novus Points")
        self.assertLess(len(body),600)
        self.assertIn("Explore Novus → Ranking System",body)
        self.assertNotIn("thread",body)

    def test_only_exact_apex_addendum_can_be_removed(self):
        from types import SimpleNamespace as NS
        base=dict(id=11,author=NS(id=42),webhook_id=None,content="",
                  attachments=[],components=[],embeds=[NS(title=TITLE)])
        self.assertTrue(owned_update(NS(**base),42))
        for changes in (
            dict(author=NS(id=43)),dict(webhook_id=8),dict(content="Setup steps"),
            dict(attachments=[object()]),dict(components=[object()]),
            dict(embeds=[NS(title="Install Dink")]),dict(embeds=[]),
        ):
            self.assertFalse(owned_update(NS(**{**base,**changes}),42))

class PluginCleanupTests(__import__("unittest").IsolatedAsyncioTestCase):
    async def test_retires_only_exact_addenda_and_does_not_repost(self):
        from types import SimpleNamespace as NS
        from unittest.mock import Mock,AsyncMock
        import discord
        from novus_channels import GUILD_ID
        from novus_roles import COUNCIL_IDS
        from contributions_plugin_guides import publish_plugins,THREADS,TITLE
        from contributions_member_guide import JOIN_CHANNEL_ID
        async def iterator(values):
            for v in values:yield v
        guild=Mock()
        guild.id=GUILD_ID
        guild.me=object()
        guild.fetch_member=AsyncMock(return_value=NS(roles=[NS(id=next(iter(COUNCIL_IDS)))]))
        forum=Mock(spec=discord.ForumChannel)
        forum.id=5
        forum.name="plugin-setup"
        guild.channels=[forum]
        guide=Mock(spec=discord.TextChannel)
        guide.guild=guild
        guide.id=JOIN_CHANNEL_ID
        guide.name="join-novus"
        guild.get_channel.return_value=guide
        bot=NS(user=NS(id=42),get_guild=lambda _:guild)
        threads=[];updates=[];originals=[]
        def build_thread(i,name):
            thread=NS(id=100+i,parent_id=forum.id,name=name,owner_id=7,locked=False,archived=i==2,
                      edit=AsyncMock(),send=AsyncMock())
            original=NS(id=thread.id,author=NS(id=7,bot=False),webhook_id=None,content="Setup instructions",
                        embeds=[],attachments=[],components=[],delete=AsyncMock())
            update=NS(id=200+i,author=NS(id=42,bot=True),webhook_id=None,content="",embeds=[NS(title=TITLE)],attachments=[],components=[])
            other=NS(id=300+i,author=NS(id=42,bot=True),webhook_id=None,content="",embeds=[NS(title="Other panel")],attachments=[],components=[],delete=AsyncMock())
            messages={m.id:m for m in (original,update,other)}
            async def delete():messages.pop(update.id)
            update.delete=AsyncMock(side_effect=delete)
            async def fetch(mid):
                if mid not in messages:
                    raise discord.NotFound(NS(status=404,reason="Not Found"),"Missing")
                return messages[mid]
            thread.fetch_message=AsyncMock(side_effect=fetch)
            thread.history=lambda **_:iterator(list(messages.values()))
            return thread,update,original,other
        others=[]
        for i,name in enumerate(THREADS):
            thread,update,original,other=build_thread(i,name)
            threads.append(thread);updates.append(update);originals.append(original);others.append(other)
        guild.active_threads=AsyncMock(return_value=threads[:2])
        forum.archived_threads=lambda **_:iterator(threads[2:])
        await publish_plugins(bot,{},JOIN_CHANNEL_ID)
        await publish_plugins(bot,{},JOIN_CHANNEL_ID)
        for update in updates:update.delete.assert_awaited_once()
        for message in originals+others:message.delete.assert_not_awaited()
        for thread in threads:thread.send.assert_not_awaited()
        self.assertEqual(threads[2].edit.await_count,2)

class NoDropsGuidePublicationTests(__import__("unittest").IsolatedAsyncioTestCase):
    async def test_deleted_drop_reference_is_never_recreated(self):
        from types import SimpleNamespace as NS
        from unittest.mock import AsyncMock,Mock
        from contributions_member_guide import publish,GUIDE_CHANNEL_ID,GUIDE_TOPIC,JOIN_CHANNEL_ID,PREFIX,TITLES
        from novus_channels import SYNC_BOT_ID
        async def history(**kwargs):
            for title in (PREFIX+TITLES[0],*TITLES[1:]):
                yield NS(author=NS(id=SYNC_BOT_ID),webhook_id=None,embeds=[NS(title=title)])
        guide=NS(id=GUIDE_CHANNEL_ID,name="novus-points-system",topic=GUIDE_TOPIC,history=history,send=AsyncMock())
        guild=NS(me=object(),text_channels=[guide],fetch_channel=AsyncMock(),get_channel=Mock())
        bot=NS(get_guild=lambda _:guild)
        self.assertEqual(await publish(bot,{}),GUIDE_CHANNEL_ID)
        guild.fetch_channel.assert_not_awaited()
        guild.get_channel.assert_not_called()
        guide.send.assert_not_awaited()
        guild.text_channels=[]
        self.assertEqual(await publish(bot,{}),JOIN_CHANNEL_ID)
        guild.fetch_channel.assert_not_awaited()
