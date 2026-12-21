"""Read-only live Discord role readiness check. No role mutations."""
import asyncio
from contributions_policy import GUILD_ID
from novus_roles import CP_TENURE_ROLE_IDS

ORDER=("squire","duellist","inquisitor","expert","knight","paladin","templar","sovereign","ascendant")
PRIVILEGED=("administrator","manage_roles","manage_guild","manage_channels","ban_members",
            "kick_members","moderate_members","manage_webhooks")

async def verify_catalogue(guild,bot_id):
    if getattr(guild,"id",None)!=GUILD_ID:
        raise ValueError("Wrong guild")
    roles=await asyncio.wait_for(guild.fetch_roles(),timeout=8)
    by_id={role.id:role for role in roles}
    if len(by_id)!=len(roles):
        raise ValueError("Duplicate role ID")
    me=await asyncio.wait_for(guild.fetch_member(bot_id),timeout=8)
    if (me.id!=bot_id or not me.bot or getattr(me.guild,"id",None)!=GUILD_ID
            or not me.guild_permissions.manage_roles):
        raise PermissionError("Apex cannot manage roles")
    top=max((by_id[r.id] for r in me.roles if r.id in by_id),default=None)
    if top is None:
        raise ValueError("Bot hierarchy unavailable")
    selected={}
    for name in ORDER:
        rid=CP_TENURE_ROLE_IDS[name];r=by_id.get(rid)
        if (r is None or r.name.strip().casefold()!=name or r.managed or r.is_default()
                or not r<top or any(getattr(r.permissions,p,False) for p in PRIVILEGED)):
            raise PermissionError("Rank catalogue unavailable or unsafe")
        selected[rid]=r
    if len(selected)!=9 or any(not a<b for a,b in zip(selected.values(),list(selected.values())[1:])):
        raise ValueError("Rank hierarchy is not ascending")
    return selected

async def live_role_preflight(bot):
    guild=bot.get_guild(GUILD_ID)
    if guild is None or bot.user is None:
        raise ValueError("Novus guild unavailable")
    result=await verify_catalogue(guild,bot.user.id)
    return {"roles_verified":len(result),"bot_manage_roles":True,"hierarchy_verified":True,
            "privileged_rank_roles":0,"role_writes":0,"cp_writes":0}
