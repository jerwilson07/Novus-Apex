"""Strict reader for Sync's staged CP membership snapshot; no live calls or writes."""
import time
from datetime import datetime, timezone
from contributions_policy import GUILD_ID, VerifiedIdentity, normalize_rsn, positive_int, utc

GROUP_ID = 25802
MAX_AGE_SECONDS = 120

class MembershipSnapshot:
    """Accept only authenticated-source documents supplied by a future trusted adapter.

    Separate trial eligibility from full membership. An unresolved roster account
    never becomes a confirmed guest. A snapshot is not proof of a drop or a promotion.
    """
    def __init__(self, document, *, now=None):
        now = int(time.time()) if now is None else now
        if (not isinstance(document, dict) or type(now) is not int
                or type(document.get("schema_version")) is not int
                or document["schema_version"] != 2 or document.get("guild_id") != GUILD_ID
                or document.get("group_id") != GROUP_ID or document.get("complete") is not True
                or type(document.get("generated_at")) is not int
                or not 0 <= now - document["generated_at"] <= MAX_AGE_SECONDS):
            raise ValueError("Invalid, stale or incomplete CP membership snapshot")

        def unique_ids(field):
            values = document.get(field)
            if (not isinstance(values, list) or any(not positive_int(v) for v in values)
                    or len(values) != len(set(values))):
                raise ValueError("Invalid or duplicate membership IDs")
            return set(values)

        self.active_members = frozenset(unique_ids("active_discord_ids"))
        self.active_trials = frozenset(unique_ids("trial_discord_ids"))
        self.ineligible = frozenset(unique_ids("ineligible_wom_ids"))
        eligible = self.active_members | self.active_trials
        if self.active_members & self.active_trials:
            raise ValueError("Conflicting full and trial membership")
        self.roster = {}
        names = set()
        roster = document.get("roster")
        if not isinstance(roster, list):
            raise ValueError("Missing roster")
        for row in roster:
            if not isinstance(row, dict) or set(row) != {"wom_id", "rsn"}:
                raise ValueError("Invalid roster row")
            wid, name = row["wom_id"], normalize_rsn(row["rsn"])
            if not positive_int(wid) or wid in self.roster or name in names:
                raise ValueError("Ambiguous roster")
            self.roster[wid] = name
            names.add(name)
        if not self.ineligible <= self.roster.keys():
            raise ValueError("Ineligible identity outside roster")

        self.external_trial_accounts = {}
        external = document.get("external_trial_accounts",[])
        if not isinstance(external,list):
            raise ValueError("Invalid external trial accounts")
        for row in external:
            if not isinstance(row,dict) or set(row)!={"wom_id","rsn"}:
                raise ValueError("Invalid external trial row")
            wid,name=row["wom_id"],normalize_rsn(row["rsn"])
            if not positive_int(wid) or wid in self.roster or wid in self.external_trial_accounts or name in names:
                raise ValueError("Ambiguous external trial identity")
            self.external_trial_accounts[wid]=name
            names.add(name)
        self.account_names={**self.roster,**self.external_trial_accounts}

        links = document.get("links")
        if not isinstance(links, list):
            raise ValueError("Missing links")
        self.identities = {}
        primary_owners = set()
        primary_ids = {}
        for row in links:
            if not isinstance(row, dict) or set(row) != {"wom_id", "discord_id", "primary"}:
                raise ValueError("Invalid link row")
            wid, did, primary = row["wom_id"], row["discord_id"], row["primary"]
            if (not positive_int(wid) or not positive_int(did) or type(primary) is not bool
                    or wid not in self.account_names or wid in self.ineligible
                    or (wid in self.external_trial_accounts and (did not in self.active_trials or not primary))
                    or wid in self.identities or did not in eligible):
                raise ValueError("Invalid or ambiguous linked identity")
            if primary:
                if did in primary_owners:
                    raise ValueError("Duplicate primary")
                primary_owners.add(did)
                primary_ids[did]=wid
            self.identities[wid] = VerifiedIdentity(
                did, wid, did in self.active_members, did in self.active_trials)
        if not self.external_trial_accounts.keys() <= self.identities.keys():
            raise ValueError("Unlinked external trial profile")
        if primary_owners != eligible:
            raise ValueError("Eligible identity requires exactly one current primary")
        self.primary_wom_ids = dict(primary_ids)
        self.rank_evidence = None
        if "rank_evidence" in document:
            ranks=("squire","duellist","inquisitor","expert","knight","paladin","templar","sovereign","ascendant")
            skills=("challenger","vanguard","paragon","master","grandmaster")
            rows=document["rank_evidence"]
            if not isinstance(rows,list):
                raise ValueError("Invalid rank evidence")
            parsed={}
            trial_episodes=set()
            window_fields={"trial_episode_id","trial_started_at","trial_deadline"}
            review_fields={"trial_review_episode_id","trial_review_started_at","trial_review_deadline"}
            for row in rows:
                required={"discord_id","current_rank","completed_months","held_skill_ranks"}
                optional={"trial_completed_months","trial_pathway","trial_pathway_completed","ca_tier","prestige_wom_id","raid_kc"} | window_fields | review_fields | {"effective_tenure_date"}
                if not isinstance(row,dict) or not required<=set(row) or not set(row)<=required|optional:
                    raise ValueError("Invalid rank evidence row")
                did,rank,months,held=(row[k] for k in ("discord_id","current_rank","completed_months","held_skill_ranks"))
                if (not positive_int(did) or did not in eligible or did in parsed
                        or (rank is not None and rank not in ranks)
                        or (months is not None and (type(months) is not int or months<0))
                        or not isinstance(held,list) or any(not isinstance(v,str) or v not in skills for v in held)
                        or len(held)!=len(set(held))):
                    raise ValueError("Ambiguous rank evidence")
                if did in self.active_trials and months is not None:
                    raise ValueError("Trial tenure requires separate authoritative evidence")
                effective_date=None
                if "effective_tenure_date" in row:
                    from datetime import date
                    from contributions_tenure_dates import calendar_months,local_date
                    raw=row["effective_tenure_date"]
                    if did not in self.active_members or months is None or not isinstance(raw,str):
                        raise ValueError("Effective tenure date requires verified full membership")
                    try:
                        effective_date=date.fromisoformat(raw)
                        today=local_date(datetime.fromtimestamp(document["generated_at"],timezone.utc))
                        if raw!=effective_date.isoformat() or calendar_months(effective_date,today)!=months:
                            raise ValueError("Inconsistent tenure")
                    except (TypeError,ValueError,OverflowError):
                        raise ValueError("Invalid effective tenure date") from None
                trial_months=row.get("trial_completed_months")
                pathway=row.get("trial_pathway")
                completed=row.get("trial_pathway_completed")
                has_window=bool(window_fields & row.keys())
                window={}
                if has_window:
                    if (not window_fields<=row.keys() or did not in self.active_trials
                            or pathway is None or not positive_int(row["trial_episode_id"])
                            or row["trial_episode_id"] in trial_episodes):
                        raise ValueError("Invalid or ambiguous current trial window")
                    try:
                        start=utc(datetime.fromisoformat(row["trial_started_at"]))
                        deadline=utc(datetime.fromisoformat(row["trial_deadline"]))
                        generated=datetime.fromtimestamp(document["generated_at"],timezone.utc)
                        if not start<=generated<deadline:
                            raise ValueError("Trial window not current at observation")
                    except (TypeError,ValueError,OverflowError,OSError):
                        raise ValueError("Invalid current trial timestamps") from None
                    trial_episodes.add(row["trial_episode_id"])
                    window={"trial_episode_id":row["trial_episode_id"],
                            "trial_started_at":start,"trial_deadline":deadline}
                if review_fields & row.keys():
                    if (has_window or completed is not None or not review_fields<=row.keys() or did not in self.active_trials
                            or pathway is None or not positive_int(row["trial_review_episode_id"])
                            or row["trial_review_episode_id"] in trial_episodes):
                        raise ValueError("Invalid or ambiguous expired trial review window")
                    try:
                        start=utc(datetime.fromisoformat(row["trial_review_started_at"]))
                        deadline=utc(datetime.fromisoformat(row["trial_review_deadline"]))
                        generated=datetime.fromtimestamp(document["generated_at"],timezone.utc)
                        if not start<deadline<=generated:
                            raise ValueError("Trial review window not expired")
                    except (TypeError,ValueError,OverflowError,OSError):
                        raise ValueError("Invalid expired trial review timestamps") from None
                    trial_episodes.add(row["trial_review_episode_id"])
                    window={"trial_review_episode_id":row["trial_review_episode_id"],
                            "trial_review_started_at":start,"trial_review_deadline":deadline}
                if completed is not None and (completed is not True or pathway is None or (trial_months is None and not has_window)):
                    raise ValueError("Unverified trial completion")
                tier=row.get("ca_tier")
                wid=row.get("prestige_wom_id")
                if ({"trial_completed_months","trial_pathway","trial_pathway_completed"} & row.keys()) and did not in self.active_trials:
                    raise ValueError("Trial evidence outside current trial")
                if trial_months is not None and (type(trial_months) is not int or trial_months<0):
                    raise ValueError("Invalid trial tenure")
                if pathway is not None and pathway not in ("kc_requirements","raid_prep_program","raid_trial"):
                    raise ValueError("Invalid trial pathway")
                if ("ca_tier" in row or "prestige_wom_id" in row) and (
                        did not in self.active_members or not positive_int(wid) or wid!=primary_ids[did]
                        or tier not in ("easy","medium","hard","elite","master","grandmaster")):
                    raise ValueError("CA evidence must match current primary")
                kc=row.get("raid_kc")
                if "raid_kc" in row and (
                        tier not in ("master","grandmaster") or wid!=primary_ids[did]
                        or not isinstance(kc,dict)
                        or set(kc)!={"cox_cm","tob_hm","toa_expert","tfa"}
                        or any(v is not None and (type(v) is not int or not 0<=v<=2**63-1) for v in kc.values())):
                    raise ValueError("Invalid same-primary prestige KC evidence")
                achievements=frozenset(("master_ca","grandmaster_ca") if tier=="grandmaster" else ("master_ca",) if tier=="master" else ())
                parsed[did]={"current_rank":rank,"completed_months":trial_months if did in self.active_trials else months,
                             "held_skill_ranks":tuple(held),"trial_pathway":pathway,"trial_pathway_completed":completed,
                             "ca_tier":tier,"prestige_wom_id":wid,"raid_kc":kc,"verified_achievements":achievements,**window,
                             **({"effective_tenure_date":effective_date} if effective_date is not None else {})}
            if set(parsed)!=eligible:
                raise ValueError("Incomplete rank evidence coverage")
            self.rank_evidence=parsed
        self.generated_at = document["generated_at"]

    def identity(self, wom_id, *, now=None):
        now = int(time.time()) if now is None else now
        if type(now) is not int or not 0 <= now - self.generated_at <= MAX_AGE_SECONDS:
            raise ValueError("CP membership snapshot no longer fresh")
        if not positive_int(wom_id):
            raise ValueError("Stable WOM identity required")
        return self.identities.get(wom_id)


