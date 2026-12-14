"""Staged private redemption endpoint. Do not mount on public runtime yet."""
import asyncio
from aiohttp import web
from dink_enrollment_protocol import REDEEM_PATH, verify, setup_response
from dink_private_setup import private_setup

def make_enrollment_app(*, key, tokens, snapshot_loader, receiver_origin, pilot_users):
    # Validate deployment configuration without issuing real credentials.
    private_setup(receiver_origin, "a"*43, actor_id=1, recipient_id=1)
    allowed=frozenset(pilot_users)
    if not allowed or any(type(x) is not int or x<=0 for x in allowed):
        raise ValueError("Explicit pilot accounts required")
    if not isinstance(key,bytes) or len(key)<32:
        raise ValueError("Dedicated enrollment key required")
    app=web.Application(client_max_size=1024)
    lock=asyncio.Lock()

    async def redeem(request):
        if request.content_type!="application/json" or request.content_length is None or not 0<request.content_length<=1024:
            return web.Response(status=400)
        try:
            actor=int(request.headers.get("X-Novus-Actor",""))
            if actor not in allowed:
                return web.Response(status=403)
            raw=await request.read()
            sig=request.headers.get("X-Novus-Signature")
            proof=verify(key,raw,sig,actor_id=actor)
        except (ValueError,TypeError,UnicodeError,RecursionError):
            return web.Response(status=401)
        if lock.locked():
            return web.Response(status=503)
        try:
            async with lock:
                snapshot=await asyncio.wait_for(asyncio.to_thread(snapshot_loader),timeout=8)
                token=await asyncio.to_thread(tokens.redeem_enrollment,raw,sig,
                    actor_id=actor,enrollment_key=key,snapshot=snapshot)
                setup=private_setup(receiver_origin,token,actor_id=actor,recipient_id=actor)
                body,signature=setup_response(key,proof,setup["webhook_url"])
                return web.Response(body=body,content_type="application/json",
                    headers={"X-Novus-Signature":signature,"Cache-Control":"no-store"})
        except ValueError:
            return web.Response(status=409)
        except Exception:
            # Never log raw request, response, token, assertion or exception text.
            return web.Response(status=503)

    app.router.add_post(REDEEM_PATH,redeem)
    return app
