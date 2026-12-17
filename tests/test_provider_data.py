import unittest
from unittest.mock import patch
import provider_data
from datetime import date
from urllib.request import Request
from provider_data import Client, FeedError, NoRedirect, equity_map, parse


def reply(*rows):
    return {"status": "success", "data": {"candles": list(rows)}}


class UpstoxTests(unittest.TestCase):
    def test_ohlcv_sorted_normalized_and_invalid_excluded(self):
        rows = parse(reply(["2026-12-16T09:20:00+05:30", 8, 11, 7, 10, 2, 0],
                           ["2026-12-16T09:15:00+05:30", 8, 9, 7, 9, 2, 0],
                           ["2026-12-16T09:25:00+05:30", 8, 3, 7, 10, 2, 0],
                           ["2026-12-16T09:30:00", 8, 11, 7, 10, 2, 0]))
        self.assertEqual([r[0].isoformat() for r in rows],
                         ["2026-12-16T03:45:00+00:00", "2026-12-16T03:50:00+00:00"])
        self.assertEqual(rows[0][1:], (8,9,7,9,2))

    def test_conflicting_duplicate_excluded(self):
        stamp = "2026-12-16T09:20:00+05:30"
        self.assertEqual(parse(reply([stamp,8,11,7,10,2],[stamp,8,11,7,9,2])), [])

    def test_error_envelope_not_empty_success(self):
        with self.assertRaises(FeedError):
            parse({"status": "error"})
        self.assertEqual(parse(reply()), [])

    def test_instrument_mapping_excludes_non_equities_and_ambiguity(self):
        def row(symbol,key,segment="NSE_EQ",instrument_type="EQ"):
            return dict(trading_symbol=symbol, segment=segment, instrument_type=instrument_type, instrument_key=key)
        self.assertEqual(equity_map([row("A","NSE_EQ|INE002A01018"),row("A","NSE_EQ|INE009A01021"),
                                     row("B","NSE_EQ|INE467B01029"),row("C","NSE_EQ|INE009A01021",instrument_type="ETF"),
                                     row("X","NSE_EQ|INE009A01021","BSE_EQ")]),
                         {"B":"NSE_EQ|INE467B01029"})

    def test_endpoint_shapes_and_no_token_on_public_master(self):
        calls = []
        def reader(url, token=None):
            calls.append((url,token))
            return [] if url.endswith(".gz") else reply()
        client = Client("synthetic_" + "a"*30, reader)
        client.instruments()
        client.check_token()
        client.candles("NSE_EQ|INE002A01018","days",1,date(2026,12,1),date(2026,12,15))
        self.assertIsNone(calls[0][1])
        self.assertTrue(calls[1][0].endswith("/intraday/NSE_INDEX%7CNifty%2050/minutes/5"))
        self.assertTrue(calls[2][0].endswith("/NSE_EQ%7CINE002A01018/days/1/2026-12-15/2026-12-01"))
        self.assertEqual(calls[2][1], "synthetic_"+"a"*30)
        with self.assertRaises(ValueError):
            client.candles("NSE_EQ|../orders","days",1)
        self.assertEqual(len(calls),3)

    def test_rolling_budget_fits_six_full_slots_and_reserves_provider_margin(self):
        t=[0.0]
        def sleep(delay):
            t[0] += delay
        client=Client("synthetic_" + "a"*30, lambda *args: reply())
        with patch.object(provider_data, "monotonic", side_effect=lambda: t[0]), \
             patch.object(provider_data, "sleep", side_effect=sleep):
            for slot in range(6):
                t[0]=slot*300
                for _ in range(280):
                    client.check_token()
            self.assertEqual(len(client._recent),1680)
            for _ in range(provider_data.CANDLE_WINDOW_BUDGET-1680):
                client.check_token()
            self.assertLess(provider_data.CANDLE_WINDOW_BUDGET,2000)
            with self.assertRaisesRegex(FeedError,"rolling request budget"):
                client.check_token()
            t[0]=1800.1
            client.check_token()

    def test_limit_pauses_workers_and_resumes(self):
        t=[0.]
        hits=[]
        def reader(*args):
            hits.append(t[0])
            if len(hits)<=2:
                raise FeedError("Upstox rate limit reached.")
            return reply()
        client=Client("synthetic_"+"a"*30,reader)
        with patch.object(provider_data,"monotonic",side_effect=lambda:t[0]), patch.object(provider_data,"sleep"):
            for moment in (0,1,238,300,600):
                t[0]=moment
                with self.assertRaisesRegex(FeedError,"rate limit"):
                    client.check_token()
            self.assertEqual(hits,[0,300])
            t[0]=900
            client.check_token()
            client.completed_scan()
            self.assertEqual(client._limited_count,0)
            self.assertEqual(len(hits),3)

    def test_never_follows_auth_redirect(self):
        req = Request("https://api.upstox.com", headers={"Authorization":"dummy"})
        self.assertIsNone(NoRedirect().redirect_request(req,None,302,"",{},"https://other.invalid"))
