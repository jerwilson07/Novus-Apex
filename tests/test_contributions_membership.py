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
