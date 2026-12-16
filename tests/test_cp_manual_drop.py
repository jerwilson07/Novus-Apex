import unittest
from contributions_drop_catalogue import ItemCatalogue
from contributions_manual_drop import DropDraft, preview_manual, preview_embed, ManualDraftView
from contributions_policy import VerifiedIdentity
from contributions_ranking_preview import Participant
from contributions_valuation import CatalogueEntry, Quote

class ManualDropTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.catalogue=ItemCatalogue([{"id":20997,"name":"Twisted bow","icon":"Twisted bow.png"},
            {"id":21000,"name":"Twisted buckler"}])
        self.a=Participant("alice",VerifiedIdentity(1,11,True))
        self.b=Participant("bob",VerifiedIdentity(2,22,True))
        self.g=Participant("guest",None,True)
        self.draft=DropDraft(1,self.catalogue.resolve("item:20997"),99)
        self.entry=CatalogueEntry(20997,"fixture")
        self.quote=Quote(20997,300_000_000,1,1)
    async def test_catalogue(self):
        self.assertEqual(self.catalogue.choices("twisted bow")[0].value,"item:20997")
        self.assertEqual(self.catalogue.choices("purifying sigil")[0].value,"reward:radiant oathplate")
        self.assertEqual(self.catalogue.choices("radiant")[0].name,"Radiant Oathplate")
        self.assertIsNone(self.catalogue.resolve("fake"))
        self.assertEqual(self.catalogue.choices(""),[])
        with self.assertRaises(ValueError):
            ItemCatalogue([{"id":1,"name":"a"},{"id":1,"name":"b"}])
    async def test_verified_preview(self):
        args=dict(recipient="alice",clan=[self.a,self.b],guests=[self.g])
        result=preview_manual(self.draft,self.entry,self.quote,**args,party_evidence_verified=True)
        self.assertEqual(result["awards"],{1:100,2:100})
        self.assertEqual(preview_manual(self.draft,self.entry,self.quote,**args)["status"],"needs_review")
        ffa=preview_manual(self.draft,self.entry,self.quote,**args,distribution="ffa",party_evidence_verified=True)
        self.assertEqual(ffa["awards"],result["awards"])
        self.assertTrue(ffa["ffa_proof_required"])
        verified_ffa=preview_manual(self.draft,self.entry,self.quote,**args,distribution="ffa",party_evidence_verified=True,ffa_evidence_verified=True)
        self.assertEqual(verified_ffa,result)
        with self.assertRaises(ValueError):
            preview_manual(self.draft,CatalogueEntry(999,"fixture"),self.quote,**args)
        self.assertIn("100 CP",preview_embed(self.draft,team_size=3,member_count=2,allocation=result).fields[-1].value)
    async def test_personal_guidance(self):
        draft=DropDraft(1,self.catalogue.resolve("reward:radiant oathplate"),99)
        view=ManualDraftView(draft)
        self.assertEqual(len(view.children),1)
        self.assertEqual(view.children[0].kind,"radiant")
        self.assertIn("200 CP",preview_embed(draft,team_size=1,member_count=1).fields[-1].value)
        with self.assertRaises(ValueError):
            preview_manual(draft,self.entry,self.quote,recipient="alice",clan=[self.a])
