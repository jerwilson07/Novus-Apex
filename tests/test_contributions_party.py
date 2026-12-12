import unittest
from dataclasses import replace
from datetime import datetime, timezone, timedelta
from fractions import Fraction

from contributions_party import (RosterAccount, AccountLink, MembershipSnapshot,
                                 preview_allocation)

NOW = datetime(2026, 12, 12, 18, tzinfo=timezone.utc)
SNAP = MembershipSnapshot(NOW, True,
    (RosterAccount(1, "Fixture"), RosterAccount(2, "Alt"),
     RosterAccount(3, "Second"), RosterAccount(4, "Third"),
     RosterAccount(5, "Former")),
    (AccountLink(1, 101, True), AccountLink(2, 101, False),
     AccountLink(3, 102, True), AccountLink(4, 103, True),
     AccountLink(5, 104, True)), frozenset({101, 102, 103}))
EVIDENCE = {"rsn":"Fixture", "party_status":"reported",
            "party":["Fixture", "Second", "Third", "Guest", "Former"]}

class PartyTests(unittest.TestCase):
    def preview(self, evidence=EVIDENCE, total=500_000_000, snapshot=SNAP, **kw):
        return preview_allocation(evidence, total, snapshot, NOW,
                                  **({"party_verified":True} | kw))

    def test_all_accounts_in_denominator_only_active_members_credited(self):
        p = self.preview()
        self.assertEqual(p.status,"preview")
        self.assertEqual(p.party_size,5)
        self.assertEqual(p.per_account_gp,100_000_000)
        self.assertEqual({s.discord_id:s.gp for s in p.shares},
                         {101:100_000_000,102:100_000_000,103:100_000_000})
        self.assertEqual(p.uncredited_gp,200_000_000)

    def test_registered_alt_and_owner_once(self):
        p = self.preview(dict(EVIDENCE,party=["Fixture","Alt","Second"]))
        self.assertEqual(p.party_size,3)
        self.assertEqual(len(p.shares),2)
        self.assertEqual(p.uncredited_gp,Fraction(500_000_000,3))
        p = self.preview(dict(EVIDENCE,rsn="Alt",party=["Alt","Second"]))
        self.assertEqual(p.shares[0].discord_id,101)

    def test_exact_fraction_no_rounding_inflation(self):
        p = self.preview(dict(EVIDENCE,party=["Fixture","Second","Third"]),total=1)
        self.assertEqual(sum(s.gp for s in p.shares),1)
        self.assertEqual(p.uncredited_gp,0)

    def test_unverified_or_missing_party_never_defaults_to_solo(self):
        self.assertEqual(self.preview(party_verified=False).status,"party_unverified")
        self.assertEqual(self.preview(dict(EVIDENCE,party_status="unavailable")).status,"party_unverified")
        self.assertEqual(self.preview(dict(EVIDENCE,party=["Fixture","fixture"])).status,"party_conflict")
        self.assertEqual(self.preview(dict(EVIDENCE,party=["Second"])).status,"party_conflict")

    def test_stale_incomplete_and_future_membership(self):
        for seconds in (-901,1):
            self.assertEqual(self.preview(snapshot=replace(SNAP,captured_at=NOW+timedelta(seconds=seconds))).status,"membership_stale")
        self.assertEqual(self.preview(snapshot=replace(SNAP,complete=False)).status,"membership_unavailable")

    def test_unlinked_roster_not_mislabeled_guest(self):
        p = self.preview(snapshot=replace(SNAP,links=SNAP.links[:-2]))
        self.assertEqual(p.status,"membership_unresolved")
        self.assertEqual(p.shares,())

    def test_duplicate_link_and_missing_primary_fail_closed(self):
        self.assertEqual(self.preview(snapshot=replace(SNAP,links=SNAP.links+(AccountLink(1,999,False),))).status,"membership_conflict")
        p = self.preview(dict(EVIDENCE,rsn="Alt",party=["Alt","Second"]),snapshot=replace(SNAP,roster=SNAP.roster[1:]))
        self.assertEqual(p.status,"reporter_ineligible")

    def test_renamed_account_resolves_by_stable_wom_id(self):
        p = self.preview(dict(EVIDENCE,rsn="New name",party=["New name","Second"]),
            snapshot=replace(SNAP,roster=(RosterAccount(1,"New name"),)+SNAP.roster[1:]))
        self.assertEqual(p.shares[0].discord_id,101)
