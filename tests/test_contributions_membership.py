import unittest
from copy import deepcopy
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID, VerifiedIdentity
from contributions_ranking_preview import Participant, preview_drop, preview_trial_approval
from contributions_valuation import CatalogueEntry, Quote

def fixture():
    return {"schema_version":2,"guild_id":GUILD_ID,"group_id":25802,"generated_at":1000,
            "complete":True,"roster":[{"wom_id":1,"rsn":"Main"},
            {"wom_id":2,"rsn":"Trial"},{"wom_id":3,"rsn":"Trial alt"},
            {"wom_id":4,"rsn":"Unknown"}],
            "links":[{"wom_id":1,"discord_id":11,"primary":True},
                     {"wom_id":2,"discord_id":12,"primary":True},
                     {"wom_id":3,"discord_id":12,"primary":False}],
            "active_discord_ids":[11],"trial_discord_ids":[12],"ineligible_wom_ids":[]}

class MembershipSnapshotTests(unittest.TestCase):
    def test_separate_trial_and_full_member(self):
        s=MembershipSnapshot(fixture(),now=1000)
        full=s.identity(1,now=1000)
        trial=s.identity(2,now=1000)
        self.assertTrue(full.eligible())
        self.assertFalse(trial.eligible())
        self.assertTrue(trial.eligible_for_cp())
        self.assertEqual(s.identity(3,now=1000).discord_id,trial.discord_id)
        self.assertIsNone(s.identity(4,now=1000))
        self.assertFalse(VerifiedIdentity(12,2,True,True).eligible_for_cp())

    def test_trial_drop_preview_and_graduation(self):
        s=MembershipSnapshot(fixture(),now=1000)
        team=[Participant("Main",s.identity(1,now=1000)),
              Participant("Trial",s.identity(2,now=1000))]
        result=preview_drop(CatalogueEntry(123,"fixture"),Quote(123,100000000,1000,1000),
                            1,"Trial",team,verified_party=True)
        self.assertEqual(result["awards"],{11:50,12:50})
        self.assertEqual(preview_trial_approval("raid_trial",1,300,
            verified_active_trial=True,pathway_completed=True)["status"],"review_required")
        self.assertEqual(preview_trial_approval("raid_trial",1,299,
            verified_active_trial=True,pathway_completed=True)["status"],"not_eligible")
        self.assertEqual(preview_drop(CatalogueEntry(123,"fixture"),Quote(123,100000000,1000,1000),
            1,"Trial",team+[Participant("Trial alt",s.identity(3,now=1000))],
            verified_party=True)["status"],"needs_review")

    def test_transition_keeps_discord_id(self):
        doc=fixture()
        before=MembershipSnapshot(doc,now=1000).identity(2,now=1000)
        doc["trial_discord_ids"]=[]
        doc["active_discord_ids"].append(12)
        after=MembershipSnapshot(doc,now=1000).identity(2,now=1000)
        self.assertEqual(before.discord_id,after.discord_id)
        self.assertTrue(after.eligible())
        self.assertFalse(after.active_trial)

    def test_stale_or_ambiguous_evidence_rejected(self):
        for field,value in (("schema_version",1),("complete",False),
                            ("trial_discord_ids",[11]),("generated_at",879),
                            ("ineligible_wom_ids",[2]),("active_discord_ids",[11,11])):
            with self.subTest(field=field):
                doc=fixture()
                doc[field]=value
                with self.assertRaises(ValueError): MembershipSnapshot(doc,now=1000)
        doc=fixture()
        doc["links"][1]["primary"]=False
        with self.assertRaises(ValueError): MembershipSnapshot(doc,now=1000)
        snapshot=MembershipSnapshot(fixture(),now=1000)
        with self.assertRaises(ValueError): snapshot.identity(2,now=1121)


