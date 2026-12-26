"""Retire only Apex's redundant ranking addenda in the existing setup forum.

Original user-authored instructions, links, screenshots and thread history
remain untouched. Ranking rules live in #clan-points; do not repost addenda.
"""
import logging
from novus_channels import GUILD_ID
from novus_roles import COUNCIL_IDS
from contributions_member_guide import GuidePublicationError,JOIN_CHANNEL_ID,GUIDE_TOPIC

THREADS=("Dink Plugin Setup","RuneProfile Plugin Setup","WOM Plugin Setup")
TITLE="NOVUS | Ranking System Update"

def owned_update(message,bot_id):
    return (message.author.id==bot_id and message.webhook_id is None
            and not message.content and not message.attachments and not message.components
            and len(message.embeds)==1 and message.embeds[0].title==TITLE)

def forum_name(name):
    return name.replace("｜","|").replace("│","|").replace("┃","|").rsplit("|",1)[-1].strip().casefold()=="plugin-setup"

async def publish_plugins(bot,env,guide_id):
    import discord
    guild=bot.get_guild(GUILD_ID)
    if guild is None or guild.me is None:raise GuidePublicationError("Pinned guild unavailable")
    forums=[c for c in guild.channels if isinstance(c,discord.ForumChannel) and forum_name(c.name)]
    guide=guild.get_channel(guide_id)
    guide_valid=(isinstance(guide,discord.TextChannel) and guide.guild.id==GUILD_ID
        and ((guide.id==JOIN_CHANNEL_ID and "join-novus" in guide.name.casefold()) or (guide.topic==GUIDE_TOPIC and guide.name.endswith("clan-points"))))
    if len(forums)!=1 or not guide_valid:raise GuidePublicationError("Plugin forum or ranking guide ambiguous")
    forum=forums[0]
    # Fetch active and archived forum posts; never create replacement threads.
    candidates={t.id:t for t in await guild.active_threads() if t.parent_id==forum.id and t.name in THREADS}
    async for t in forum.archived_threads(limit=100):
        if t.parent_id==forum.id and t.name in THREADS:candidates[t.id]=t
    selected=[]
    for name in THREADS:
        matches=[t for t in candidates.values() if t.name==name]
        if len(matches)!=1:raise GuidePublicationError("Plugin thread missing or ambiguous")
        thread=matches[0]
        if thread.locked:raise GuidePublicationError("Plugin thread locked")
        original=await thread.fetch_message(thread.id)
        if (original.author.bot or original.webhook_id or original.author.id!=thread.owner_id
                or not (original.content or original.embeds or original.attachments)):
            raise GuidePublicationError("Original instructions unavailable")
        owner=await guild.fetch_member(original.author.id)
        if not COUNCIL_IDS.intersection(r.id for r in owner.roles):
            raise GuidePublicationError("Unverified original instruction author")
        # Existing human instructions are the base; only identify our own exact addendum.
        updates=[]
        async for m in thread.history(limit=100):
            if m.id!=thread.id and owned_update(m,bot.user.id):
                updates.append(m)
        if len(updates)>1:raise GuidePublicationError("Duplicate plugin guidance")
        selected.append((thread,updates[0] if updates else None,thread.archived))
    # Validate every thread and original starter before deleting anything.
    removed=0
    for thread,existing,archived in selected:
        if existing is None:
            continue
        if archived:
            await thread.edit(archived=False,reason="Remove redundant Novus ranking addendum")
        try:
            # Recheck the exact message immediately prior to deletion; never
            # delete human messages, old installation steps, or other bot posts.
            try:
                current=await thread.fetch_message(existing.id)
            except discord.NotFound:
                continue
            if current.id==thread.id or not owned_update(current,bot.user.id):
                raise GuidePublicationError("Plugin update changed; preserved")
            await current.delete()
            try:
                await thread.fetch_message(current.id)
            except discord.NotFound:
                removed+=1
            else:
                raise GuidePublicationError("Plugin update deletion not verified")
        finally:
            if archived:
                await thread.edit(archived=True,reason="Restore original forum archive state")
    logging.info("Novus plugin ranking addenda retired verified threads=%s removed=%s",len(selected),removed)
