import unittest
from cp_connectivity_probe import config,validate

class ProbeTests(unittest.TestCase):
    def test_config_requires_separate_key_and_exact_tls_path(self):
        self.assertIsNone(config({}))
        env={"CP_CONNECTIVITY_PILOT_ENABLED":"true","CP_CONNECTIVITY_PILOT_URL":"https://test.up.railway.app/contributions/connectivity","CP_CONNECTIVITY_PILOT_TOKEN":"a"*64}
        self.assertEqual(config(env),(env["CP_CONNECTIVITY_PILOT_URL"],"a"*64))
        for overrides in ({"CP_CONNECTIVITY_PILOT_URL":"http://test.up.railway.app/contributions/connectivity"},{"CP_CONNECTIVITY_PILOT_URL":"https://test.up.railway.app/contributions/connectivity?token=x"},{"CP_APEX_EVIDENCE_HTTPS_TOKEN":"a"*64}):
            with self.assertRaises(ValueError):
                config(dict(env,**overrides))
    def test_exact_aggregate_only_nonce_and_freshness(self):
        data={"schema_version":1,"nonce":"b"*32,"generated_at":100,"members":3,"trials":2,"linked_accounts":6}
        self.assertEqual(validate(data,"b"*32,101),data)
        for invalid in (dict(data,accounts=[]),dict(data,nonce="x"),dict(data,generated_at=50),dict(data,linked_accounts=4),dict(data,members=True)):
            with self.assertRaises(ValueError):
                validate(invalid,"b"*32,101)


class ProbeResponseTests(unittest.IsolatedAsyncioTestCase):
    async def test_streamed_body_and_sanitized_failure(self):
        from types import SimpleNamespace as Obj
        from unittest.mock import patch
        from cp_connectivity_probe import read_response,ProbeRejected
        import json
        data={"schema_version":1,"nonce":"b"*32,"generated_at":100,"members":3,"trials":2,"linked_accounts":6}
        class Content:
            async def iter_chunked(self,size):
                raw=json.dumps(data).encode()
                yield raw[:15]
                yield raw[15:]
        response=Obj(status=200,content_type="application/json",headers={"Cache-Control":"private, no-store"},content=Content())
        with patch("cp_connectivity_probe.time.time",return_value=101):
            self.assertEqual(await read_response(response,"b"*32),data)
            with self.assertRaisesRegex(ProbeRejected,"response-nonce"):
                await read_response(response,"c"*32)
            response.headers={}
            with self.assertRaisesRegex(ProbeRejected,"response-cache-control"):
                await read_response(response,"b"*32)
