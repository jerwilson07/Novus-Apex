"""Shared Dink pilot vetting. Trusted registry snapshots are supplied out of band.

Never enroll identities based on inbound webhook claims. A matching registry and
account fingerprint establishes consistency, not proof that a drop happened.
"""
from dataclasses import dataclass
from pathlib import Path
import json
import re
import time
from contributions_policy import normalize_rsn, positive_int

@dataclass(frozen=True)
class RegistryAccount:
    rsn: str
    wom_id: int
    discord_id: int
    active: bool
    fingerprint: str | None

class RegistrySnapshot:
    def __init__(self, document, now=None, max_age=900):
        now=int(time.time()) if now is None else now
        stamp=document["generated_at"]
        if type(stamp) is not int or not 0<=now-stamp<=max_age:
            raise ValueError("Registry snapshot stale or future")
        if document.get("complete") is not True:
            raise ValueError("Incomplete registry")
        self.accounts={}
        self.by_wom_id={}
        wom_ids=set()
        fingerprints=set()
        for row in document["accounts"]:
            display=row["rsn"]
            name=normalize_rsn(row.get("wom_username",display))
            if normalize_rsn(display)!=name:
                raise ValueError("Display spelling does not match WOM username")
            wom,discord=row["wom_id"],row["discord_id"]
            fp=row.get("fingerprint")
            if not positive_int(wom) or not positive_int(discord) or type(row["active"]) is not bool:
                raise ValueError("Invalid registry identity")
            if fp is not None and (not isinstance(fp,str) or not re.fullmatch("[0-9a-f]{64}",fp)):
                raise ValueError("Invalid fingerprint")
            if name in self.accounts or wom in wom_ids or (fp is not None and fp in fingerprints):
                raise ValueError("Ambiguous registry identity")
            account=RegistryAccount(display,wom,discord,row["active"],fp)
            self.accounts[name]=account
            self.by_wom_id[wom]=account
            wom_ids.add(wom)
            if fp is not None:
                fingerprints.add(fp)

    @classmethod
    def read(cls,path):
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def vet(self,event):
        recipient=self.accounts.get(event["rsn"])
        if recipient is None or not recipient.active:
            return {"status":"ignored_nonmember","reasons":[]}
        reasons=["client_report_not_independent_proof"]
        if recipient.fingerprint is None:
            reasons.append("unverified_account_fingerprint")
        elif recipient.fingerprint!=event["account_fingerprint"]:
            reasons.append("account_fingerprint_mismatch")
        if event["kill_count"] is None:
            reasons.append("missing_kill_count")
        if event.get("party_status")=="conflicting":
            reasons.append("conflicting_reported_team_size")
        roster=event["party"]
        members=[]
        unresolved=[]
        if roster is None:
            reasons.append("missing_party_not_solo")
        else:
            for name in roster:
                account=self.accounts.get(name)
                if account and account.active:
                    members.append({"rsn":account.rsn,"discord_id":account.discord_id,"wom_id":account.wom_id})
                else:
                    # An absent registry entry is not conclusive proof of guest
                    # status (e.g. pending rename), so hold for independent review.
                    unresolved.append(name)
            if unresolved:
                reasons.append("unresolved_party_members")
            if len({m["discord_id"] for m in members})!=len(members):
                reasons.append("multiple_accounts_same_member")
        return {"status":"observation_needs_review","reasons":reasons,
                "recipient_rsn":recipient.rsn,"recipient_wom_id":recipient.wom_id,"recipient_discord_id":recipient.discord_id,
                "reported_team_size":len(roster) if roster else None,
                "registered_party_members":members,"unresolved_party_members":unresolved}

