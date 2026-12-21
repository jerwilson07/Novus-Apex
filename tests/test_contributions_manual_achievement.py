import tempfile
import unittest
from pathlib import Path
from contributions_manual_achievement import AchievementClaims,event_key
from contributions_evidence_archive import Screenshot
from contributions_membership import MembershipSnapshot
from contributions_policy import GUILD_ID

NOW=1800000000
PNG=Screenshot('image/png',b'\x89PNG\r\n\x1a\nfixture')
PNG2=Screenshot('image/png',b'\x89PNG\r\n\x1a\nnew fixture')

def membership(wid=1,now=NOW,trial=False):
    return MembershipSnapshot({'schema_version':2,'guild_id':GUILD_ID,'group_id':25802,
        'generated_at':now,'complete':True,'roster':[{'wom_id':wid,'rsn':'Main'}],
        'links':[{'wom_id':wid,'discord_id':10,'primary':True}],
        'active_discord_ids':[] if trial else [10],'trial_discord_ids':[10] if trial else [],
        'ineligible_wom_ids':[]},now=now)

class ClaimsTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'claims.sqlite'
        self.claims=AchievementClaims(self.path)
        self.snapshot=membership()
    def decide(self,row,**kw):
        opts=dict(reviewer=99,staff_ids={99},decision='verified',reason='',snapshot=self.snapshot,now=NOW)
        opts.update(kw)
        return self.claims.decide(row['event_key'],row['revision'],**opts)
    def test_member_duplicate_and_independent_verification(self):
        row,created=self.claims.submit(self.snapshot,10,'ancient fabric',[PNG],now=NOW)
        self.assertTrue(created);self.assertEqual(row['state'],'pending')
        duplicate,created=self.claims.submit(self.snapshot,10,'ancient fabric',[PNG2],now=NOW)
        self.assertFalse(created);self.assertEqual(duplicate,row)
        self.assertEqual(self.claims.pending(exclude=10),[])
        self.assertEqual(self.claims.pending(exclude=99),[row])
        with self.assertRaises(PermissionError): self.decide(row,reviewer=10,staff_ids={10})
        with self.assertRaises(PermissionError): self.decide(row,staff_ids=set())
        with self.assertRaises(ValueError): self.decide(row,snapshot=membership(2))
        self.assertEqual(self.claims.verified_for_migration(self.snapshot,now=NOW),[])
        verified=self.decide(row);self.assertEqual(verified['state'],'verified')
        with self.assertRaises(ValueError): self.decide(row)
        again,created=self.claims.submit(self.snapshot,10,'ancient fabric',[PNG],now=NOW)
        self.assertFalse(created);self.assertEqual(again,verified)
        restored=AchievementClaims(self.path)
        self.assertEqual(restored.verified_for_migration(self.snapshot,now=NOW)[0]['candidate_cp'],50)
        self.assertEqual(restored.verified_for_migration(membership(2),now=NOW),[])
    def test_denied_resubmit_and_immutable_archive(self):
        row,_=self.claims.submit(self.snapshot,10,'radiant oathplate',[PNG],now=NOW)
        with self.assertRaises(ValueError):self.decide(row,decision='denied')
        denied=self.decide(row,decision='denied',reason='Show completed sigil')
        self.assertEqual(denied['state'],'denied')
        with self.assertRaises(ValueError):self.claims.submit(membership(2),10,'radiant oathplate',[PNG2],now=NOW)
        new,created=self.claims.submit(self.snapshot,10,'radiant oathplate',[PNG2],now=NOW)
        self.assertTrue(created);self.assertEqual(new['revision'],2)
        self.assertEqual(self.claims.read(row['event_key'],1,row['archive_ref']),(PNG,))
        with self.assertRaises(ValueError):self.decide(row)
        self.decide(new)
        self.assertEqual(self.claims.verified_for_migration(self.snapshot,now=NOW)[0]['candidate_cp'],200)
    def test_stale_invalid_and_trial_proof(self):
        with self.assertRaises(ValueError):self.claims.submit(self.snapshot,10,'ancient fabric',[PNG],now=NOW+86400)
        with self.assertRaises(ValueError):self.claims.submit(self.snapshot,10,'unsupported',[PNG],now=NOW)
        with self.assertRaises(ValueError):self.claims.submit(self.snapshot,10,'ancient fabric',[],now=NOW)
        row,_=self.claims.submit(membership(trial=True),10,'ancient fabric',[PNG],now=NOW)
        self.assertEqual(row['event_key'],event_key(10,'ancient fabric'))
        self.assertEqual(self.claims.current(10)['ancient fabric']['state'],'pending')
        self.assertEqual(self.claims.current(10)['radiant oathplate'],None)
    def test_archive_reuse_between_achievements(self):
        self.claims.submit(self.snapshot,10,'ancient fabric',[PNG],now=NOW)
        self.claims.submit(self.snapshot,10,'radiant oathplate',[PNG],now=NOW)
        self.assertEqual(len(self.claims.pending(exclude=99)),2)

    def test_primary_change_holds_pending_and_verified_claims(self):
        row,_=self.claims.submit(self.snapshot,10,'ancient fabric',[PNG],now=NOW)
        for state in ('pending','verified'):
            with self.subTest(state=state):
                before=self.claims.current(10)['ancient fabric']
                with self.assertRaisesRegex(ValueError,'Primary changed'):
                    self.claims.submit(membership(2),10,'ancient fabric',[PNG2],now=NOW)
                self.assertEqual(self.claims.current(10)['ancient fabric'],before)
                self.assertEqual(self.claims.read(row['event_key'],1,row['archive_ref']),(PNG,))
                if state=='pending':
                    self.decide(row)
        self.assertEqual(self.claims.verified_for_migration(membership(2),now=NOW),[])


    def test_all_whitelisted_achievements_primary_only_and_canonical_keys(self):
        from contributions_manual_achievement import ACHIEVEMENTS
        from contributions_ranking_preview import load_draft
        self.assertEqual(set(ACHIEVEMENTS),set(load_draft()['transition']['retroactive_achievement_keys']))
        self.assertEqual(len(ACHIEVEMENTS),16)
        self.assertEqual(event_key(10,"dizana's quiver"),"achievement:dizanas_quiver:10")
        self.assertEqual(ACHIEVEMENTS["menaphite ornament kit"][1],50)
        self.assertEqual({key: row[1] for key, row in ACHIEVEMENTS.items()},
                         {key: load_draft()["fixed_points"][key] for key in ACHIEVEMENTS})
        for item in ACHIEVEMENTS:
            row,created=self.claims.submit(self.snapshot,10,item,[PNG],now=NOW)
            self.assertTrue(created)
            self.assertEqual(row['wom_id'],1)
            self.decide(row)
        self.assertEqual(len(self.claims.verified_for_migration(self.snapshot,now=NOW)),16)
        for item in ('pvm pet','twisted ancestral kit','metamorphic dust','holy ornament kit','sanguine ornament kit','sanguine dust'):
            with self.assertRaises(ValueError): self.claims.submit(self.snapshot,10,item,[PNG],now=NOW)
        self.assertEqual(self.claims.verified_for_migration(membership(2),now=NOW),[])

    def test_registered_clan_alt_drop_identity_does_not_change_achievement_primary(self):
        from contributions_manual_achievement import primary
        snapshot=MembershipSnapshot({'schema_version':2,'guild_id':GUILD_ID,'group_id':25802,
            'generated_at':NOW,'complete':True,'roster':[{'wom_id':1,'rsn':'Main'},{'wom_id':2,'rsn':'Alt'}],
            'links':[{'wom_id':1,'discord_id':10,'primary':True},{'wom_id':2,'discord_id':10,'primary':False}],
            'active_discord_ids':[10],'trial_discord_ids':[],'ineligible_wom_ids':[]},now=NOW)
        self.assertTrue(snapshot.identity(2,now=NOW).eligible_for_cp())
        self.assertEqual(primary(snapshot,10,NOW)[0],1)
        row,_=self.claims.submit(snapshot,10,'fang ornament kit',[PNG],now=NOW)
        self.assertEqual(row['wom_id'],1)
        self.assertFalse(self.claims.submit(snapshot,10,'fang ornament kit',[PNG2],now=NOW)[1])


    def test_private_verified_reference_collector(self):
        from contributions_manual_achievement import read_manual_migration
        pending,_=self.claims.submit(self.snapshot,10,'ancient fabric',[PNG],now=NOW)
        refs={}
        self.assertEqual(read_manual_migration(self.path,self.snapshot,now=NOW,verified_refs=refs)[10]['ancient fabric'],'pending')
        self.assertEqual(refs,{})
        verified=self.decide(pending)
        self.assertEqual(read_manual_migration(self.path,self.snapshot,now=NOW,verified_refs=refs)[10]['ancient fabric'],'verified')
        self.assertEqual(refs,{verified['event_key']:verified['archive_ref']})
        self.assertEqual(read_manual_migration(self.path,self.snapshot,now=NOW),{10:{'ancient fabric':'verified'}})
