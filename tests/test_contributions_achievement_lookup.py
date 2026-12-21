import unittest
from unittest.mock import patch
from contributions_achievement_lookup import validate_evidence,configured_automatic_lookup,HOST

class AchievementLookupTests(unittest.TestCase):
    def test_identity_matched_positive_keys_only(self):
        doc={"nonce":"x","discord_id":10,"wom_id":2,"evidence":{"username":"Vecs"}}
        with patch("cp_vecs_profile_pilot.score_achievements",return_value={"items":[{"achievement":"blorva"},{"achievement":"not an unlock"}]}) as score:
            self.assertEqual(validate_evidence(doc,"x",10,2,"Vecs"),{"blorva"})
            score.assert_called_once()
            for fields in ({"nonce":"bad"},{"discord_id":11},{"wom_id":3}):
                with self.assertRaises(ValueError):
                    validate_evidence({**doc,**fields},"x",10,2,"Vecs")
            self.assertEqual(score.call_count,1)

    def test_dedicated_transport(self):
        env={"CP_MANUAL_MEMBERSHIP_HOST":HOST,"CP_MANUAL_MEMBERSHIP_URL":"https://"+HOST+"/contributions/membership","CP_MANUAL_MEMBERSHIP_TOKEN":"a"*64}
        self.assertIsNotNone(configured_automatic_lookup(env))
        self.assertIsNone(configured_automatic_lookup({**env,"OTHER_TOKEN":"a"*64}))
        self.assertIsNone(configured_automatic_lookup({**env,"CP_MANUAL_MEMBERSHIP_URL":"https://example.com"}))
