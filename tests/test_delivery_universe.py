import unittest
from extended_review import nifty100_universe


class PublishedUniverseTests(unittest.TestCase):
    def test_bundled_constituents_keep_delivery_scope_explicit(self):
        names, source = nifty100_universe()
        self.assertEqual(len(set(names)), 100)
        self.assertIn("RELIANCE", names)
        self.assertIn("Nifty 100", source)
        self.assertIn("2026-12-14", source)
