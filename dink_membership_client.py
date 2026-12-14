"""Staged HTTPS registry client; no deployment wiring."""
import secrets
import time
from urllib.parse import urlsplit
from urllib.request import Request,build_opener,HTTPRedirectHandler,ProxyHandler
from dink_membership_protocol import PATH,MAX_RESPONSE,encode,verify,sign,response_fields
from dink_feed_gate import membership_index

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def registry_loader(origin,key):
    u=urlsplit(origin)
    if (u.scheme!="https" or not u.hostname or u.username or u.password or
            u.path not in ("","/") or u.query or u.fragment):
        raise ValueError("Explicit HTTPS registry origin required")
    sign(key,b"request",b"")
    url=origin.rstrip("/")+PATH
    opener=build_opener(ProxyHandler({}),NoRedirect())
    def load():
        nonce=secrets.token_hex(32)
        body=encode({"nonce":nonce,"issued_at":int(time.time())})
        req=Request(url,data=body,method="POST",headers={
            "Content-Type":"application/json","X-Novus-Signature":sign(key,b"request",body),
            "Cache-Control":"no-store","Accept":"application/json"})
        with opener.open(req,timeout=7) as reply:
            if reply.status!=200 or reply.headers.get_content_type()!="application/json":
                raise ValueError("Registry unavailable")
            raw=reply.read(MAX_RESPONSE+1)
            data=verify(key,b"response",raw,reply.headers.get("X-Novus-Signature"),MAX_RESPONSE)
        snapshot=response_fields(data,nonce)
        membership_index(snapshot)
        return snapshot
    return load
