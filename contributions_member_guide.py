"""Render and maintain a single policy-backed member ranking guide.
No CP, roles, membership, or other channel messages are modified.
"""
import json
import logging
from novus_channels import GUILD_ID,SYNC_BOT_ID
from novus_roles import MEMBER_ROLE_ID,TRIAL_MEMBER_ROLE_ID,STAFF_IDS
from novus_emojis import EMOJIS,EMOJI_DATA,rank_label,refresh_prestige_rank_icons
from pathlib import Path
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from achievement_sprites import with_achievement_icon,bind_application_sprites

CATEGORY_ID=1532824279391928563
CHANNEL_NAME="ranking-system"
TOPIC="NOVUS | Ranking System • Official Clan Points guide"
PREFIX="NOVUS | "
PREVIEW_BANNER="**Launch: January 1, 2027**\nCP earnings, retroactive credit, achievement submissions and new rank placement are not active yet. The values below are the planned launch rules. Existing ranks remain in effect until activation.\n\n"
SOURCE_LABELS={"cox":"Chambers of Xeric","tob":"Theatre of Blood","toa":"Tombs of Amascut","tfa":"The Fractured Archive",
    "nightmare":"Nightmare / Phosani","yama":"Yama","dt2":"Desert Treasure II","colosseum":"Fortis Colosseum","nex":"Nex","doom":"Doom of Mokhaiotl"}
RAIDS=("cox","tob","toa","tfa")
SOURCES=RAIDS+("nightmare","yama","dt2","colosseum","nex","doom")
TITLES=("Ranking System","Rank Progression","Achievements & Cosmetics","Community & Personal Bests","Drop Valuation")+tuple(SOURCE_LABELS[k] for k in SOURCES)
MEGAS=dict(zip(RAIDS,("Twisted bow","Scythe of Vitur","Tumeken's shadow","Obligator")))

def label(key):
    return key.replace("_"," ").title()

