from datetime import date,time
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reportlab.platypus import Table

import pandas as pd

from workspace_engine import IST
from report import build_pdf, build_rows, peak_after_signal


class IntradayPdfSummaryTests(unittest.TestCase):
    def setUp(self):
        self.day=date(2026,12,14)
        ix=pd.date_range("2026-12-14 11:55","2026-12-14 15:25",freq="5min",tz=IST)
        self.bars=pd.DataFrame({"high":105.,"low":95.,"close":100.},index=ix)
        self.bars.loc[ix[0],"high"]=999. # Bar was already in progress before signal.
        self.bars.loc[ix[2],"high"]=123. # Peak after first fully post-signal candle.
        self.bars.loc[ix[-1],"close"]=102.
        self.end=pd.Timestamp("2026-12-14 15:30",tz=IST)

    def test_peak_excludes_pre_signal_bar_and_requires_full_window(self):
        sent=time(11,58,20)
        self.assertEqual(peak_after_signal(self.bars,self.day,sent,self.end),123.)
        self.assertIsNone(peak_after_signal(self.bars.drop(self.bars.index[8]),self.day,sent,self.end))
        self.assertIsNone(peak_after_signal(self.bars,self.day,sent,self.end-pd.Timedelta(minutes=5)))
    
    def test_fields_correct_and_judged_at_end(self):
        buys=pd.DataFrame([dict(symbol="SUNPHARMA",time_ist="2026-12-14 11:58:20",
                                entry=100.,stop=90.,target1=120.,target2=130.,score=181.432)])
        row=build_rows(buys,{"SUNPHARMA":self.bars},self.day,available_at=self.end)[0]
        self.assertEqual(row["peak"],123.)
        self.assertEqual(row["score"],181.432)
        self.assertEqual(row["p12"]["price"],100.)
        self.assertEqual(row["p330"]["price"],102.)
        self.assertAlmostEqual(row["p330"]["chg"],2.)
        with TemporaryDirectory() as root:
            pdf=Path(root)/"summary.pdf"
            with patch("report.Table", wraps=Table) as table:
                build_pdf([row],self.day,pdf)
            headers, values = table.call_args.args[0]
            self.assertEqual([p.getPlainText() for p in headers], [
                "Stock name", "Signal time", "Signal score", "Initial buy price (Rs)",
                "Highest after signal (Rs)", "3:30 PM price (Rs)",
            ])
            self.assertIn("SUNPHARMA", values[0].getPlainText())
            self.assertEqual([p.getPlainText() for p in values[1:]],
                             ["11:58:20", "181.4", "100.00", "123.00", "102.00"])
            self.assertTrue(pdf.read_bytes().startswith(b"%PDF"))

    def test_missing_final_is_not_mistaken_for_final_checkpoint(self):
        buys=pd.DataFrame([dict(symbol="TCS",time_ist="2026-12-14 12:01:00",
                                entry=100.,stop=90.,target1=120.,target2=130.)])
        incomplete=self.bars.iloc[:-1]
        row=build_rows(buys,{"TCS":incomplete},self.day,available_at=self.end)[0]
        self.assertEqual(row["p12"]["kind"],"after")
        self.assertEqual(row["p330"]["asof"],"15:25")
        self.assertIsNone(row["peak"])
        self.assertIsNone(row["score"])
        buys["score"] = float("inf")
        self.assertIsNone(build_rows(buys, {}, self.day, available_at=self.end)[0]["score"])
