import asyncio
import unittest
from unittest.mock import AsyncMock,patch
from contributions_valuation import WikiPriceCache,fetch_latest,WIKI_BASE

class PriceCacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_coalesced_refresh_and_stale_failure(self):
        mono=[1000]
        epoch=[10000]
        payload={"data":{"20997":{"high":1000000000,"low":900000000,"highTime":9999,"lowTime":9998}}}
        fetch=AsyncMock(side_effect=[payload,RuntimeError("offline"),payload])
        cache=WikiPriceCache(None,"Novus test",clock=lambda:mono[0],epoch=lambda:epoch[0])
        with patch("contributions_valuation.fetch_latest",fetch):
            quotes=await asyncio.gather(*(cache.quote(20997) for _ in range(10)))
            self.assertEqual(fetch.await_count,1)
            self.assertTrue(all(q.gp==950000000 for q in quotes))
            copy=await cache.latest()
            copy["data"]["20997"]["high"]=1
            self.assertEqual((await cache.quote(20997)).gp,950000000)
            mono[0]+=300
            self.assertIsNone(await cache.latest())
            self.assertIsNone(await cache.latest())
            self.assertEqual(fetch.await_count,2)
            mono[0]+=60
            self.assertIsNotNone(await cache.latest())
            epoch[0]+=86401
            self.assertIsNone(await cache.quote(20997))

    async def test_bounded_fetch_and_duplicate_keys(self):
        class Body:
            def __init__(self,chunks):
                self.chunks=chunks
            async def iter_chunked(self,n):
                for chunk in self.chunks:
                    yield chunk
        class Response:
            status=200
            content_type="application/json"
            def __init__(self,chunks):
                self.content=Body(chunks)
            def raise_for_status(self): pass
            async def __aenter__(self): return self
            async def __aexit__(self,*args): pass
        class Session:
            def __init__(self,chunks): self.chunks=chunks
            def get(self,url,**kw):
                assert url==WIKI_BASE+"/latest" and kw["allow_redirects"] is False
                return Response(self.chunks)
        self.assertEqual(await fetch_latest(Session([b'{"data":{}}']),"Novus test"),{"data":{}})
        for body in ([b'{"data":{},"data":{}}'],[b'{"data":{"1":{"high":NaN}}}'],[b'x'*(8*1024*1024+1)]):
            with self.assertRaises(ValueError):
                await fetch_latest(Session(body),"Novus test")