class MembershipTransportTests(unittest.TestCase):
    URL = "http://sync.railway.internal:8091/contributions/membership"
    TOKEN = "x" * 43

    def test_authenticated_schema_two_transport(self):
        import json
        from unittest.mock import patch, MagicMock
        from contributions_membership import fetch_membership
        response=MagicMock()
        response.__enter__.return_value=response
        response.status=200
        response.headers.get_content_type.return_value="application/json"
        response.read.return_value=json.dumps(fixture()).encode()
        with patch("urllib.request.build_opener") as build, patch("contributions_membership.time.time",return_value=1000):
            build.return_value.open.return_value=response
            snapshot=fetch_membership(self.URL,self.TOKEN)
            request=build.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url,self.URL)
            self.assertEqual(request.get_header("Authorization"),"Bearer "+self.TOKEN)
            self.assertTrue(snapshot.identity(2,now=1000).eligible_for_cp())
            self.assertFalse(snapshot.identity(2,now=1000).eligible())
            self.assertEqual(response.read.call_args.args[0],1024*1024+1)

    def test_reject_untrusted_urls_without_network(self):
        from unittest.mock import patch
        from contributions_membership import fetch_membership
        for url in ("https://example.org/contributions/membership",
                    "http://sync.railway.internal:8091/ranking/registry",
                    self.URL+"?token=x",
                    "http://sync.railway.internal.evil.org:8091/contributions/membership",
                    "http://u:p@sync.railway.internal:8091/contributions/membership"):
            with self.subTest(url=url), patch("urllib.request.build_opener") as build:
                with self.assertRaises(ValueError):
                    fetch_membership(url,self.TOKEN)
                build.assert_not_called()

    def test_invalid_or_stale_response_fails_closed(self):
        import json
        from unittest.mock import patch, MagicMock
        from contributions_membership import fetch_membership
        stale=fixture()
        stale["generated_at"]=879
        for raw in (json.dumps(stale).encode(),b'{"complete":true,"complete":false}',b'x'*(1024*1024+1)):
            response=MagicMock()
            response.__enter__.return_value=response
            response.status=200
            response.headers.get_content_type.return_value="application/json"
            response.read.return_value=raw
            with patch("urllib.request.build_opener") as build, patch("contributions_membership.time.time",return_value=1000):
                build.return_value.open.return_value=response
                with self.assertRaises(ValueError):
                    fetch_membership(self.URL,self.TOKEN)


class MembershipHTTPSTransportTests(unittest.TestCase):
    HOST = "sync-example.up.railway.app"
    URL = "https://" + HOST + "/contributions/membership"
    TOKEN = "a" * 64

    def test_tls_transport_uses_separate_token_and_schema(self):
        import json
        from unittest.mock import patch, MagicMock
        from contributions_membership import fetch_membership_https
        response=MagicMock()
        response.__enter__.return_value=response
        response.status=200
        response.headers.get_content_type.return_value="application/json"
        response.read.return_value=json.dumps(fixture()).encode()
        with patch("urllib.request.build_opener") as build, patch("contributions_membership.time.time",return_value=1000):
            build.return_value.open.return_value=response
            snapshot=fetch_membership_https(self.URL,self.TOKEN,expected_host=self.HOST)
            request=build.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url,self.URL)
            self.assertEqual(request.get_header("Authorization"),"Bearer "+self.TOKEN)
            self.assertTrue(snapshot.identity(2,now=1000).eligible_for_cp())
            self.assertEqual(response.read.call_args.args[0],1024*1024+1)

    def test_wrong_origin_path_and_credential_never_connect(self):
        from unittest.mock import patch
        from contributions_membership import fetch_membership_https
        cases=[(self.URL.replace("https:","http:"),self.TOKEN,self.HOST),
               (self.URL+"?x=1",self.TOKEN,self.HOST),
               (self.URL.replace("sync-example","other"),self.TOKEN,self.HOST),
               (self.URL.replace("membership","registry"),self.TOKEN,self.HOST),
               (self.URL,"x"*64,self.HOST),
               ("https://example.org/contributions/membership",self.TOKEN,"example.org")]
        with patch("urllib.request.build_opener") as build:
            for url,token,host in cases:
                with self.subTest(url=url),self.assertRaises(ValueError):
                    fetch_membership_https(url,token,expected_host=host)
            build.assert_not_called()


class ExternalTrialMembershipTests(unittest.TestCase):
    def document(self):
        doc=fixture()
        doc["external_trial_accounts"]=[{"wom_id":99,"rsn":"New Trial"}]
        doc["trial_discord_ids"].append(99)
        doc["links"].append({"wom_id":99,"discord_id":99,"primary":True})
        return doc

    def test_external_trial_eligible_but_not_in_clan(self):
        from contributions_dink_vetting import Schema2PilotRegistry
        snap=MembershipSnapshot(self.document(),now=1000)
        self.assertNotIn(99,snap.roster)
        self.assertEqual(snap.account_names[99],"new trial")
        self.assertTrue(snap.identity(99,now=1000).eligible_for_cp())
        self.assertFalse(snap.identity(99,now=1000).eligible())
        self.assertEqual(Schema2PilotRegistry(snap).by_name["new trial"],99)

    def test_external_identity_cannot_be_member_or_unlinked(self):
        doc=self.document()
        doc["trial_discord_ids"].remove(99)
        doc["active_discord_ids"].append(99)
        with self.assertRaises(ValueError):
            MembershipSnapshot(doc,now=1000)
        doc=self.document()
        doc["links"].pop()
        doc["trial_discord_ids"].remove(99)
        with self.assertRaises(ValueError):
            MembershipSnapshot(doc,now=1000)
        doc=self.document()
        doc["external_trial_accounts"][0]["rsn"]=doc["roster"][0]["rsn"]
        with self.assertRaises(ValueError):
            MembershipSnapshot(doc,now=1000)


