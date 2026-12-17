import sys, unittest
from datetime import date,datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import context_review as m
import learning_report as l

def official(day, replacement=None):
    stocks={f"TEST{i}":{"pct":i/2-10,"turnover_inr":100_000_001+i,"isin":"INE123456789"} for i in range(60)}
    stocks["ETF"]={"pct":30,"turnover_inr":2e9,"isin":"INF123456789"}
    stocks["ILLIQ"]={"pct":90,"turnover_inr":100,"isin":"INE123456789"}
    return {"stocks":stocks,"available_at":datetime.combine(day+timedelta(days=1),datetime.min.time(),m.IST)}

class MarketTests(unittest.TestCase):
    def setUp(self):
        self.d=date(2026,12,15)
        self.r=l.Example(self.d,self.d,98,120,True,"TEST55")
    def test_liquidity_and_fund_filter(self):
        stats=m.daily_stats(official(self.d))
        self.assertEqual(len(stats["rows"]),60)
        self.assertEqual(stats["gainers"][0],"TEST59")
        self.assertNotIn("ETF",stats["rows"])
    def test_no_same_day_or_late_prior(self):
        before=self.d-timedelta(days=1)
        e=m.rate_events()
        same=official(self.d); s=m.daily_stats(same)
        self.assertIsNone(m._feature(self.r,{self.d:(datetime(2026,12,15,8,tzinfo=m.IST),s)},e))
        self.assertIsNone(m._feature(self.r,{before:(datetime(2026,12,15,10,tzinfo=m.IST),s)},e))
        f=m._feature(self.r,{before:(datetime(2026,12,15,8,tzinfo=m.IST),s)},e)
        self.assertTrue(f["prev_top_gainer"])
    def test_prior_eligible_rate_only(self):
        d=date(2026,12,16)
        e=m.rate_events()
        past={self.d:(datetime(2026,12,16,0,tzinfo=m.IST),m.daily_stats(official(self.d)))}
        future=l.Example(d,d,99,200,True,"TEST55")
        self.assertIsNone(m._feature(future,past,e)["recent_hike"])
        self.assertTrue(any(bank=="Fed" and bp==25 for _,bank,bp,_,_ in e["events"]))
    def test_both_modes_separate_and_small_sample(self):
        h={"intraday":([self.r],1),"delivery":([],0)}
        a=l.external_context(h,date(2026,12,16),30,loader=official)
        self.assertEqual(a["modes"]["intraday"]["context_matches"],1)
        self.assertEqual(a["modes"]["delivery"]["context_matches"],0)
        self.assertEqual(a["modes"]["intraday"]["status"],"Collecting evidence")
        self.assertEqual(a["modes"]["intraday"]["measured_leader_overlap"],1)
        with TemporaryDirectory() as tmp:
            out=Path(tmp)/"test.pdf"
            l.pdf(out,{mode:l.evaluate(rows,total,date(2026,12,16),30) for mode,(rows,total) in h.items()},date(2026,12,16),30,a)
            self.assertTrue(out.read_bytes().startswith(b"%PDF"))
    def test_unavailable_does_not_become_zero_or_cutoff(self):
        a=l.external_context({"intraday":([self.r],1)},date(2026,12,16),30,loader=lambda d:None)
        r=a["modes"]["intraday"]
        self.assertEqual(a["days"],0)
        self.assertIsNone(r["net_gain_bp"])
        self.assertIsNone(r["measured_leader_overlap"])
    def test_walkforward_excludes_future_outcomes(self):
        train_start=date(2026,8,1); rows=[]; available={}
        for i in range(36):
            d=train_start+timedelta(days=i)
            available[d]=(datetime.combine(d+timedelta(days=1),datetime.min.time(),m.IST),m.daily_stats(official(d)))
            for sym in ("TEST5","TEST10","TEST55","TEST59"):
                rows.append(l.Example(d,d+timedelta(days=100),90,100,True,sym))
        r=m.study(rows,available,m.rate_events(),date(2026,12,16),30,l.choose,l.summarize)
        self.assertEqual(r["folds"],0)
if __name__=="__main__":unittest.main()
