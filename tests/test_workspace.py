import unittest
from datetime import date, time
import pandas as pd
import workspace_engine as scr
import report

class ScreenerTests(unittest.TestCase):
    def setUp(self):
        self.day = date(2026, 12, 11)
        self.df = pd.DataFrame(
            {"close": [100., 102., 103.], "low": [99., 98., 102.], "high": [101., 106., 104.]},
            index=pd.date_range("2026-12-11 15:15", periods=3, freq="5min", tz=scr.IST))
    def test_session_settings(self):
        self.assertEqual(scr.FIRST_ENTRY, time(9,20))
        self.assertEqual(scr.FIRST_SIGNAL, time(9,20))
        self.assertEqual(scr.SESSION_END, time(15,30))
        self.assertEqual(report.FINAL_CHECK, scr.SESSION_END)
    def test_completed_candle(self):
        self.assertEqual(scr.price_at(self.df, self.day, time(15,25))[0], 102.)
        self.assertEqual(scr.price_at(self.df, self.day, time(15,30))[0], 103.)
    def test_missing_data(self):
        self.assertIsNone(scr.price_at(None, self.day, time(15,30)))
    def test_stop_before_target(self):
        self.assertEqual(scr.signal_outcome(self.df, self.day, "15:20", 99., 104., 105., time(15,30)), "Stop hit")
    def test_pdf_generation(self):
        import tempfile
        from pathlib import Path
        buys = pd.DataFrame([{"symbol":"TEST", "time_ist":"2026-12-11 09:35", "entry":100., "stop":98., "target1":104., "target2":106.}])
        rows = report.build_rows(buys, {"TEST":self.df}, self.day)
        self.assertEqual(rows[0]["p330"]["price"], 103.)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.pdf"
            report.build_pdf(rows, self.day, path)
            self.assertTrue(path.read_bytes().startswith(b"%PDF"))

if __name__ == "__main__":
    unittest.main()
