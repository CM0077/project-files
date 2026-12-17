import tempfile
import unittest
from pathlib import Path
from extended_review import delivery_lookup, nse_company_names


class DeliveryLookupTests(unittest.TestCase):
    def test_includes_failed_and_missing_symbols_without_invented_scores(self):
        rows = delivery_lookup(
            ["BUYCO", "WAITCO", "NOBUY", "SMALL"],
            {"BUYCO":{"status":"BUY","data":{"score":94,"enter":100}},
             "NOBUY":{"status":"DO NOT BUY","data":{"score":60,"checklist":{"rvol":False}}}},
            {"SMALL": 4.2}, {"BUYCO":"Buy Company Limited"}, "",
        )
        by = {r["symbol"]:r for r in rows}
        self.assertEqual(by["BUYCO"]["name"],"Buy Company Limited")
        self.assertEqual(by["NOBUY"]["score"],60)
        self.assertEqual(by["WAITCO"]["status"],"WAIT")
        self.assertEqual(by["SMALL"]["status"],"DO NOT BUY")
        self.assertNotIn("score",by["WAITCO"])
        self.assertNotIn("score",by["SMALL"])

    def test_bad_scan_suppresses_buy_and_score(self):
        row = delivery_lookup(["TCS"], {"TCS":{"status":"BUY","data":{"score":98,"enter":3000}}}, {}, {}, "Market data stale.")[0]
        self.assertEqual(row["status"],"WAIT")
        self.assertEqual(row["reason"],"Market data stale.")
        self.assertNotIn("score",row)
        self.assertNotIn("enter",row)

    def test_official_nse_csv_header_and_company_names(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"EQUITY_L.csv"
            path.write_text('SYMBOL, NAME OF COMPANY, SERIES\nTCS,Tata Consultancy Services Limited,EQ\n',encoding="utf-8")
            self.assertEqual(nse_company_names(path),{"TCS":"Tata Consultancy Services Limited"})
