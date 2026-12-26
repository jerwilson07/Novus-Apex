"""Refresh ranking-related instructions in the existing plugin setup forum.
Keep user-authored instructions, links, screenshots and thread history intact.
Only an Apex-authored policy update is owned and maintained by this module.
"""
import logging
from novus_channels import GUILD_ID
from novus_roles import COUNCIL_IDS
from novus_brand_palette import CHAMPAGNE
from contributions_member_guide import GuidePublicationError,DROP_CHANNEL_ID,THREAD_NAME,publication_policy,JOIN_CHANNEL_ID,GUIDE_TOPIC

THREADS=("Dink Plugin Setup","RuneProfile Plugin Setup","WOM Plugin Setup")
TITLE="NOVUS | Ranking System Update"

def text_for(name,guide,policy,*,preview=False):
    """Supplement the original installation steps, rather than replace them."""
    destination=f"<#{guide}>" if guide!=JOIN_CHANNEL_ID else f"**Explore Novus → Ranking System** in <#{guide}>"
    tail=f"\n\n**Rank progression:** Use /rank. For points, eligibility and full rules, see {destination}."+(" Effective January 1." if preview else "")
    if name==THREADS[0]:
        drop=policy["drop"]
        return ("Continue using the Dink installation and notification settings in the original posts above. "
                "The new ranking system uses verified Dink drop evidence as the preferred source for loot contributions. "
                "If detection is unavailable, use the manual drop submission workflow. Submit within "
                f"**{drop['manual_window_days']} days**; keep the original proof and accurate party information.\n\n"
                f"**Drop credit:** {drop['gp_per_point']:,} GP per CP, maximum {drop['maximum_points_per_person_per_drop']} CP per eligible person per drop. "
                "Applicable floors, group eligibility and actual party size determine the individual share. FFA does not qualify. "
                "A notification alone is not a guaranteed award; duplicate or unverified evidence is held for review."+tail)
    if name==THREADS[1]:
        return ("Keep the RuneProfile installation and sync steps in the original posts above. "
                "**RuneProfile is strongly recommended**, not mandatory for ranking. Sync your verified primary account for automatic detection of supported achievements.\n\n"
                "**No RuneProfile?** Use /rank → Submit Achievement to provide proof for manual review. "
                "Unsupported or missing detections can also be submitted there. Unverified achievements receive zero CP until confirmed. "
                "Only the approved one-time achievement list qualifies for retroactive launch credit. "
                "Cosmetics and retroactive CP do not count toward trial graduation."+tail)
    if name==THREADS[2]:
        return ("Keep the WOM installation instructions and account update steps in the original posts above. "
                "WOM supplies verified roster membership, account identity, raid KC and competition progress.\n\n"
                "**Link your primary RSN** with /rsn or the green Verify button; contact staff if the link is incorrect. "
                "Ordinary raid or boss KC is not CP by itself.\n\n"
                "**Tenure:** A confirmed departure makes tenure inactive. Rejoining within 48 hours restores prior eligible tenure, excluding time outside Novus. "
                "After 48 hours, tenure starts from your most recent genuine rejoin. Confirmed RSN changes preserve continuity."+tail)
    raise GuidePublicationError("Unknown plugin thread")

def forum_name(name):
    return name.replace("｜","|").replace("│","|").replace("┃","|").rsplit("|",1)[-1].strip().casefold()=="plugin-setup"

async def publish_plugins(bot,env,guide_id):
    import discord
    policy,preview=publication_policy(env)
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
            if (m.author.id==bot.user.id and m.webhook_id is None and not m.content
                    and not m.attachments and not m.components and len(m.embeds)==1 and m.embeds[0].title==TITLE):
                updates.append(m)
        if len(updates)>1:raise GuidePublicationError("Duplicate plugin guidance")
        selected.append((thread,updates[0] if updates else None,thread.archived))
    # All three thread identities and starter messages have been verified first.
    for thread,existing,archived in selected:
        embed=discord.Embed(title=TITLE,description=(("**Effective January 1, 2027**\n\n" if preview else "")+text_for(thread.name,guide.id,policy,preview=preview)),color=CHAMPAGNE)
        if existing and existing.embeds[0].description==embed.description and existing.embeds[0].colour==embed.colour:
            continue
        if archived:await thread.edit(archived=False,reason="Refresh existing Novus plugin instructions")
        try:
            if existing:
                message=await existing.edit(embed=embed,allowed_mentions=discord.AllowedMentions.none())
            else:
                message=await thread.send(embed=embed,allowed_mentions=discord.AllowedMentions.none(),silent=True)
            fresh=await thread.fetch_message(message.id)
            if fresh.author.id!=bot.user.id or len(fresh.embeds)!=1 or fresh.embeds[0].title!=TITLE or fresh.embeds[0].description!=embed.description:
                raise GuidePublicationError("Plugin guidance readback mismatch")
        finally:
            if archived:await thread.edit(archived=True,reason="Restore original forum archive state")
    logging.info("Novus plugin ranking updates verified threads=%s",len(selected))
