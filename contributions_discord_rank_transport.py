"""Narrow Discord role transport for the migration journal; not registered.
The six existing IDs are from Novus-Sync/novus_roles.py. The three launch
roles must be explicitly created and pinned; never guess IDs by display name.
"""
import asyncio
from contributions_policy import GUILD_ID,positive_int
from contributions_membership import MembershipSnapshot
from contributions_rank_migration import RANKS,PROTECTED

EXISTING={"squire":1532834507705684170,"duellist":1533599400427913236,
          "inquisitor":1533600455861469205,"expert":1533600535309975675,
          "knight":1533600636313145505,"paladin":1533600723273781438}
UPPER={"templar","sovereign","ascendant"}
# Additional canonical skill, status and event roles from Sync.
NON_TENURE=PROTECTED|{1537939642366828574,1537939595977695315,1558352664167972864,
    1555579727031435436,1572838827796463707,1541481222113329192}

def launch_catalogue(upper_ids):
    if (not isinstance(upper_ids,dict) or set(upper_ids)!=UPPER
            or any(not positive_int(i) or i in NON_TENURE for i in upper_ids.values())
            or len(set(upper_ids.values())|set(EXISTING.values()))!=len(RANKS)):
        raise ValueError("All three launch role IDs must be explicitly pinned")
    return {**EXISTING,**upper_ids}

class DiscordRankTransport:
    def __init__(self,guild,bot_id,role_ids,load_membership,confirm_authority):
        if getattr(guild,"id",None)!=GUILD_ID or not positive_int(bot_id):
            raise ValueError("Novus guild and bot identity required")
        if role_ids!=launch_catalogue({r:role_ids.get(r) for r in UPPER}):
            raise ValueError("Untrusted rank role catalogue")
        if not callable(load_membership) or not callable(confirm_authority):
            raise ValueError("Authenticated Sync sources required")
        self.guild,self.bot_id,self.role_ids=guild,bot_id,dict(role_ids)
        self.load_membership,self.confirm_authority=load_membership,confirm_authority
        self.by_id={i:r for r,i in role_ids.items()}

    async def _member(self,did):
        m=await asyncio.wait_for(self.guild.fetch_member(did),timeout=8)
        if getattr(m,"id",None)!=did or getattr(getattr(m,"guild",None),"id",None)!=GUILD_ID:
            raise ValueError("Unexpected Discord member")
        return m

    async def _catalogue(self):
        roles=await asyncio.wait_for(self.guild.fetch_roles(),timeout=8)
        by_id={role.id:role for role in roles}
        me=await self._member(self.bot_id)
        if not getattr(me,"bot",False) or not me.guild_permissions.manage_roles:
            raise PermissionError("Bot lacks role-management capability")
        top=max((by_id[r.id] for r in me.roles if r.id in by_id),default=None)
        selected={}
        for rid,name in self.by_id.items():
            role=by_id.get(rid)
            if (role is None or role.name.strip().casefold()!=name or role.managed or role.is_default()
                    or top is None or not role<top):
                raise PermissionError("Missing, renamed, managed or unassignable tenure role")
            # Tenure roles must not grant server moderation/management privileges.
            perms=role.permissions
            if any(getattr(perms,p,False) for p in ("administrator","manage_roles","manage_guild",
                    "manage_channels","ban_members","kick_members","moderate_members","manage_webhooks")):
                raise PermissionError("Privileged role cannot be treated as a tenure rank")
            selected[rid]=role
        return selected

    async def preflight(self):
        """Read-only Discord hierarchy check, safe before authority handoff."""
        roles=await self._catalogue()
        return {"verified":len(roles),"mutations":0}

    async def observe(self,did):
        snapshot=await asyncio.wait_for(self.load_membership(),timeout=15)
        if not isinstance(snapshot,MembershipSnapshot):
            raise ValueError("Verified current membership snapshot required")
        wid=snapshot.primary_wom_ids.get(did)
        if not positive_int(wid) or did not in snapshot.active_members or snapshot.identity(wid) is None:
            raise ValueError("Verified active primary account required")
        m=await self._member(did)
        return {"guild_id":GUILD_ID,"discord_id":did,"primary_wom_id":wid,
                "bot":m.bot,"role_ids":{r.id for r in m.roles}}

    async def _write(self,did,rid,reason,add):
        if rid not in self.by_id:
            raise PermissionError("Only pinned tenure roles may be modified")
        # The future authenticated handoff source must establish that Sync is no
        # longer writing rank roles. A local setting or absent source is not proof.
        if await asyncio.wait_for(self.confirm_authority(),timeout=10) is not True:
            raise PermissionError("Exclusive Apex rank ownership not verified")
        roles=await self._catalogue()
        obs=await self.observe(did)
        from novus_roles import MEMBER_ROLE_ID,VERIFIED_ROLE_ID,TRIAL_MEMBER_ROLE_ID,CLAN_FRIEND_ROLE_ID
        if (obs["bot"] or not {MEMBER_ROLE_ID,VERIFIED_ROLE_ID}<=obs["role_ids"]
                or obs["role_ids"]&{TRIAL_MEMBER_ROLE_ID,CLAN_FRIEND_ROLE_ID}):
            raise PermissionError("Verified full member required")
        member=await self._member(did)
        # Narrow single-role REST operations; never replace the whole role list.
        fn=member.add_roles if add else member.remove_roles
        await asyncio.wait_for(fn(roles[rid],reason=reason,atomic=True),timeout=12)

    async def add(self,did,rid,reason):
        await self._write(did,rid,reason,True)

    async def remove(self,did,rid,reason):
        await self._write(did,rid,reason,False)

def verify_authority_receipt(doc,nonce,now):
    if (not isinstance(doc,dict) or set(doc)!={"schema_version","guild_id","nonce","generated_at","owner","legacy_tenure_writes"}
            or type(doc["schema_version"]) is not int or doc["schema_version"]!=1
            or doc["guild_id"]!=GUILD_ID or doc["nonce"]!=nonce
            or type(doc["generated_at"]) is not int or not 0<=now-doc["generated_at"]<=15):
        raise ValueError("Invalid or stale Sync ownership receipt")
    return doc["owner"]=="apex" and doc["legacy_tenure_writes"] is False

def fetch_authority(token):
    """Fresh nonce-bound authenticated TLS readback from the actual Sync service."""
    import json,re,secrets,time
    from urllib.request import Request,build_opener,ProxyHandler,HTTPRedirectHandler
    if not isinstance(token,str) or not re.fullmatch(r"[0-9a-f]{64}",token):
        raise ValueError("Dedicated membership read credential required")
    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs):
            return None
    nonce=secrets.token_hex(16)
    url="https://novus-sync-production.up.railway.app/contributions/rank-authority"
    req=Request(url,headers={"Authorization":"Bearer "+token,"Accept":"application/json",
                             "X-Novus-Probe-Nonce":nonce,"Cache-Control":"no-store"})
    with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=8) as response:
        if response.status!=200 or response.headers.get_content_type()!="application/json":
            raise ValueError("Sync authority receipt unavailable")
        raw=response.read(4097)
    if len(raw)>4096:
        raise ValueError("Oversized Sync ownership receipt")
    def unique(pairs):
        result={}
        for k,v in pairs:
            if k in result: raise ValueError("Duplicate ownership field")
            result[k]=v
        return result
    return verify_authority_receipt(json.loads(raw,object_pairs_hook=unique),nonce,int(time.time()))

def authority_loader(token):
    async def confirm():
        return await asyncio.to_thread(fetch_authority,token)
    return confirm
