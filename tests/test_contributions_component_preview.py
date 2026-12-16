import unittest
from contributions_component_preview import *
from contributions_valuation import Quote

def q(item,gp):
    return Quote(item,gp,100,100)

class ComponentPreviewTests(unittest.TestCase):
    def test_each_vestige_uses_its_own_ring_minus_five_million(self):
        self.assertEqual(VESTIGES,{28285:28307,28281:28313,28279:28316,28283:28310})
        for vestige,ring in VESTIGES.items():
            self.assertEqual(component_value(vestige,{ring:q(ring,120_000_000)}),115_000_000)
            self.assertEqual(component_value(vestige,{ring:q(ring,20_000_000)}),50_000_000)
            self.assertIsNone(component_value(vestige,{ring:q(AXE_ID,120_000_000)}))
    def test_each_axe_piece_has_seventy_five_million_floor(self):
        for item in AXE_COMPONENTS:
            self.assertEqual(component_value(item,{AXE_ID:q(AXE_ID,200_000_000)}),75_000_000)
            self.assertEqual(component_value(item,{AXE_ID:q(AXE_ID,300_000_000)}),75_000_000)
            self.assertEqual(component_value(item,{AXE_ID:q(AXE_ID,400_000_000)}),100_000_000)
            self.assertIsNone(component_value(item,{}))
    def test_cloth_upgrade_difference_with_floor(self):
        self.assertEqual(component_value(CLOTH_ID,{GAUNTLETS_ID:q(GAUNTLETS_ID,60_000_000),BRACELET_ID:q(BRACELET_ID,20_000_000)}),50_000_000)
        self.assertEqual(component_value(CLOTH_ID,{GAUNTLETS_ID:q(GAUNTLETS_ID,90_000_000),BRACELET_ID:q(BRACELET_ID,20_000_000)}),70_000_000)
        self.assertIsNone(component_value(CLOTH_ID,{GAUNTLETS_ID:q(GAUNTLETS_ID,90_000_000)}))
    def test_unknown_component_not_scored(self):
        self.assertIsNone(component_value(999,{}))
