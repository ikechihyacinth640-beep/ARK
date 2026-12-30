"""Deterministic tests for ARK's public market data module."""
import contextlib
import datetime as dt
import io
import json
import os
import unittest
from unittest.mock import patch, Mock

import market


class MarketTests(unittest.TestCase):
    def setUp(self):
        market._td_requests.clear()
        market._kraken_last = None

    def test_keyless_kraken_crypto(self):
        now = dt.datetime.now(dt.timezone.utc).timestamp()
        sample = {"error": [], "result": {"XXBTZUSD": [
            ["118000.10", "0.2", now - 30, "b", "l", ""],
            ["118010.77", "0.1", now - 2, "s", "l", ""],
        ], "last": "123"}}
        with patch.dict(os.environ, {}, clear=True), patch("market._request_json", return_value=sample) as req:
            result = market.get_quote("crypto", "btc/usd")
        self.assertEqual(result["provider"], "kraken")
        self.assertEqual(result["price"], "118010.77")
        self.assertEqual(result["symbol"], "BTC/USD")
        self.assertEqual(result["as_of_kind"], "trade_time")
        self.assertEqual(result["data_kind"], "exchange_last_trade_snapshot")
        self.assertEqual(result["freshness"], "recent_observation")
        self.assertIn("pair=XBTUSD", req.call_args.args[0])
        self.assertNotIn("private", req.call_args.args[0])

    def test_kraken_invalid_pair(self):
        with patch("market._request_json", return_value={"error": ["EQuery:Unknown asset pair"]}):
            with self.assertRaisesRegex(market.MarketError, "rejected"):
                market.get_quote("crypto", "BOGUS/USD")

    def test_keyless_fx_reference_is_never_live(self):
        d = {"date": "2026-12-29", "base": "USD", "quote": "NGN", "rate": 1452.65}
        with patch.dict(os.environ, {}, clear=True), patch("market._request_json", return_value=d) as req:
            q = market.get_quote("forex", "USD/NGN")
        self.assertEqual(q["provider"], "frankfurter")
        self.assertEqual(q["as_of_kind"], "reference_date")
        self.assertEqual(q["as_of"], "2026-12-29")
        self.assertEqual(q["freshness"], "reference_rate_not_live")
        self.assertIsNone(q["age_seconds"])
        self.assertIn("not a live", q["note"])
        self.assertEqual(req.call_args.args[0], "https://api.frankfurter.dev/v2/rate/usd/ngn")

    def test_nigerian_cbn_reference(self):
        d = {"date": "2026-12-29", "base": "USD", "quote": "NGN", "rate": "1452.65"}
        with patch("market._request_json", return_value=d) as req:
            q = market.get_quote("forex", "USD/NGN", "frankfurter-cbn")
        self.assertIn("/v2/providers/cbn/rate/usd/ngn", req.call_args.args[0])
        self.assertEqual(q["data_kind"], "official_provider_reference_rate")

    def test_stock_requires_key(self):
        with patch.dict(os.environ, {}, clear=True), patch("market._request_json") as req:
            with self.assertRaisesRegex(market.MarketError, "private free Twelve Data key"):
                market.get_quote("stock", "AAPL")
            req.assert_not_called()

    def test_twelve_quote_passes_key_in_header_only_and_marks_closed(self):
        sample = {
            "symbol": "AAPL", "close": "200.55", "currency": "USD",
            "exchange": "NASDAQ", "timestamp": 1700000000, "last_quote_at": 1700000080,
            "is_market_open": False,
        }
        with patch.dict(os.environ, {market.TWELVE_KEY: "secret-test-key"}, clear=True),                 patch("market._request_json", return_value=sample) as req:
            q = market.get_quote("stock", "AAPL")
        self.assertNotIn("secret-test-key", req.call_args.args[0])
        self.assertEqual(req.call_args.kwargs["headers"]["Authorization"], "apikey secret-test-key")
        self.assertNotIn("secret-test-key", json.dumps(q))
        self.assertEqual(q["freshness"], "market_closed_last_available")
        self.assertFalse(q["market_open"])
        self.assertEqual(q["as_of_kind"], "provider_last_minute_candle")
        self.assertNotEqual(q["as_of"], q["bar_open_at"])
        self.assertIn("5%", q["note"])

    def test_no_fake_timestamp_for_opening_bar_only(self):
        sample = {"symbol": "EUR/USD", "close": "1.25", "timestamp": 1700000000,
                  "is_market_open": True}
        with patch.dict(os.environ, {market.TWELVE_KEY: "synthetic"}, clear=True),                 patch("market._request_json", return_value=sample):
            q = market.get_quote("forex", "EUR/USD")
        self.assertIsNone(q["as_of"])
        self.assertIsNotNone(q["bar_open_at"])
        self.assertEqual(q["freshness"], "unknown")

    def test_demo_never_live_and_no_watch(self):
        sample = {"symbol": "AAPL", "close": "148.85", "last_quote_at": 1631772000,
                  "is_market_open": True}
        with patch("market._request_json", return_value=sample):
            q = market.get_quote("stock", "AAPL", "twelvedata-demo")
        self.assertEqual(q["freshness"], "demo_not_verified_live")
        with self.assertRaisesRegex(market.MarketError, "demo"):
            list(market.watch_quotes([("stock", "AAPL", "twelvedata-demo")], cycles=1))

    def test_invalid_input_no_network(self):
        with patch("market._request_json") as req:
            for asset, symbol in [("forex", "EUR/USD?apikey=foo"), ("crypto", "BTC/BTC"),
                                  ("stock", "AAPL,TSLA"), ("option", "QQQ")]:
                with self.subTest(symbol=symbol):
                    with self.assertRaises(market.MarketError):
                        market.get_quote(asset, symbol)
            with self.assertRaises(market.MarketError):
                market.get_quote("stock", "AAPL", "kraken")
            with self.assertRaises(market.MarketError):
                market.get_quote("stock", "AAPL", timeout=float("nan"))
        req.assert_not_called()

    def test_quote_error_never_reports_provider_message(self):
        sample = {"status": "error", "code": 401, "message": "SYMBOL SECRET foo raw"}
        with patch.dict(os.environ, {market.TWELVE_KEY: "synthetic"}, clear=True),                 patch("market._request_json", return_value=sample):
            with self.assertRaises(market.MarketError) as raised:
                market.get_quote("stock", "AAPL")
        self.assertNotIn("SECRET", str(raised.exception))
        self.assertIn("401", str(raised.exception))

    def test_quote_bad_numbers(self):
        for v in ("NaN", "Infinity", "-1", "0", "1e99999999"):
            with self.subTest(v=v):
                with self.assertRaises(market.MarketError):
                    market._price(v)

    def test_quota_guard_and_watch_rate_limit(self):
        with patch.dict(os.environ, {market.TWELVE_KEY: "synthetic"}, clear=True),                 patch("market._request_json", return_value={"status": "error", "code": 429}):
            result = list(market.watch_quotes([("stock", "AAPL"), ("forex", "EUR/USD")],
                                              interval_seconds=240, cycles=3))
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0]["rate_limited"])
        # Exactly eight minute requests are allowed locally, ninth blocked.
        market._td_requests.clear()
        for _ in range(8):
            market._limit_twelve()
        with self.assertRaisesRegex(market.MarketError, "eight requests"):
            market._limit_twelve()

    def test_watch_bounds_and_output(self):
        with patch.dict(os.environ, {}, clear=True), patch("market.get_quote", return_value={"price": "3"}) as quote,                 patch("market.time.sleep") as sleep:
            rows = list(market.watch_quotes([("crypto", "BTC/USD"), ("crypto", "BTC/USD")],
                                              interval_seconds=15, cycles=2))
        self.assertEqual(len(rows), 2)
        self.assertEqual(quote.call_count, 2)
        self.assertEqual(sleep.call_count, 1)
        with self.assertRaisesRegex(market.MarketError, "polling interval"):
            list(market.watch_quotes([("crypto", "BTC/USD")], interval_seconds=1, cycles=1))

    def test_cli_json(self):
        with patch("market.get_quote", return_value={"price": "3"}), contextlib.redirect_stdout(io.StringIO()) as out:
            rc = market.main(["quote", "crypto", "BTC/USD"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["price"], "3")

    def test_cli_error_status(self):
        with patch.dict(os.environ, {}, clear=True), contextlib.redirect_stderr(io.StringIO()) as err:
            rc = market.main(["quote", "stock", "AAPL"])
        self.assertEqual(rc, 1)
        self.assertIn("private free Twelve Data key", err.getvalue())


if __name__ == "__main__":
    unittest.main()