def render(policy,*,preview=False):
    """Exact published requirements; no unverified automatic CP promises."""
    drop,trial,community,pb=policy["drop"],policy["trial_membership"],policy["community"],policy["pb"]
    intro=(f"**Clan Points (CP)** reward verified achievements and contributions. Use **/rank** to see your current rank, tenure, CP and next requirements.\n\n"
        "Sync RuneProfile for automatic achievement detection, or submit proof privately through **/rank → Submit Achievement**. Only the verified primary account qualifies. Unverified achievements earn no credit until verified.\n\n"
        f"**Trials:** Complete your assigned pathway, earn {trial['trial_points_required']:,} eligible CP during the current trial, and obtain staff approval. Cosmetics and retroactive achievements do not count toward the trial requirement. Approved CP and tenure carry forward; graduation does not spend CP.\n\n"
        "**Tenure:** A confirmed departure resets tenure. Rejoining within 48 hours restores the previous eligible tenure, excluding time outside Novus. After 48 hours, tenure starts from the latest rejoin. Confirmed name changes are not departures.\n\n"
        "Rank placement requires both verified tenure and CP. Staff and separately earned skill ranks are independent of membership progression.")
    if preview:intro=PREVIEW_BANNER+intro.replace("Use **/rank** to see your current rank, tenure, CP and next requirements.","From launch, use **/rank** to see your current rank, tenure, CP and next requirements.").replace("or submit proof privately","or from launch submit proof privately")
    ranks=[]
    raid_labels={"cox_cm":"CoX CM","tob_hm":"ToB HM","toa_expert":"ToA Expert","tfa":"TFA"}
    for row in policy["rank_gates"]:
        line=f"**{rank_label(row['rank'])}** · {row['months']} mo · {row['points']:,} CP"
        if row.get("minimum_ca_tier"):
            line+="\n"+label(row["minimum_ca_tier"])+" CA · "+", ".join(f"{raid_labels[k]} {v}" for k,v in row["minimum_raid_kc"].items())+" · Staff approval"
        ranks.append(line)
    ranks.append("\n**Separate achievement ranks**")
    for row in policy["skill_gates"]:
        ranks.append(f"{rank_label(row['rank'])} · {row['months']} mo · {row['points']:,} CP · "+label(row["achievement"]))
    ranks.append("Raid Elder is a separate staff-approved mentor role.")
    fixed=[]
    retro=set(policy["transition"]["retroactive_achievement_keys"])
    for key,points in policy["fixed_points"].items():
        fixed.append(f"{with_achievement_icon(key,label(key))} · **{points:,} CP**"+(" · Retroactive" if key in retro else ""))
    fixed.append("\nRetroactive credit is limited to the marked verified one-time achievements. Master and Grandmaster CA rewards stack. Kits earn credit once; eligible new pet drops may repeat. Historical pets and drops do not earn launch credit.")
    comm=[f"Boss/Raid of the Week participation · **{community['botw_participation']} / {community['rotw_participation']} CP**",
          f"Boss/Raid of the Week winner · **{community['botw_winner']} / {community['rotw_winner']} CP**",
          f"Minimum participation: {community['competition_minimum_kc']['standard_boss']} boss KC or {community['competition_minimum_kc']['raid']} raid KC; winner credit does not stack with participation.",
          f"Group/standard event attendance · **{community['standard_event_attendance']} CP**",
          f"Event host · **{community['event_host']} CP**","Learner raid teacher · **"+str(community["learner_raid_teacher"])+" CP**",
          f"Successful recruitment · **{community['successful_recruitment']} CP**",
          f"Server boost · **{community['server_boost']} CP** (monthly cap {community['server_boost_cap_per_member_month']})",
          f"Member of the Month · **{community['member_of_month']} CP**",
          "Council may approve variable special-event rewards based on documented contributions. Event rewards require verified participation and applicable approval. No CP for ordinary boss or raid KC.",
          "\n**Personal best improvements**",
          " · ".join(f"#{n}: {v} CP" for n,v in pb["placement_points"].items()),"Eligible personal improvements only; placement is measured at approval and earned CP is retained if overtaken."]
    # Do not promise retired event formats; their configured awards apply only
    # if an authorized competition is actually held.
    b=community["bingo"];t=community["special_events"]
    comm.extend(["\n**Special events (when held)**",f"Bingo participation {b['participation']} CP · third {b['third']} · second {b['second']} · first {b['first']} · MVP bonus {b['mvp_bonus']}. Placement rewards do not stack.",
        f"Tournament participation {t['tournament_participation']} CP · winner {t['tournament_winner']} CP; no stacking. Other special events require Council approval."])
    valuation=(f"**{drop['gp_per_point']:,} GP = 1 CP** · minimum {drop['minimum_points']} CP after individual split · maximum {drop['maximum_points_per_person_per_drop']} CP per eligible person per drop.\n\n"
        "Use the verified effective GP value (the greater of the current Wiki quote and the listed floor), split by actual party size, then round each eligible share half up. Both players must be clan members in a duo; parties of three or more require at least two clan members. The drop must be received by an eligible clan member; only eligible clan members receive CP. FFA is ineligible. Missing encounter, party or price evidence is held for review, not guessed. Dink is preferred; manual proof is available when needed.\n\n"
        "Floors below are minimum **GP values in millions**, not guaranteed individual CP. Megarares use verified market valuation. DT2 vestiges use ring value less 5M; Soulreaper components use one quarter of the axe value; Mokhaiotl cloth uses derived value from the completed gear. All retain their listed floor.\n\n**Worked examples**\n• 180M drop, 3 eligible clan members: 60 CP each.\n• 200M drop, 3 clan members + 2 guests: 40 CP per eligible clan member.\n• 400M solo drop: 250 CP (capped).")

    def floors(src):
        lines=[f"{label(item)} · **{v}M GP**" for item,v in policy["minimum_gp_millions"][src].items()]
        if src in MEGAS and MEGAS[src].lower() in policy["megarares"]:
            lines.append(f"{MEGAS[src]} · Market value")
        return "\n".join(lines)
    sections=(intro,"\n".join(ranks),"\n".join(fixed),"\n".join(comm),valuation)+tuple(floors(k) for k in SOURCES)
    result=[(PREFIX+t,body) for t,body in zip(TITLES,sections)]
    if any(len(body)>4096 for _,body in result):raise ValueError("Ranking guide section exceeds Discord limits")
    return result

def configured_policy(env):
    if env.get("CP_RANK_GUIDE_ENABLED")!="true":return None
    from contributions_migration_executor import digest
    from contributions_final_placement import validate_policy
    policy=json.loads(env["CP_MIGRATION_APPROVED_POLICY_JSON"])
    if digest(policy)!=env["CP_MIGRATION_APPROVED_POLICY_DIGEST"]:
        raise ValueError("Exact approved ranking policy required")
    validate_policy(policy)
    if policy["transition"].get("unverified_achievement_credit")!="verified_only":
        raise ValueError("Verified-only launch policy required")
    return policy

