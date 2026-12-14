"""Private Dink pilot. No Discord, scoring, or production DB dependencies.

Protocol: https://github.com/pajlads/DinkPlugin/blob/master/docs/json-examples.md
Run as a separate process with python contributions_dink_receiver.py.
"""
import hashlib
import hmac
import json
import os
import sqlite3
import time
from pathlib import Path

from contributions_policy import normalize_rsn, positive_int

MAX_JSON=128*1024
MAX_BODY=9*1024*1024

def unique_object(pairs):
    result={}
    for key,value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key]=value
    return result

def invalid_constant(_):
    raise ValueError("invalid JSON number")

def parse_loot(payload,expected_rsn=None):
    if not isinstance(payload,dict):
        raise ValueError("invalid payload")
    if payload.get("type")!="LOOT":
        return None
    if payload.get("seasonalWorld") is not False:
        raise ValueError("seasonal or unknown world")
    rsn=normalize_rsn(payload.get("playerName"))
    if expected_rsn is not None and rsn!=normalize_rsn(expected_rsn):
        raise PermissionError("wrong account")
    account=payload.get("dinkAccountHash")
    if not isinstance(account,str) or not 16<=len(account)<=256:
        raise ValueError("missing account hash")
    extra=payload.get("extra")
    if not isinstance(extra,dict):
        raise ValueError("missing extra")
    source=extra.get("source")
    category=extra.get("category")
    if not isinstance(source,str) or not 1<=len(source)<=120 or category not in ("NPC","EVENT"):
        raise ValueError("unsupported source")
    items=extra.get("items")
    if not isinstance(items,list) or not 1<=len(items)<=100:
        raise ValueError("invalid items")
    normalized={}
    for item in items:
        if not isinstance(item,dict) or not positive_int(item.get("id")) or not positive_int(item.get("quantity")):
            raise ValueError("invalid item")
        ident=item["id"]
        if ident in normalized:
            raise ValueError("ambiguous repeated item")
        normalized[ident]=item["quantity"]
    kc=extra.get("killCount")
    if kc is not None and not positive_int(kc):
        raise ValueError("invalid KC")
    party=extra.get("party")
    if party is not None:
        if not isinstance(party,list) or not 1<=len(party)<=100:
            raise ValueError("invalid roster")
        party=sorted(normalize_rsn(name) for name in party)
        if len(set(party))!=len(party) or rsn not in party:
            raise ValueError("ambiguous roster")
    metadata=extra.get("amascutMetadata")
    team_size=None
    if metadata is not None:
        if not isinstance(metadata,dict):
            raise ValueError("invalid raid metadata")
        team_size=metadata.get("teamSize")
        if team_size is not None and (not positive_int(team_size) or team_size>100):
            raise ValueError("invalid reported team size")
    party_status="reported_unverified" if party else "unknown"
    if party and team_size is not None and team_size!=len(party):
        party_status="conflicting"
    return {"rsn":rsn,"account_fingerprint":hashlib.sha256(account.encode()).hexdigest(),
            "source":source,"category":category,"kill_count":kc,
            "items":[{"id":i,"quantity":q} for i,q in sorted(normalized.items())],
            "party":party,"party_status":party_status,"reported_team_size":team_size}

class PilotStore:
    def __init__(self,path):
        self.path=str(path)
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS pilot_observations (fingerprint TEXT PRIMARY KEY, received INTEGER NOT NULL, metadata TEXT NOT NULL)")
    def record(self,event):
        # Exact normalized fingerprint only; not a verified unique game event.
        # No-KC events cannot be reliably deduplicated across independent kills.
        data=json.dumps(event,sort_keys=True,separators=(",",":"))
        identity=json.dumps({k:v for k,v in event.items() if k!="vetting"},sort_keys=True,separators=(",",":"))
        key=hashlib.sha256(identity.encode()).hexdigest()
        with sqlite3.connect(self.path,timeout=10) as db:
            db.execute("DELETE FROM pilot_observations WHERE received < ?",(int(time.time())-7*86400,))
            if db.execute("SELECT COUNT(*) FROM pilot_observations").fetchone()[0]>=10000:
                raise OverflowError("pilot capacity")
            cur=db.execute("INSERT OR IGNORE INTO pilot_observations VALUES (?,?,?)",(key,int(time.time()),data))
            return cur.rowcount==1

