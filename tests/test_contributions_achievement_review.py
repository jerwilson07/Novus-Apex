import tempfile
import unittest
from datetime import datetime,timezone
from pathlib import Path
from contributions_achievement_review import achievement_key,preview_proposal,existing_reward
from contributions_policy import VerifiedIdentity
from contributions_review_ledger import ReviewLedger

class AchievementReviewTests(unittest.TestCase):
    def setUp(self):
        self.identity=VerifiedIdentity(123,42,True)
    def test_stable_identity_and_alias(self):
        key=achievement_key(123,"Radiant Oathplate")
        self.assertEqual(key,achievement_key(123,"Purifying Sigil"))
        self.assertNotEqual(key,achievement_key(124,"Radiant Oathplate"))
        self.assertNotEqual(achievement_key(123,"master ca"),achievement_key(123,"grandmaster ca"))
        with self.assertRaises(ValueError):
            achievement_key(123,"pvm pet")
    def test_source_and_historical_policy(self):
        for source in ("runeprofile","manual_review","dink"):
            p=preview_proposal(self.identity,"Radiant Oathplate",source=source,
                verified_evidence=True,historical=True,evidence_ref="fixture-proof")
            self.assertEqual(p["points"],200)
            self.assertEqual(p["event_key"],"achievement:123:radiant-oathplate")
        p=preview_proposal(self.identity,"Radiant Oathplate",source="dink",
            verified_evidence=False,historical=False,evidence_ref="fixture-proof")
        self.assertEqual(p["points"],0)
        p=preview_proposal(self.identity,"Twisted ancestral kit",source="manual_review",
            verified_evidence=True,historical=True,evidence_ref="fixture-proof")
        self.assertEqual(p["status"],"historical_excluded")
    def test_ledger_unique_key_and_draft_cannot_award(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger=ReviewLedger(Path(tmp)/"fixture.sqlite3")
            p=preview_proposal(self.identity,"Radiant Oathplate",source="manual_review",
                verified_evidence=True,historical=True,evidence_ref="fixture-proof")
            now=datetime.now(timezone.utc)
            key=p["event_key"]
            self.assertEqual(ledger.submit(key,123,p["category"],now,{123:p["points"]},
                p["policy_version"],p["evidence_ref"]),"pending")
            self.assertEqual(existing_reward(ledger,self.identity,"Purifying Sigil")["state"],"pending")
            with self.assertRaises(ValueError):
                ledger.submit(key,123,p["category"],now,{123:p["points"]},p["policy_version"],"another-source-proof")
            with self.assertRaises(ValueError):
                ledger.decide(key,"fixture-approval",456,"approve",1,staff_ids={456},
                    active_recipient_ids={123},approved_policy_versions={p["policy_version"]})
            with ledger.transaction() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)

    def test_manual_radiant_proof_stages_without_awarding_or_duplicate(self):
        from contributions_achievement_review import stage_manual_proof
        with tempfile.TemporaryDirectory() as tmp:
            ledger=ReviewLedger(Path(tmp)/"fixture.sqlite3")
            now=datetime.now(timezone.utc)
            kwargs=dict(attestor_id=456,staff_ids={456},archived_evidence_ref="achievement-proof:fixture",
                        proof_kind="radiant_armour",historical=True,observed_at=now)
            with self.assertRaises(ValueError):
                stage_manual_proof(ledger,self.identity,"radiant oathplate",**{**kwargs,"proof_kind":"single_sigil"})
            with self.assertRaises(PermissionError):
                stage_manual_proof(ledger,self.identity,"radiant oathplate",**{**kwargs,"attestor_id":123,"staff_ids":{123}})
            p=stage_manual_proof(ledger,self.identity,"radiant oathplate",**kwargs)
            self.assertEqual((p["status"],p["points"],p["newly_earned"]),("review_staged",200,False))
            p2=stage_manual_proof(ledger,self.identity,"purifying sigil",**{**kwargs,"proof_kind":"all_five_sigils"})
            self.assertEqual((p2["status"],p2["points"]),("existing_review",0))
            with ledger.transaction() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_submissions").fetchone()[0],1)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_unlock_acquisitions").fetchone()[0],0)
    def test_new_unlock_requires_verified_active_program_date(self):
        from datetime import timedelta
        from contributions_achievement_review import stage_manual_proof
        with tempfile.TemporaryDirectory() as tmp:
            ledger=ReviewLedger(Path(tmp)/"fixture.sqlite3")
            now=datetime.now(timezone.utc)
            start=now-timedelta(days=2)
            kwargs=dict(attestor_id=456,staff_ids={456},archived_evidence_ref="achievement-proof:fixture",
                        proof_kind="radiant_armour",historical=False,observed_at=now,program_started_at=start)
            with self.assertRaises(ValueError):
                stage_manual_proof(ledger,self.identity,"radiant oathplate",**kwargs)
            with self.assertRaises(ValueError):
                stage_manual_proof(ledger,self.identity,"radiant oathplate",**kwargs,acquired_at=start-timedelta(days=1))
            p=stage_manual_proof(ledger,self.identity,"radiant oathplate",**kwargs,acquired_at=start)
            self.assertTrue(p["newly_earned"])
            with ledger.transaction() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_unlock_acquisitions").fetchone()[0],1)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM reviewed_points").fetchone()[0],0)
