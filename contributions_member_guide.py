"""Render and maintain a single policy-backed member ranking guide.
No NP, roles, membership, or other channel messages are modified.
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

class GuidePublicationError(ValueError):
    """Safe, fixed publication failure reason; never includes remote data."""

DROP_CHANNEL_ID=1532827868155871342
PIN_TITLE="Novus Points"
LEGACY_PIN_TITLE="NOVUS | Drop Points"
PREVIOUS_PIN_TITLE="NOVUS | Clan Points"
THREAD_NAME="Novus Ranking System"
PREFIX="NOVUS | "
PREVIEW_BANNER="**Effective January 1, 2027**\n\n"
SOURCE_LABELS={"cox":"Chambers of Xeric","tob":"Theatre of Blood","toa":"Tombs of Amascut","tfa":"The Fractured Archive",
    "nightmare":"Nightmare / Phosani","yama":"Yama","dt2":"Desert Treasure II","colosseum":"Fortis Colosseum","nex":"Nex","doom":"Doom of Mokhaiotl"}
RAIDS=("cox","tob","toa","tfa")
SOURCES=RAIDS+("nightmare","yama","dt2","colosseum","nex","doom")
TITLES=("Ranking System","Rank Progression","Achievements & Cosmetics","Community & Personal Bests","Drop Valuation")+tuple(SOURCE_LABELS[k] for k in SOURCES)
MEGAS=dict(zip(RAIDS,("Twisted bow","Scythe of Vitur","Tumeken's shadow","Obligator")))

def label(key):
    return key.replace("_"," ").title()

def render(policy,*,preview=False):
    """Exact published requirements; no unverified automatic NP promises."""
    drop,trial,community,pb=policy["drop"],policy["trial_membership"],policy["community"],policy["pb"]
    intro=(f"**Novus Points (NP)** reward verified achievements and contributions. Use **/rank** to see your current rank, tenure, NP and next requirements.\n\n"
        "Sync RuneProfile for automatic achievement detection, or submit proof privately through **/rank → Submit Achievement**. Only the verified primary account qualifies. Unverified achievements earn no credit until verified.\n\n"
        f"**Trials:** Complete your assigned pathway, earn {trial['trial_points_required']:,} eligible NP during the current trial, and obtain staff approval. Cosmetics and retroactive achievements do not count toward the trial requirement. Approved NP and tenure carry forward; graduation does not spend NP.\n\n"
        "**Tenure:** A confirmed departure resets tenure. Rejoining within 48 hours restores the previous eligible tenure, excluding time outside Novus. After 48 hours, tenure starts from the latest rejoin. Confirmed name changes are not departures.\n\n"
        "Rank placement requires both verified tenure and NP. Staff and separately earned skill ranks are independent of membership progression.")
    if preview:intro=PREVIEW_BANNER+intro
    ranks=[]
    raid_labels={"cox_cm":"CoX CM","tob_hm":"ToB HM","toa_expert":"ToA Expert","tfa":"TFA"}
    for row in policy["rank_gates"]:
        line=f"**{rank_label(row['rank'])}** · {row['months']} mo · {row['points']:,} NP"
        if row.get("minimum_ca_tier"):
            line+="\n"+label(row["minimum_ca_tier"])+" CA · "+", ".join(f"{raid_labels[k]} {v}" for k,v in row["minimum_raid_kc"].items())+" · Staff approval"
        ranks.append(line)
    ranks.append("\n**Separate achievement ranks**")
    for row in policy["skill_gates"]:
        ranks.append(f"{rank_label(row['rank'])} · {row['months']} mo · {row['points']:,} NP · "+label(row["achievement"]))
    ranks.append("Raid Elder is a separate staff-approved mentor role.")
    fixed=[]
    retro=set(policy["transition"]["retroactive_achievement_keys"])
    for key,points in policy["fixed_points"].items():
        fixed.append(f"{with_achievement_icon(key,label(key))} · **{points:,} NP**"+(" · Retroactive" if key in retro else ""))
    fixed.append("\nRetroactive credit is limited to the marked verified one-time achievements. Master and Grandmaster CA rewards stack. Kits earn credit once; eligible new pet drops may repeat. Historical pets and drops do not earn launch credit.")
    comm=[f"Boss/Raid of the Week participation · **{community['botw_participation']} / {community['rotw_participation']} NP**",
          f"Boss/Raid of the Week winner · **{community['botw_winner']} / {community['rotw_winner']} NP**",
          f"Minimum participation: {community['competition_minimum_kc']['standard_boss']} boss KC or {community['competition_minimum_kc']['raid']} raid KC; winner credit does not stack with participation.",
          f"Group/standard event attendance · **{community['standard_event_attendance']} NP**",
          f"Event host · **{community['event_host']} NP**","Learner raid teacher · **"+str(community["learner_raid_teacher"])+" NP**",
          f"Successful recruitment · **{community['successful_recruitment']} NP**",
          f"Server boost · **{community['server_boost']} NP** (monthly cap {community['server_boost_cap_per_member_month']})",
          f"Member of the Month · **{community['member_of_month']} NP**",
          "Council may approve variable special-event rewards based on documented contributions. Event rewards require verified participation and applicable approval. No NP for ordinary boss or raid KC.",
          "\n**Personal best improvements**",
          " · ".join(f"#{n}: {v} NP" for n,v in pb["placement_points"].items()),"Eligible personal improvements only; placement is measured at approval and earned NP is retained if overtaken."]
    # Do not promise retired event formats; their configured awards apply only
    # if an authorized competition is actually held.
    b=community["bingo"];t=community["special_events"]
    comm.extend(["\n**Special events (when held)**",f"Bingo participation {b['participation']} NP · third {b['third']} · second {b['second']} · first {b['first']} · MVP bonus {b['mvp_bonus']}. Placement rewards do not stack.",
        f"Tournament participation {t['tournament_participation']} NP · winner {t['tournament_winner']} NP; no stacking. Other special events require Council approval."])
    valuation=(f"**{drop['gp_per_point']:,} GP = 1 NP** · minimum {drop['minimum_points']} NP after individual split · maximum {drop['maximum_points_per_person_per_drop']} NP per eligible person per drop.\n\n"
        "Use the verified effective GP value (the greater of the current Wiki quote and the listed floor), split by actual party size, then round each eligible share half up. Both players must be clan members in a duo; parties of three or more require at least two clan members. The drop must be received by an eligible clan member; only eligible clan members receive NP. FFA is ineligible. Missing encounter, party or price evidence is held for review, not guessed. Dink is preferred; manual proof is available when needed.\n\n"
        "Floors below are minimum **GP values in millions**, not guaranteed individual NP. Megarares use verified market valuation. DT2 vestiges use ring value less 5M; Soulreaper components use one quarter of the axe value; Mokhaiotl cloth uses derived value from the completed gear. All retain their listed floor.\n\n**Worked examples**\n• 180M drop, 3 eligible clan members: 60 NP each.\n• 200M drop, 3 clan members + 2 guests: 40 NP per eligible clan member.\n• 400M solo drop: 250 NP (capped).")

    def floors(src):
        lines=[f"{label(item)} · **{v}M GP**" for item,v in policy["minimum_gp_millions"][src].items()]
        if src in MEGAS and MEGAS[src].lower() in policy["megarares"]:
            lines.append(f"{MEGAS[src]} · Market value")
        return "\n".join(lines)
    sections=(intro,"\n".join(ranks),"\n".join(fixed),"\n".join(comm),valuation)+tuple(floors(k) for k in SOURCES)
    result=[(PREFIX+t,body) for t,body in zip(TITLES,sections)]
    if any(len(body)>4096 for _,body in result):raise GuidePublicationError("Ranking guide section exceeds Discord limits")
    return result

def configured_policy(env):
    if env.get("CP_RANK_GUIDE_ENABLED")!="true":return None
    from contributions_migration_executor import digest
    from contributions_final_placement import validate_policy
    policy=json.loads(env["CP_MIGRATION_APPROVED_POLICY_JSON"])
    if digest(policy)!=env["CP_MIGRATION_APPROVED_POLICY_DIGEST"]:
        raise GuidePublicationError("Exact approved ranking policy required")
    validate_policy(policy)
    if policy["transition"].get("unverified_achievement_credit")!="verified_only":
        raise GuidePublicationError("Verified-only launch policy required")
    return policy

def publication_policy(env):
    approved=configured_policy(env)
    if approved is not None:
        start=datetime.fromisoformat(env["CP_LAUNCH_AT"])
        if start.tzinfo is None or datetime.now(timezone.utc)<start or start<datetime(2027,1,1,tzinfo=ZoneInfo("America/Detroit")):
            raise GuidePublicationError("NP activation not yet available")
        return approved,False
    policy=json.loads((Path(__file__).parent/"contributions_member_guide_preview.json").read_text())
    if policy.get("approved") is not False or any(policy.get("activation",{}).values()):
        raise GuidePublicationError("Read-only preview policy required")
    return policy,True

JOIN_CHANNEL_ID=1537889319220551753
GUIDE_CHANNEL_ID=1586419536272429127
LEGACY_GUIDE_TOPIC="Novus maintained clan points reference | ranking-guide-v1"
GUIDE_TOPIC="Novus Points reference | ranking-guide-v1"

def guide_channel_matches(channel):
    return (channel.id==GUIDE_CHANNEL_ID and channel.topic in (GUIDE_TOPIC,LEGACY_GUIDE_TOPIC)
            and channel.name.endswith(("novus-points-system","novus-points","clan-points")))

async def resolve_guide_target(guild):
    """Link only to the complete, Sync-authored dedicated guide; otherwise use its dropdown."""
    matches=[c for c in guild.text_channels if guide_channel_matches(c)]
    if len(matches)!=1:return JOIN_CHANNEL_ID
    try:
        messages=[m async for m in matches[0].history(limit=16,oldest_first=True)]
        titles=[PREFIX+TITLES[0],*TITLES[1:]]
        if len(messages)==len(titles) and all(m.author.id==SYNC_BOT_ID and not m.webhook_id and len(m.embeds)==1 and m.embeds[0].title==title for m,title in zip(messages,titles)):
            return matches[0].id
    except Exception:
        pass
    return JOIN_CHANNEL_ID

def pin_description(policy,preview,guide_id=JOIN_CHANNEL_ID):
    drop=policy["drop"]
    start="**Effective January 1, 2027**\n\n" if preview else ""
    destination=f"<#{guide_id}>" if guide_id!=JOIN_CHANNEL_ID else f"<#{JOIN_CHANNEL_ID}> → Explore Novus → Ranking System"
    return (start+f"**{drop['gp_per_point']//1000000}M GP = 1 NP** · {drop['minimum_points']} to {drop['maximum_points_per_person_per_drop']} NP per eligible player, per drop.\n\n"
            "• Split by total party size; clan members only earn NP.\n"
            "• Duos: both must be clan members. Teams of 3+: at least two.\n"
            "• Clan member must receive the drop. No FFA.\n"
            "• Dink preferred; manual proof accepted.\n\n"
            f"**Full rules, item floors and kits:** {destination}.")

async def publish(bot,env):
    """Maintain one concise reference pin; never create a guide thread."""
    import discord,inspect
    from novus_brand_palette import CHAMPAGNE
    policy,preview=publication_policy(env)
    guild=bot.get_guild(GUILD_ID)
    if guild is None or guild.me is None:raise GuidePublicationError("Pinned Novus guild unavailable")
    if int(policy["drop"]["review"]["channel_id"])!=DROP_CHANNEL_ID:raise GuidePublicationError("Unexpected drop channel policy")
    parent=await guild.fetch_channel(DROP_CHANNEL_ID)
    if not isinstance(parent,discord.TextChannel) or parent.guild.id!=GUILD_ID or "drop" not in parent.name.casefold():
        raise GuidePublicationError("Pinned drops channel unavailable")
    perms=parent.permissions_for(guild.me)
    if not (getattr(perms,"pin_messages",False) or perms.manage_messages):
        raise GuidePublicationError("Guide pin permission unavailable")
    guide_id=await resolve_guide_target(guild)
    desired=discord.Embed(title=PIN_TITLE,description=pin_description(policy,preview,guide_id),color=CHAMPAGNE)
    def owned(m):
        return m.author.id==bot.user.id and not m.webhook_id and len(m.embeds)==1 and m.embeds[0].title in (PIN_TITLE,LEGACY_PIN_TITLE,PREVIOUS_PIN_TITLE)
    pins=parent.pins()
    if inspect.isawaitable(pins):pins=await pins
    elif hasattr(pins,"__aiter__"):pins=[m async for m in pins]
    roots=[getattr(item,"message",item) for item in pins if owned(getattr(item,"message",item))]
    if not roots:
        roots=[m async for m in parent.history(limit=100) if owned(m)]
    if len(roots)>1:raise GuidePublicationError("Ambiguous ranking reference")
    root=roots[0] if roots else await parent.send(embed=desired,allowed_mentions=discord.AllowedMentions.none(),silent=True)
    if root.content or root.attachments or root.components:raise GuidePublicationError("Unexpected reference content")
    if preview and not root.embeds[0].description.startswith(("**Effective January 1, 2027**","**Starts January 1, 2027**","**Launch: January 1, 2027**")):
        raise GuidePublicationError("Never downgrade an active ranking reference")
    if root.embeds[0].to_dict()!=desired.to_dict():
        await root.edit(embed=desired,allowed_mentions=discord.AllowedMentions.none())
    if not root.pinned:await root.pin(reason="Requested clan points reference")
    fresh=await parent.fetch_message(root.id)
    if not fresh.pinned or len(fresh.embeds)!=1 or fresh.embeds[0].title!=PIN_TITLE or fresh.embeds[0].description!=desired.description:
        raise GuidePublicationError("Reference pin readback mismatch")
    # Remove only an obsolete guide attachment that contains no member discussion.
    try:
        thread=await guild.fetch_channel(root.id)
    except discord.NotFound:
        thread=None
    if thread is not None:
        if not isinstance(thread,discord.Thread) or thread.parent_id!=parent.id or thread.name!=THREAD_NAME:
            raise GuidePublicationError("Unexpected attached thread; preserved")
        known={PREFIX+t for t in TITLES}
        async for m in thread.history(limit=None):
            if m.id==root.id:continue
            if (m.author.id!=bot.user.id or m.webhook_id or m.content or m.components or m.attachments
                or len(m.embeds)!=1 or m.embeds[0].title not in known):
                raise GuidePublicationError("Attached guide contains other content; preserved")
        await thread.delete(reason="Requested removal of obsolete bot-only ranking guide thread")
    logging.info("Novus clan points reference pin verified message=%s preview=%s",root.id,preview)
    return guide_id
