import unittest
from contributions_drop_valuation_registry import ValuationRegistry,VESTIGES,AXE_COMPONENTS
from contributions_drop_catalogue import ItemCatalogue
from contributions_valuation import Quote,value_entry

class RegistryTests(unittest.TestCase):
    def test_known_unique_names_only(self):
        mapping=[{"id":20997,"name":"Twisted bow"},{"id":21034,"name":"Dexterous prayer scroll"},
                 {"id":995,"name":"Coins"},{"id":123,"name":"Twisted bow (noted)"}]
        registry=ValuationRegistry(mapping)
        self.assertEqual(registry.resolve(20997).minimum_gp,0)
        self.assertEqual(registry.resolve(21034).minimum_gp,20_000_000)
        self.assertIsNone(registry.resolve(995))
        self.assertIsNone(registry.resolve(123))
        self.assertIn("arcane prayer scroll",registry.missing)
    def test_vestiges(self):
        registry=ValuationRegistry([])
        catalogue=ItemCatalogue([])
        for item_id,name,ring in VESTIGES:
            item=registry.resolve(item_id)
            self.assertEqual(catalogue.resolve(f"item:{item_id}").name,name)
            self.assertEqual(value_entry(item,Quote(ring,80_000_000,1,1)),75_000_000)
            self.assertEqual(value_entry(item,Quote(ring,30_000_000,1,1)),50_000_000)
            self.assertIsNone(value_entry(item,Quote(item_id,80_000_000,1,1)))
            self.assertIsNone(value_entry(item,None))
    def test_axe_components(self):
        registry=ValuationRegistry([])
        for item_id,name in AXE_COMPONENTS:
            entry=registry.resolve(item_id)
            self.assertEqual(value_entry(entry,Quote(28338,400_000_000,1,1)),100_000_000)
            self.assertEqual(value_entry(entry,Quote(28338,200_000_000,1,1)),75_000_000)
            self.assertIsNone(value_entry(entry,None))