class ApexEvidenceHTTPSTests(unittest.TestCase):
    def test_membership_and_rank_scope_are_not_interchangeable(self):
        from unittest.mock import patch
        from contributions_membership import fetch_membership_https,fetch_apex_rank_https,fetch_evidence_https
        host="sync-apex.up.railway.app"
        token="b"*64
        url="https://"+host+"/contributions/rank-evidence"
        with patch("urllib.request.build_opener") as build:
            with self.assertRaises(ValueError):
                fetch_membership_https(url,token,expected_host=host)
            with self.assertRaises(ValueError):
                fetch_evidence_https(url,token,expected_host=host,endpoint="/ranking/registry")
            build.assert_not_called()
        with patch("contributions_membership.fetch_evidence_https",return_value=fixture()) as fetch, patch("contributions_membership.time.time",return_value=1000):
            with self.assertRaises(ValueError):
                fetch_apex_rank_https(url,token,expected_host=host)
            fetch.assert_called_once_with(url,token,expected_host=host,endpoint="/contributions/rank-evidence")
        doc=fixture()
        doc["rank_evidence"]=[]
        with patch("contributions_membership.fetch_evidence_https",return_value=doc):
            with self.assertRaises(ValueError):
                fetch_membership_https("https://"+host+"/contributions/membership",token,expected_host=host)


class TrialWindowSnapshotTests(unittest.TestCase):
    def document(self):
        doc=fixture()
        doc["rank_evidence"]=[
            {"discord_id":11,"current_rank":"squire","completed_months":1,"held_skill_ranks":[]},
            {"discord_id":12,"current_rank":None,"completed_months":None,"held_skill_ranks":[],
             "trial_pathway":"raid_trial","trial_episode_id":7,
             "trial_started_at":"1970-01-01T00:10:00+00:00",
             "trial_deadline":"1970-01-01T00:30:00+00:00","trial_pathway_completed":True}]
        return doc

    def test_verified_episode_without_separate_tenure_gate(self):
        snapshot=MembershipSnapshot(self.document(),now=1000)
        row=snapshot.rank_evidence[12]
        self.assertEqual(row["trial_episode_id"],7)
        self.assertEqual(row["trial_started_at"].timestamp(),600)
        self.assertEqual(row["trial_deadline"].timestamp(),1800)
        self.assertTrue(row["trial_pathway_completed"])
        self.assertIsNone(row["completed_months"])

    def test_reject_incomplete_naive_future_or_expired_windows(self):
        for key,value in (("trial_episode_id",True),("trial_started_at","1970-01-01T00:10:00"),
                          ("trial_started_at","1970-01-01T00:25:00+00:00"),
                          ("trial_deadline","1970-01-01T00:16:40+00:00")):
            with self.subTest(key=key,value=value):
                doc=self.document()
                doc["rank_evidence"][1][key]=value
                with self.assertRaises(ValueError):
                    MembershipSnapshot(doc,now=1000)
        doc=self.document()
        del doc["rank_evidence"][1]["trial_deadline"]
        with self.assertRaises(ValueError):
            MembershipSnapshot(doc,now=1000)
        doc=self.document()
        doc["rank_evidence"][0].update(trial_episode_id=8,
            trial_started_at="1970-01-01T00:10:00+00:00",
            trial_deadline="1970-01-01T00:30:00+00:00",trial_pathway="raid_trial")
        with self.assertRaises(ValueError):
            MembershipSnapshot(doc,now=1000)

    def test_expired_review_is_separate_from_current_window(self):
        doc=self.document()
        row=doc["rank_evidence"][1]
        for key in ("trial_episode_id","trial_started_at","trial_deadline","trial_pathway_completed"):
            row.pop(key)
        row.update(trial_review_episode_id=7,trial_review_started_at="1970-01-01T00:10:00+00:00",
                   trial_review_deadline="1970-01-01T00:16:40+00:00")
        parsed=MembershipSnapshot(doc,now=1000).rank_evidence[12]
        self.assertEqual(parsed["trial_review_episode_id"],7)
        self.assertNotIn("trial_episode_id",parsed)
        row["trial_review_deadline"]="1970-01-01T00:30:00+00:00"
        with self.assertRaises(ValueError):
            MembershipSnapshot(doc,now=1000)