def publication_policy(env):
    approved=configured_policy(env)
    if approved is not None:
        start=datetime.fromisoformat(env["CP_LAUNCH_AT"])
        if start.tzinfo is None or datetime.now(timezone.utc)<start or start<datetime(2027,1,1,tzinfo=ZoneInfo("America/Detroit")):
            raise ValueError("CP activation not yet available")
        return approved,False
    policy=json.loads((Path(__file__).parent/"contributions_member_guide_preview.json").read_text())
    if policy.get("approved") is not False or any(policy.get("activation",{}).values()):
        raise ValueError("Read-only preview policy required")
    return policy,True

async def publish(bot,env):
    """Create only the dedicated guide channel, then update its exact owned messages.
    Reconnect/redeploy does not duplicate posts. Unknown content fails closed.
    """
    import discord
    from novus_brand_palette import CHAMPAGNE
    policy,preview=publication_policy(env)
    guild=bot.get_guild(GUILD_ID)
    if guild is None or guild.me is None:raise ValueError("Pinned Novus guild unavailable")
    category=await guild.fetch_channel(CATEGORY_ID)
    if not isinstance(category,discord.CategoryChannel):raise ValueError("Guide category unavailable")
    # Use existing authentic sprite IDs; never create or replace artwork here.
    refresh_prestige_rank_icons(guild.emojis)
    try:
        bind_application_sprites(await bot.fetch_application_emojis())
    except Exception:
        logging.warning("Ranking guide application sprites unavailable; using text labels")
    desired=[discord.Embed(title=t,description=b,color=CHAMPAGNE) for t,b in render(policy,preview=preview)]
    # Reuse the existing authentic guild boss/raid icons as card thumbnails.
    for src,embed in zip(SOURCES,desired[5:]):
        if src in EMOJI_DATA:
            embed.set_thumbnail(url=f"https://cdn.discordapp.com/emojis/{EMOJI_DATA[src][1]}.png")
    channels=[c for c in await guild.fetch_channels() if c.name==CHANNEL_NAME]
    if len(channels)>1:raise ValueError("Ambiguous ranking guide channel")
    if channels:
        channel=channels[0]
        if not isinstance(channel,discord.TextChannel) or channel.category_id!=CATEGORY_ID or channel.topic!=TOPIC:
            raise ValueError("Existing channel is not the dedicated guide")
    else:
        reader=discord.PermissionOverwrite(view_channel=True,read_message_history=True,send_messages=False,
            create_public_threads=False,create_private_threads=False,send_messages_in_threads=False)
        denied=discord.PermissionOverwrite(view_channel=False,send_messages=False)
        writer=discord.PermissionOverwrite(view_channel=True,read_message_history=True,send_messages=True,embed_links=True)
        roles=[guild.get_role(i) for i in (MEMBER_ROLE_ID,TRIAL_MEMBER_ROLE_ID,*sorted(STAFF_IDS))]
        if any(r is None for r in roles):raise ValueError("Guide reader role missing")
        sync=await guild.fetch_member(SYNC_BOT_ID)
        if not sync.bot:raise ValueError("Sync identity unavailable")
        overwrites={guild.default_role:denied,guild.me:writer,sync:reader,**{r:reader for r in roles}}
        channel=await guild.create_text_channel(CHANNEL_NAME,category=category,topic=TOPIC,
                    overwrites=overwrites,reason="Publish the informational Novus ranking guide")
    def signature(e):
        return e.title,e.description,e.colour,str(e.thumbnail.url or "")
    found={}
    titles={e.title for e in desired}
    async for message in channel.history(limit=50,oldest_first=True):
        if (message.author.id!=bot.user.id or message.webhook_id or message.content or message.components
            or message.attachments or len(message.embeds)!=1 or message.embeds[0].title not in titles
            or message.embeds[0].title in found):
            raise ValueError("Unexpected guide history; no edits made")
        found[message.embeds[0].title]=message
    if list(found)!=[e.title for e in desired][:len(found)]:
        raise ValueError("Guide panel order differs")
    if preview and found and not found[desired[0].title].embeds[0].description.startswith(PREVIEW_BANNER):
        raise ValueError("Never replace active guide with a preview")
    for embed in desired:
        message=found.get(embed.title)
        if message is None:
            message=await channel.send(embed=embed,allowed_mentions=discord.AllowedMentions.none(),silent=True)
        elif signature(message.embeds[0])!=signature(embed):
            await message.edit(embed=embed,allowed_mentions=discord.AllowedMentions.none())
        fresh=await channel.fetch_message(message.id)
        if fresh.author.id!=bot.user.id or len(fresh.embeds)!=1 or signature(fresh.embeds[0])!=signature(embed):
            raise ValueError("Guide readback mismatch")
    logging.info("Novus ranking guide verified channel=%s sections=%s preview=%s",channel.id,len(desired),preview)
