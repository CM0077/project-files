import csv, json, tempfile, unittest
from datetime import date, timedelta
from pathlib import Path
import learning_report as lr

class LearnerTests(unittest.TestCase):
    def test_small_sample_cannot_recommend(self):
        d=date(2026,1,2)
        self.assertEqual(lr.evaluate([lr.Example(d,d,99,100,True)],1,d,30)["status"],
                         "Collecting evidence")
    def test_walk_forward_can_find_repeated_improvement(self):
        d=date(2026,1,2)
        samples=[lr.Example(day,day,score,gross,gross>0)
                 for i in range(45) for day in [d+timedelta(days=i)]
                 for score,gross in [(15,-125),(30,-125),(80,180),(95,200)]]
        r=lr.evaluate(samples,len(samples),date(2026,12,31),30)
        self.assertEqual(r["status"],"Candidate for paper testing")
        self.assertGreater(r["filtered"]["day_bp"],r["base"]["day_bp"])
        self.assertTrue(all(f["training_matured"]<f["start"] for f in r["folds"]))
    def test_delayed_labels_do_not_leak(self):
        d=date(2026,1,1)
        samples=[lr.Example(day,day+timedelta(days=10),score,gross,gross>0)
                 for i in range(40) for day in [d+timedelta(days=i)]
                 for score,gross in [(10,-120),(20,-120),(90,180),(99,180)]]
        r=lr.walk(samples,d+timedelta(days=60),30)
        self.assertTrue(r["folds"])
        self.assertGreaterEqual(r["folds"][0]["start"],d+timedelta(days=30))
        self.assertTrue(all(f["training_matured"]<f["start"] for f in r["folds"]))
    def test_delivery_maturity_and_scanner_shapes(self):
        d=date(2026,1,1)
        with tempfile.TemporaryDirectory() as f:
            root=Path(f)
            (root/"reports").mkdir()
            (root/"reports/outcomes_2026-01-01.json").write_text(json.dumps([
                {"sym":"ONE","score":90,"result":"Stop hit","status":"resolved","entry":100,"stop":99,"t1":102},
                {"sym":"TWO","score":87,"result":"Missing candles","status":"missing"},
            ]))
            (root/"delivery_signal_history.csv").write_text("session,symbol,score\n2026-01-01,ONE,92\n")
            (root/"delivery_outcomes.json").write_text(json.dumps([
                {"sym":"ONE","session":"2026-01-01","last_session":"2026-01-05","status":"resolved",
                 "result":"Target 1 then stop","entry":100,"stop":95,"target1":110,
                 "price_hit":{"maturity_session":"2026-01-29"}}
            ]))
            rows,n=lr.load(root,"intraday",d)
            self.assertEqual((len(rows),n),(1,2))
            self.assertAlmostEqual(rows[0].gross_bp,-100)
            self.assertEqual(lr.load(root,"delivery",date(2026,1,10)),([],1))
            rows,n=lr.load(root,"delivery",date(2026,1,30))
            self.assertEqual(rows[0].known,date(2026,1,29))
            self.assertAlmostEqual(rows[0].gross_bp,1000)
    def test_bad_score_or_stale_close_excluded(self):
        d=date(2026,1,1)
        row={"entry":100,"stop":99,"t1":102,"result":"Open","status":"neither",
             "missing_candles":0,"p330":{"kind":"ok","price":101.0,"asof":"15:20"}}
        self.assertIsNone(lr.example(row,"intraday",d,45,d))
        row["p330"]["asof"]=""
        self.assertIsNone(lr.example(row,"intraday",d,float("nan"),d))
        self.assertAlmostEqual(lr.example(row,"intraday",d,45,d).gross_bp,100)
    def test_losing_later_blocks_block_paper_recommendation(self):
        d=date(2026,1,1)
        x=[lr.Example(day,day,s,g,g>0) for i in range(40)
           for day in [d+timedelta(days=i)] for s,g in
           ([(10,-160),(20,-160),(91,160),(99,160)] if i<20 else [(10,160),(20,160),(91,-160),(99,-160)])]
        r=lr.evaluate(x,len(x),d+timedelta(days=40),30)
        self.assertNotEqual(r["status"],"Candidate for paper testing")

if __name__=="__main__":
    unittest.main()
