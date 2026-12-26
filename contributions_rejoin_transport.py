"""Read-only authenticated Sync rejoin transport. No ledger or Discord writes."""
import json
import re
import secrets
import time
from collections import defaultdict
from datetime import datetime,timezone
from urllib.request import Request,build_opener,ProxyHandler,HTTPRedirectHandler
from contributions_policy import GUILD_ID,ET,positive_int,stamp,utc
from contributions_dink_receiver import unique_object,invalid_constant

GROUP_ID=25802
PATH="/contributions/rejoin-evidence"
MAX_ROWS=1000
MAX_BYTES=1024*1024
MAX_CAPTURE_AGE=7200

def validate_document(document,nonce,now):
    fields={"schema_version","guild_id","group_id","nonce","generated_at",
            "captured_at","complete","held_members","episodes"}
    if not isinstance(document,dict) or type(document.get("schema_version")) is not int:
        raise ValueError("Invalid rejoin schema")
    version=document["schema_version"]
    if version in (2,3):
        fields|={"hold_reasons","recorded_bindings"}
    if version==3:
        fields.add("departures")
    if (set(document)!=fields or version not in (1,2,3) or
        document["guild_id"]!=GUILD_ID or document["group_id"]!=GROUP_ID or
        document["nonce"]!=nonce or document["complete"] is not True or
        type(now) is not int or type(document["generated_at"]) is not int or
        not 0<=now-document["generated_at"]<=30 or
        type(document["held_members"]) is not int or not 0<=document["held_members"]<=10000 or
        not isinstance(document["episodes"],list) or len(document["episodes"])>MAX_ROWS):
        raise ValueError("Invalid, incomplete or stale rejoin document")
    if version in (2,3):
        reasons=document["hold_reasons"]
        allowed={"ambiguous_link_ownership","primary_changed_after_receipt",
                 "member_wide_multi_account_review","historical_ownership_or_episode_conflict",
                 "late_earlier_episode","episode_owned_by_another_member"}
        if (not isinstance(reasons,dict) or not set(reasons)<=allowed
                or any(not positive_int(n) or n>10000 for n in reasons.values())
                or sum(reasons.values())!=document["held_members"]
                or type(document["recorded_bindings"]) is not int
                or not 0<=document["recorded_bindings"]<=10000):
            raise ValueError("Invalid aggregate hold or binding evidence")
    def moment(raw):
        if not isinstance(raw,str):
            raise ValueError("UTC timestamp required")
        value=utc(datetime.fromisoformat(raw))
        if raw!=stamp(value):
            raise ValueError("Noncanonical timestamp")
        return value
    captured=moment(document["captured_at"])
    if not 0<=now-captured.timestamp()<=MAX_CAPTURE_AGE:
        raise ValueError("Stale independently captured rejoin evidence")
    effective=datetime(2026,12,18,tzinfo=ET)
    histories=defaultdict(list)
    earlier=None
    source_keys=set()
    for row in document["episodes"]:
        if not isinstance(row,dict) or set(row)!={"discord_id","wom_id","departed_at","rejoined_at","evidence_ref"}:
            raise ValueError("Malformed episode")
        did,wid=row["discord_id"],row["wom_id"]
        if not positive_int(did) or not positive_int(wid):
            raise ValueError("Invalid identity")
        left,joined=moment(row["departed_at"]),moment(row["rejoined_at"])
        if not effective<=left<joined<=captured:
            raise ValueError("Invalid episode time")
        order=(did,left)
        source=(wid,left)
        proof=f"sync:wom-rejoin:{GUILD_ID}:{did}:{wid}:{stamp(left)}"
        if (earlier is not None and earlier>=order or source in source_keys or row["evidence_ref"]!=proof):
            raise ValueError("Duplicate, conflicting or noncanonical rejoin evidence")
        earlier=order
        source_keys.add(source)
        history=histories[did]
        if history and (history[-1]["rejoined_at"]>=left or history[-1]["wom_id"]!=wid):
            raise ValueError("Overlapping or mixed member evidence")
        history.append({"discord_id":did,"wom_id":wid,"departed_at":left,"rejoined_at":joined,"evidence_ref":proof})
    if version==3:
        validate_departures(document, now, histories)
    return dict(histories)