def make_app(token,rsn,db_path,*,registry_loader=None,dynamic_settings=None):
    from aiohttp import web
    if not isinstance(token,str) or len(token)<43 or not token.isascii() or not all(c.isalnum() or c in "-_" for c in token):
        raise ValueError("Configure a high-entropy URL-safe pilot token")
    from contributions_dink_vetting import safe_dynamic_config
    if rsn is None and registry_loader is None:
        raise ValueError("Shared pilot requires a trusted registry")
    rsn=normalize_rsn(rsn) if rsn is not None else None
    settings=safe_dynamic_config(dynamic_settings) if dynamic_settings is not None else None
    store=PilotStore(db_path)
    app=web.Application(client_max_size=MAX_BODY)
    async def health(request):
        return web.json_response({"status":"ok","mode":"observation_only"})
    async def receive(request):
        if not hmac.compare_digest(request.match_info["token"],token):
            raise web.HTTPNotFound()
        if request.content_length is None or request.content_length>MAX_BODY:
            raise web.HTTPRequestEntityTooLarge(max_size=MAX_BODY,actual_size=request.content_length or 0)
        try:
            if request.content_type=="application/json":
                raw=await request.read()
            elif request.content_type=="multipart/form-data":
                reader=await request.multipart()
                raw=None
                count=0
                while (part:=await reader.next()) is not None:
                    count+=1
                    if count>8:
                        raise ValueError("too many parts")
                    if part.name=="payload_json":
                        if raw is not None:
                            raise ValueError("duplicate JSON")
                        buf=bytearray()
                        while (chunk:=await part.read_chunk()):
                            buf.extend(chunk)
                            if len(buf)>MAX_JSON:
                                raise ValueError("JSON too large")
                        raw=bytes(buf)
                    else:
                        # Consume but do not retain screenshot bytes.
                        await part.release()
                if raw is None:
                    raise ValueError("missing payload")
            else:
                raise ValueError("unsupported content type")
            if len(raw)>MAX_JSON:
                raise ValueError("JSON too large")
            event=parse_loot(json.loads(raw.decode("utf-8"),object_pairs_hook=unique_object,parse_constant=invalid_constant),rsn)
            if event is not None:
                import asyncio
                if registry_loader is not None:
                    try:
                        registry=await asyncio.to_thread(registry_loader)
                        vetting=registry.vet(event)
                    except (OSError,ValueError,TypeError,KeyError):
                        raise web.HTTPServiceUnavailable(text="Registry unavailable") from None
                    if vetting["status"]=="ignored_nonmember":
                        return web.Response(status=204)
                    event["vetting"]=vetting
                await asyncio.to_thread(store.record,event)
            return web.Response(status=204)
        except PermissionError:
            raise web.HTTPForbidden() from None
        except (ValueError,TypeError,UnicodeError,RecursionError):
            raise web.HTTPBadRequest(text="Invalid pilot notification") from None
        except OverflowError:
            raise web.HTTPServiceUnavailable(text="Pilot capacity reached") from None
    async def config(request):
        if settings is None or not hmac.compare_digest(request.match_info["token"],token):
            raise web.HTTPNotFound()
        return web.json_response(settings,headers={"Cache-Control":"no-store"})
    app.router.add_get("/config/{token}",config)
    app.router.add_get("/health",health)
    app.router.add_post("/dink/{token}",receive)
    return app

def main():
    from aiohttp import web
    # Refuse to start unless explicitly configured for this isolated pilot.
    if os.environ.get("DINK_PILOT_ENABLED")!="true":
        raise SystemExit("Pilot disabled")
    path=Path(os.environ["DINK_PILOT_DB"])
    if path.name!="dink_pilot.sqlite3":
        raise ValueError("Dedicated pilot database required")
    path.parent.mkdir(parents=True,exist_ok=True)
    from contributions_dink_vetting import RegistrySnapshot, fetch_registry
    registry_url=os.environ.get("DINK_PILOT_REGISTRY_URL")
    registry_path=os.environ.get("DINK_PILOT_REGISTRY")
    loader=(lambda: RegistrySnapshot.read(registry_path)) if registry_path else None
    if registry_url:
        if registry_path:
            raise ValueError("Choose one registry source")
        registry_token=os.environ["RANKING_REGISTRY_TOKEN"]
        loader=lambda: fetch_registry(registry_url,registry_token)
    membership_url=os.environ.get("DINK_PILOT_MEMBERSHIP_URL")
    if membership_url:
        if registry_url or registry_path:
            raise ValueError("Choose exactly one pilot registry source")
        from contributions_membership import fetch_membership,fetch_membership_https
        from contributions_dink_vetting import Schema2PilotRegistry
        https_host=os.environ.get("CP_MEMBERSHIP_HTTPS_HOST")
        if https_host:
            membership_token=os.environ["CP_MEMBERSHIP_HTTPS_TOKEN"]
            loader=lambda: Schema2PilotRegistry(fetch_membership_https(
                membership_url,membership_token,expected_host=https_host))
        else:
            membership_token=os.environ["RANKING_REGISTRY_TOKEN"]
            loader=lambda: Schema2PilotRegistry(fetch_membership(membership_url,membership_token))
    settings_path=os.environ.get("DINK_PILOT_CONFIG")
    settings=json.loads(Path(settings_path).read_text(encoding="utf-8")) if settings_path else None
    web.run_app(make_app(os.environ["DINK_PILOT_TOKEN"],os.environ.get("DINK_PILOT_RSN"),path,
                         registry_loader=loader,dynamic_settings=settings),
                host="0.0.0.0",port=int(os.environ.get("PORT","8080")),
                access_log=None,print=None)

if __name__=="__main__":
    main()
