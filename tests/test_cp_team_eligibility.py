import unittest
from contributions_policy import VerifiedIdentity
from contributions_ranking_preview import Participant,preview_drop
from contributions_valuation import CatalogueEntry,Quote

class TeamEligibilityTests(unittest.TestCase):
    def setUp(self):
        self.a=Participant("alice",VerifiedIdentity(1,11,True))
        self.b=Participant("bob",VerifiedIdentity(2,22,True))
        self.g=Participant("guest",None,True)
        self.h=Participant("guest2",None,True)
        self.entry=CatalogueEntry(100,"fixture")
        self.quote=Quote(100,300_000_000,1,1)
    def preview(self,*party):
        return preview_drop(self.entry,self.quote,1,"alice",party,verified_party=True)
    def test_solo_and_clan_duo(self):
        self.assertEqual(self.preview(self.a)["awards"],{1:250})
        self.assertEqual(self.preview(self.a,self.b)["awards"],{1:150,2:150})
    def test_duo_guest_and_trio_two_guests_rejected(self):
        for party in ((self.a,self.g),(self.a,self.g,self.h)):
            result=self.preview(*party)
            self.assertEqual(result["status"],"insufficient_clan_participants")
            self.assertEqual(result["awards"],{})
    def test_trio_one_guest_counts_in_split_not_cp(self):
        result=self.preview(self.a,self.b,self.g)
        self.assertEqual(result["status"],"preview")
        self.assertEqual(result["awards"],{1:100,2:100})
    def test_unverified_and_duplicate_accounts_do_not_qualify(self):
        self.assertEqual(self.preview(self.a,Participant("unknown",None))["status"],"needs_review")
        self.assertEqual(self.preview(self.a,Participant("alt",VerifiedIdentity(1,12,True)))["status"],"needs_review")
