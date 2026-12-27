"""Explicit HTTPS client for signed single-account observation pages."""
import re
import secrets
import time
from urllib.parse import urlsplit
from urllib.request import Request,build_opener,HTTPRedirectHandler,ProxyHandler
from dink_observation_protocol import PATH,MAX_RESPONSE,encode,sign,verify,request_fields,response_fields


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def observation_loader(origin,key,*,expected_host,scope_wom_id):
    """Require the configured Railway origin; no redirect/proxy or arbitrary URLs."""
    if not isinstance(expected_host,str) or not re.fullmatch(r"[a-z0-9-]+\.up\.railway\.app",expected_host):
        raise ValueError("Explicit Railway HTTPS observation host required")
    if origin!="https://"+expected_host:
        raise ValueError("Unexpected observation HTTPS origin")
    url=urlsplit(origin)
    if url.scheme!="https" or url.hostname!=expected_host:
        raise ValueError("Unexpected observation HTTPS origin")
    sign(key,b"request",b"")
    request_fields({"nonce":"0"*64,"issued_at":int(time.time()),"wom_id":scope_wom_id,
                    "stream_id":None,"cursor":0})
    opener=build_opener(ProxyHandler({}),NoRedirect())
    def load(*,stream_id,cursor):
        document=request_fields({"nonce":secrets.token_hex(32),"issued_at":int(time.time()),
                                 "wom_id":scope_wom_id,"stream_id":stream_id,"cursor":cursor})
        body=encode(document)
        request=Request(origin+PATH,data=body,method="POST",headers={
            "Content-Type":"application/json","Accept":"application/json","Cache-Control":"no-store",
            "X-Novus-Observation-Signature":sign(key,b"request",body)})
        with opener.open(request,timeout=15) as response:
            if response.status!=200 or response.headers.get_content_type()!="application/json":
                raise ValueError("Observation export unavailable")
            raw=response.read(MAX_RESPONSE+1)
            page=verify(key,b"response",raw,response.headers.get("X-Novus-Observation-Signature"),MAX_RESPONSE)
        return response_fields(page,document)
    return load
