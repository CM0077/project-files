import unittest
from workspace_engine import rank_for_publication


class AllSignalsTests(unittest.TestCase):
    def test_publishes_every_buy_in_rank_order(self):
        records = [{"sym": "Z", "side": "BUY", "score": 12},
                   {"sym": "C", "side": "SELL", "score": 13},
                   {"sym": "A", "side": "BUY", "score": 12},
                   {"sym": "D", "side": "SELL", "score": 5},
                   {"sym": "B", "side": "BUY", "score": 4}]
        ranked = rank_for_publication(records, 2)
        self.assertEqual(["C", "A"], [r["sym"] for r in ranked["featured"]])
        self.assertEqual(["C", "A", "Z", "B"], [r["sym"] for r in ranked["published"]])