def fetch_membership(url, token):
    """Fetch schema 2 over the restricted private Sync transport.

    Fail closed on transport errors or invalid/stale snapshots. This is a
    read-only integration primitive, not a live listener or award authorization.
    """
    from contributions_dink_vetting import fetch_private_document
    document = fetch_private_document(url, token, endpoint="/contributions/membership")
    return MembershipSnapshot(document)


def fetch_evidence_https(url, token, *, expected_host, endpoint):
    """Read only a configured TLS evidence endpoint without redirects or proxies."""
    import re
    import json
    from urllib.parse import urlsplit
    from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
    from contributions_dink_receiver import unique_object, invalid_constant
    if not isinstance(expected_host,str) or not re.fullmatch(r"[a-z0-9-]+\.up\.railway\.app",expected_host):
        raise ValueError("Explicit Railway HTTPS host required")
    if endpoint not in ("/contributions/membership","/contributions/rank-evidence","/contributions/competitions"):
        raise ValueError("Unsupported evidence endpoint")
    if url != "https://" + expected_host + endpoint:
        raise ValueError("Unexpected membership HTTPS URL")
    parts=urlsplit(url)
    if parts.hostname!=expected_host or parts.scheme!="https":
        raise ValueError("Unexpected HTTPS origin")
    if not isinstance(token,str) or not re.fullmatch(r"[0-9a-f]{64}",token):
        raise ValueError("Dedicated membership HTTPS credential required")
    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs):
            return None
    opener=build_opener(ProxyHandler({}),NoRedirect())
    request=Request(url,headers={"Authorization":"Bearer "+token,"Accept":"application/json"})
    with opener.open(request,timeout=35) as response:
        if response.status!=200 or response.headers.get_content_type()!="application/json":
            raise ValueError("Unexpected membership response")
        raw=response.read(1024*1024+1)
    if len(raw)>1024*1024:
        raise ValueError("Membership response too large")
    return json.loads(raw,object_pairs_hook=unique_object,parse_constant=invalid_constant)


def fetch_membership_https(url,token,*,expected_host):
    document=fetch_evidence_https(url,token,expected_host=expected_host,endpoint="/contributions/membership")
    if "rank_evidence" in document:
        raise ValueError("Membership-only endpoint returned private rank evidence")
    return MembershipSnapshot(document)


def fetch_apex_rank_https(url,token,*,expected_host):
    document=fetch_evidence_https(url,token,expected_host=expected_host,endpoint="/contributions/rank-evidence")
    snapshot=MembershipSnapshot(document)
    if snapshot.rank_evidence is None:
        raise ValueError("Authoritative rank evidence unavailable")
    return snapshot
