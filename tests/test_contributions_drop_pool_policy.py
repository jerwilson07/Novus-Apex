import unittest
from contributions_policy import VerifiedIdentity
from contributions_ranking_preview import Participant,load_draft,preview_drop
from contributions_valuation import CatalogueEntry,Quote

class DropPoolPolicyTests(unittest.TestCase):
    def preview(self,gp,n,eligible):
        party=[Participant("p"+str(i),VerifiedIdentity(100+i,200+i,True)) if i<eligible
               else Participant("p"+str(i),None,True) for i in range(n)]
        return preview_drop(CatalogueEntry(123,"fixture"),Quote(123,gp,1,1),1,"p0",party,verified_party=True)
    def test_individual_cap_and_guest_exclusion(self):
        result=self.preview(1500000000,5,4)
        self.assertEqual(result["point_pool"],1500)
        self.assertEqual(result["awards"],{100:250,101:250,102:250,103:250})
    def test_one_billion_trio_and_uncapped_party(self):
        self.assertEqual(self.preview(1000000000,3,3)["awards"],{100:250,101:250,102:250})
        self.assertEqual(self.preview(600000000,3,3)["awards"],{100:200,101:200,102:200})
        self.assertEqual(self.preview(1000000000,1,1)["awards"],{100:250})
        self.assertEqual(self.preview(1000000000,5,4)["awards"],{100:200,101:200,102:200,103:200})
    def test_guests_count_in_denominator_but_do_not_earn_points(self):
        result=self.preview(300000000,3,2)
        self.assertEqual(result['team_size'],2)
        self.assertEqual(result['awards'],{100:100,101:100}
        )
        self.assertEqual(self.preview(200000000,5,3)['awards'],{100:40,101:40,102:40})
        self.assertEqual(self.preview(90000000,3,2)['awards'],{100:30,101:30})
        self.assertEqual(self.preview(90000000,4,1)['status'],'ineligible_party')
    def test_round_per_person_after_split(self):
        self.assertEqual(self.preview(5000000,2,2)["awards"],{100:3,101:3})
        self.assertEqual(self.preview(3000000,2,2)["awards"],{100:2,101:2})
        self.assertEqual(self.preview(990000,1,1)["awards"],{})
        self.assertEqual(self.preview(37_100_000,1,1)["awards"],{100:37})
        self.assertEqual(self.preview(500_000,1,1)["awards"],{})
        self.assertEqual(self.preview(37_100_000,2,2)["awards"],{100:19,101:19})
        self.assertEqual(self.preview(1_000_000,3,3)["awards"],{})
    def test_reject_conflicting_cap_semantics(self):
        config=load_draft()
        config["drop"]["cap_scope"]="whole_drop_before_split"
        with self.assertRaises(ValueError):
            preview_drop(CatalogueEntry(123,"fixture"),Quote(123,5000000,1,1),1,"p0",
                         [Participant("p0",VerifiedIdentity(100,200,True))],verified_party=True,config=config)