def safe_dynamic_config(settings):
    """Only harmless pilot fields; no webhook tokens or URL overrides served.

    Dink SettingsManager imports known supplied keys only; ordinary values
    replace existing values and webhook lists merge unless overwrite is selected.
    An override still replaces the effective primary route. Never serve webhook
    settings from this pilot.
    Existing Discord destinations must remain untouched.
    """
    allowed={"lootEnabled":bool,"lootSendImage":bool,"minLootValue":int,
             "lootImageMinValue":int,"lootNotifMessage":str}
    if not isinstance(settings,dict) or not settings:
        raise ValueError("Empty or invalid pilot config")
    for key,value in settings.items():
        if key not in allowed or type(value) is not allowed[key]:
            raise ValueError("Unexpected pilot setting")
        if type(value) is int and not 0<=value<=2**31-1:
            raise ValueError("Invalid threshold")
        if type(value) is str and (len(value)>500 or "http" in value.lower()):
            raise ValueError("Invalid message")
    return dict(settings)


def fetch_private_document(url,token,*,endpoint):
    """Fetch only a known private Sync endpoint; refuse redirects and proxies."""
    if endpoint not in ("/ranking/registry","/contributions/membership","/contributions/competitions"):
        raise ValueError("Unknown registry endpoint")
    from urllib.parse import urlsplit
    from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
    parts=urlsplit(url)
    if (parts.scheme!="http" or not parts.hostname or not parts.hostname.endswith(".railway.internal")
            or parts.username or parts.password or parts.port!=8091
            or parts.path!=endpoint or parts.query or parts.fragment):
        raise ValueError("Expected private Sync registry URL")
    if not isinstance(token,str) or len(token)<43 or not token.isascii():
        raise ValueError("Registry bearer token required")
    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs):
            return None
    opener=build_opener(ProxyHandler({}),NoRedirect())
    request=Request(url,headers={"Authorization":"Bearer "+token,"Accept":"application/json"})
    with opener.open(request,timeout=35) as response:
        if response.status!=200 or response.headers.get_content_type()!="application/json":
            raise ValueError("Unexpected registry response")
        raw=response.read(1024*1024+1)
    if len(raw)>1024*1024:
        raise ValueError("Registry response too large")
    from contributions_dink_receiver import unique_object, invalid_constant
    return json.loads(raw,object_pairs_hook=unique_object,parse_constant=invalid_constant)


def fetch_registry(url,token):
    return RegistrySnapshot(fetch_private_document(url,token,endpoint="/ranking/registry"))


class Schema2PilotRegistry:
    """Observation-only adapter for the verified full-member and trial roster."""
    def __init__(self, snapshot):
        from contributions_membership import MembershipSnapshot
        if not isinstance(snapshot,MembershipSnapshot):
            raise TypeError("Verified schema-2 membership required")
        self.snapshot=snapshot
        self.by_name={name:wid for wid,name in snapshot.account_names.items()}
        self.registry=RegistrySnapshot({
            "generated_at":snapshot.generated_at,"complete":True,
            "accounts":[{"rsn":snapshot.account_names[wid],"wom_id":wid,
                         "discord_id":identity.discord_id,"active":True,"fingerprint":None}
                        for wid,identity in snapshot.identities.items()]
        },now=snapshot.generated_at)

    def vet(self,event,*,now=None):
        now=int(time.time()) if now is None else now
        from contributions_membership import MAX_AGE_SECONDS
        if type(now) is not int or not 0<=now-self.snapshot.generated_at<=MAX_AGE_SECONDS:
            raise ValueError("Membership snapshot expired")
        wid=self.by_name.get(event["rsn"])
        if wid is None or wid in self.snapshot.ineligible:
            return {"status":"ignored_nonmember","reasons":[]}
        identity=self.snapshot.identity(wid,now=now)
        if identity is None:
            return {"status":"observation_needs_review",
                    "reasons":["client_report_not_independent_proof","unresolved_roster_identity"],
                    "recipient_wom_id":wid,"recipient_rsn":event["rsn"]}
        result=self.registry.vet(event)
        result["recipient_membership"]="trial" if identity.active_trial else "member"
        return result
