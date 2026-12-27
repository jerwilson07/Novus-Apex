import tempfile
import unittest
from pathlib import Path
from dink_pilot_runtime import build, pilot_config

class PilotRuntimeTests(unittest.TestCase):
    def test_explicit_single_user_and_separate_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            env={"DINK_PILOT_ENABLED":"true","DINK_PILOT_USER_ID":"123456789012345678",
                 "DINK_PILOT_DATA_DIR":tmp,"DINK_SYNC_ORIGIN":"https://sync.example.com",
                 "DINK_RECEIVER_ORIGIN":"https://receiver.example.com",
                 "DINK_REGISTRY_KEY":"01"*32,"DINK_ENROLLMENT_KEY":"02"*32,
                 "DINK_TOKEN_KEY":"03"*32,"DINK_HASH_KEY":"04"*32}
            app,port=build(env)
            self.assertEqual(port,8080)
            self.assertEqual({r.resource.canonical for r in app.router.routes()},
                {"/dink","/internal/dink/enroll/v1","/health"})
            self.assertTrue((Path(tmp)/"dink_feed_tokens.sqlite3").exists())
            self.assertTrue((Path(tmp)/"dink_feed_observations.sqlite3").exists())
            for key,value in (("DINK_PILOT_ENABLED","false"),("DINK_PILOT_USER_ID",""),
                              ("DINK_TOKEN_KEY","01"*32),("DINK_PILOT_DATA_DIR",".")):
                with self.assertRaises(ValueError):
                    pilot_config(dict(env,**{key:value}))

    def test_disabled_receiver_exposes_health_only(self):
        app,port=build({"DINK_PILOT_ENABLED":"false","PORT":"8080"})
        self.assertEqual(port,8080)
        self.assertEqual({r.resource.canonical for r in app.router.routes()},{"/health"})


    def test_observation_export_is_opt_in_and_independently_scoped(self):
        from dink_observation_protocol import PATH
        with tempfile.TemporaryDirectory() as tmp:
            env={"DINK_PILOT_ENABLED":"true","DINK_PILOT_USER_ID":"123456789012345678",
                 "DINK_PILOT_DATA_DIR":tmp,"DINK_SYNC_ORIGIN":"https://sync.example.com",
                 "DINK_RECEIVER_ORIGIN":"https://receiver.example.com",
                 "DINK_REGISTRY_KEY":"01"*32,"DINK_ENROLLMENT_KEY":"02"*32,
                 "DINK_TOKEN_KEY":"03"*32,"DINK_HASH_KEY":"04"*32,
                 "DINK_OBSERVATION_EXPORT_ENABLED":"true",
                 "DINK_OBSERVATION_EXPORT_KEY":"05"*32,"DINK_OBSERVATION_EXPORT_WOM_ID":"12345"}
            app,_=build(env)
            self.assertIn(PATH,{r.resource.canonical for r in app.router.routes()})
            for change in ({"DINK_OBSERVATION_EXPORT_KEY":"01"*32},{"DINK_OBSERVATION_EXPORT_WOM_ID":""}):
                with self.assertRaises(ValueError):
                    build(dict(env,**change))
