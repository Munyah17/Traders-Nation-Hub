import tempfile
import unittest
from pathlib import Path

import backend.app.db as db
from backend.app.routers.charts import chart_bars, chart_symbols


class TempDatabaseCase(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.old_data_dir = db.DATA_DIR
        self.old_database_path = db.DATABASE_PATH
        db.DATA_DIR = Path(self.tempdir.name)
        db.DATABASE_PATH = Path(self.tempdir.name) / "test.db"
        db.init_db()
        db.execute("DELETE FROM market_bars")

    def tearDown(self):
        db.DATA_DIR = self.old_data_dir
        db.DATABASE_PATH = self.old_database_path
        self.tempdir.cleanup()


class ChartSymbolTests(TempDatabaseCase):
    def seed_bars(self):
        for index in range(5):
            db.execute(
                "INSERT INTO market_bars(source,symbol,source_symbol,timeframe,timestamp,open,high,low,close) VALUES(?,?,?,?,?,?,?,?,?)",
                ("mt5", "XAUUSD", "XAUUSD", "M15", f"2024-01-01T00:{index:02d}:00Z", 100.0, 101.0, 99.0, 100.5),
            )

    def test_symbols_reports_coverage(self):
        self.seed_bars()
        result = chart_symbols()
        xau = next(item for item in result["symbols"] if item["symbol"] == "XAUUSD")
        self.assertEqual(xau["coverage"][0]["bar_count"], 5)
        self.assertEqual(xau["coverage"][0]["timeframe"], "M15")
        self.assertNotIn("synthetic", xau)

    def test_synthetic_symbol_is_flagged(self):
        db.execute(
            "INSERT INTO market_bars(source,symbol,source_symbol,timeframe,timestamp,open,high,low,close) VALUES('mt5','Volatility 75 Index','Volatility 75 Index','M5','2024-01-01T00:00:00Z',1,2,0.5,1.5)"
        )
        result = chart_symbols()
        v75 = next(item for item in result["symbols"] if item["symbol"] == "Volatility 75 Index")
        self.assertTrue(v75["synthetic"])
        self.assertEqual(v75["provider"], "deriv")
        self.assertTrue(v75["twenty_four_seven"])

    def test_configured_bot_symbol_without_bars_is_listed(self):
        db.execute(
            "INSERT INTO bots(name,symbols,timeframe) VALUES('test-bot',?, 'M15')",
            ('["Crash 1000 Index"]',),
        )
        result = chart_symbols()
        crash = next(item for item in result["symbols"] if item["symbol"] == "Crash 1000 Index")
        self.assertEqual(crash["coverage"], [])
        self.assertTrue(crash["configured"])
        self.assertTrue(crash["synthetic"])


class ChartBarTests(TempDatabaseCase):
    def seed_bars(self):
        for index in range(10):
            db.execute(
                "INSERT INTO market_bars(source,symbol,source_symbol,timeframe,timestamp,open,high,low,close,tick_volume,spread_points,spread_price) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                ("mt5", "XAUUSD", "XAUUSD", "H1", f"2024-01-01T{index:02d}:00:00Z", 100 + index, 101 + index, 99 + index, 100.5 + index, 10, 3, 0.3),
            )

    def test_bars_return_ascending(self):
        self.seed_bars()
        result = chart_bars(symbol="XAUUSD", timeframe="H1", source="mt5", limit=5)
        self.assertEqual(len(result["bars"]), 5)
        stamps = [item["timestamp"] for item in result["bars"]]
        self.assertEqual(stamps, sorted(stamps))
        self.assertEqual(stamps[0], "2024-01-01T05:00:00Z")
        self.assertEqual(result["total_bars"], 10)
        self.assertEqual(result["bars"][-1]["spread_price"], 0.3)

    def test_before_paginates_older_bars(self):
        self.seed_bars()
        result = chart_bars(symbol="XAUUSD", timeframe="H1", source="mt5", limit=4, before="2024-01-01T05:00:00Z")
        self.assertEqual([item["timestamp"] for item in result["bars"]][-1], "2024-01-01T04:00:00Z")

    def test_invalid_timeframe_rejected(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException):
            chart_bars(symbol="XAUUSD", timeframe="X9")


class ChartLiveFeedTests(TempDatabaseCase):
    def test_live_source_rejects_synthetic(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as raised:
            chart_bars(symbol="Volatility 75 Index", timeframe="M15", source="live")
        self.assertEqual(raised.exception.status_code, 422)

    def test_live_source_fetches_and_stores(self):
        from unittest.mock import patch
        records = [
            {"source": "yahoo", "symbol": "EURUSD", "source_symbol": "EURUSD=X", "timeframe": "H1",
             "timestamp": f"2024-01-01T{index:02d}:00:00Z", "open": 1.1, "high": 1.2, "low": 1.0,
             "close": 1.15, "volume": 0.0, "tick_volume": 0.0}
            for index in range(6)
        ]
        with patch("backend.app.routers.charts.fetch_yahoo_ohlc", return_value=records):
            result = chart_bars(symbol="EURUSD", timeframe="H1", source="live", limit=4)
        self.assertTrue(result["fetched"])
        self.assertEqual(result["source"], "yahoo")
        self.assertEqual(len(result["bars"]), 4)
        self.assertEqual(result["bars"][-1]["timestamp"], "2024-01-01T05:00:00Z")
        stored = db.row("SELECT COUNT(*) AS count FROM market_bars WHERE source='yahoo' AND symbol='EURUSD'")
        self.assertEqual(stored["count"], 6)

    def test_live_source_404_when_no_feed_returns(self):
        from unittest.mock import patch
        from fastapi import HTTPException
        with patch("backend.app.routers.charts.fetch_yahoo_ohlc", side_effect=RuntimeError("no result")), \
             patch("backend.app.routers.charts.fetch_biquote_ohlc", side_effect=RuntimeError("down")):
            with self.assertRaises(HTTPException) as raised:
                chart_bars(symbol="NOTAREALPAIR", timeframe="H1", source="live")
        self.assertEqual(raised.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