def validate_departures(document, now, histories):
    """Validate historical member-wide departure receipts, not current absence.

    A matching later rejoin can exist. Neither a missing rejoin nor an old
    confirmed departure authorizes a current balance reset on its own.
    """
    rows=document.get("departures")
    if document.get("schema_version")!=3 or not isinstance(rows,list) or len(rows)>MAX_ROWS:
        raise ValueError("Bounded departure schema required")
    effective=datetime(2026,12,18,tzinfo=ET)
    generated=datetime.fromtimestamp(document["generated_at"],timezone.utc)
    if not 0<=now-document["generated_at"]<=30:
        raise ValueError("Stale departure receipt transport")
    def moment(raw):
        if not isinstance(raw,str):
            raise ValueError("UTC timestamp required")
        value=utc(datetime.fromisoformat(raw))
        if raw!=stamp(value):
            raise ValueError("Noncanonical departure timestamp")
        return value
    earlier=None
    source_keys=set()
    departures=defaultdict(list)
    for row in rows:
        if not isinstance(row,dict) or set(row)!={"discord_id","wom_id","departed_at",
                "verified_at","account_ids","account_events","evidence_ref"}:
            raise ValueError("Malformed departure receipt")
        did,wid=row["discord_id"],row["wom_id"]
        ids,events=row["account_ids"],row["account_events"]
        if (not positive_int(did) or not positive_int(wid) or not isinstance(ids,list)
                or not 1<=len(ids)<=100 or not all(positive_int(p) for p in ids)
                or ids!=sorted(set(ids)) or wid not in ids
                or not isinstance(events,list) or len(events)!=len(ids)):
            raise ValueError("Invalid departure identity or account set")
        left,verified=moment(row["departed_at"]),moment(row["verified_at"])
        if not effective<=left<=verified<=generated:
            raise ValueError("Invalid departure time")
        times=[]
        for pid,pair in zip(ids,events):
            if not isinstance(pair,list) or len(pair)!=2 or type(pair[0]) is not int or pair[0]!=pid:
                raise ValueError("Incomplete departure account events")
            times.append(moment(pair[1]))
        if max(times)!=left:
            raise ValueError("Member-wide absence must start at final account exit")
        order=(did,left)
        source=(wid,left)
        proof=f"sync:wom-departure:{GUILD_ID}:{did}:{wid}:{stamp(left)}"
        if (earlier is not None and earlier>=order or source in source_keys or row["evidence_ref"]!=proof):
            raise ValueError("Duplicate or conflicting departure proof")
        # Same owner and primary across known history; don't infer that a
        # receipt lacking a completed episode is currently open.
        if any(e["wom_id"]!=wid or e["departed_at"]<left<=e["rejoined_at"]
               or (e["departed_at"]==left and verified>=e["rejoined_at"])
               for e in histories.get(did,[])):
            raise ValueError("Departure conflicts with completed rejoin evidence")
        if departures[did] and departures[did][-1]["wom_id"]!=wid:
            raise ValueError("Mixed departure ownership")
        earlier=order
        source_keys.add(source)
        departures[did].append({"discord_id":did,"wom_id":wid,"departed_at":left,
            "verified_at":verified,"account_ids":tuple(ids),"account_events":tuple(zip(ids,times)),
            "evidence_ref":proof})
    return dict(departures)

def transport_settings(env):
    host=env.get("CP_REJOIN_EXPORT_HTTPS_HOST","")
    url=env.get("CP_REJOIN_EXPORT_HTTPS_URL","")
    token=env.get("CP_REJOIN_EXPORT_TOKEN","")
    if (not re.fullmatch(r"[a-z0-9-]+\.up\.railway\.app",host) or url!="https://"+host+PATH
            or not re.fullmatch(r"[0-9a-f]{64}",token) or token in tuple(env.get(k) for k in (
                "DINK_REGISTRY_KEY","DINK_ENROLLMENT_KEY","DINK_TOKEN_KEY","DINK_HASH_KEY",
                "DINK_OBSERVATION_EXPORT_KEY","CP_CONNECTIVITY_PILOT_TOKEN","CP_COHORT_PILOT_TOKEN",
                "CP_MEMBERSHIP_HTTPS_TOKEN","CP_APEX_EVIDENCE_HTTPS_TOKEN","CP_TRIAL_PROJECTION_TOKEN",
                "RANKING_REGISTRY_TOKEN"))):
        raise ValueError("Exact dedicated TLS rejoin evidence transport required")
    return url,token

def fetch_document_details(url,token,*,version=2):
    if type(version) is not int or version not in (2,3):
        raise ValueError("Unsupported requested schema")
    nonce=secrets.token_hex(16)
    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs):
            return None
    opener=build_opener(ProxyHandler({}),NoRedirect())
    request=Request(url,headers={"Authorization":"Bearer "+token,"Accept":"application/json",
                                "X-Novus-Rejoin-Nonce":nonce,"X-Novus-Rejoin-Version":str(version)})
    with opener.open(request,timeout=15) as response:
        if (response.status!=200 or response.headers.get_content_type()!="application/json"
                or "no-store" not in {p.strip().lower() for p in response.headers.get("Cache-Control","").split(",")}):
            raise ValueError("Unexpected rejoin response")
        raw=response.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES:
        raise ValueError("Rejoin response too large")
    document=json.loads(raw,object_pairs_hook=unique_object,parse_constant=invalid_constant)
    now=int(time.time())
    histories=validate_document(document,nonce,now)
    if version==3 and document["schema_version"]!=3:
        raise ValueError("Requested departure schema unavailable")
    return histories,document

def fetch_document(url,token):
    histories,document=fetch_document_details(url,token)
    return histories,document["held_members"]
