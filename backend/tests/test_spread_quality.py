import tempfile
import unittest
from pathlib import Path

import backend.app.db as db
from backend.app.routers.training import spread_quality_report
from backend.app.services.market_data import upsert_market_bars
from backend.app.services.spread_quality import build_spread_quality_report


class SpreadQualityTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.old_data_dir = db.DATA_DIR
        self.old_database_path = db.DATABASE_PATH
        db.DATA_DIR = Path(self.tempdir.name)
        db.DATABASE_PATH = Path(self.tempdir.name) / "test.db"
        db.init_db()

    def tearDown(self):
        db.DATA_DIR = self.old_data_dir
        db.DATABASE_PATH = self.old_database_path
        self.tempdir.cleanup()

    def test_spread_provenance_coverage_and_fallback_distribution_are_reported(self):
        records = []
        rows = [
            ("2024-01-01T00:00:00Z", 20.0, 0.2, 0.01, "observed"),
            ("2024-01-01T00:05:00Z", 40.0, 0.4, 0.01, "observed"),
            ("2024-01-01T00:10:00Z", 60.0, 0.6, 0.01, "observed"),
            ("2024-01-01T00:15:00Z", 80.0, None, 0.01, "observed-points-unpriced"),
            ("2024-01-01T00:20:00Z", None, None, None, "unavailable"),
        ]
        for timestamp, points, price, point_size, provenance in rows:
            records.append({
                "source": "mt5", "symbol": "XAUUSD", "source_symbol": "XAUUSD", "timeframe": "M5",
                "timestamp": timestamp, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
                "spread_points": points, "spread_price": price, "point_size": point_size,
                "spread_provenance": provenance,
            })
        upsert_market_bars(records)

        report = build_spread_quality_report()
        self.assertEqual(report["totals"]["rows_total"], 5)
        self.assertEqual(report["totals"]["observed_rows"], 3)
        self.assertEqual(report["totals"]["observed_points_unpriced_rows"], 1)
        self.assertEqual(report["totals"]["unavailable_rows"], 1)
        self.assertAlmostEqual(report["totals"]["observed_coverage"], 0.6)
        item = report["series"][0]
        self.assertEqual(item["provenance_counts"]["observed"], 3)
        self.assertAlmostEqual(item["spread_price"]["median"], 0.4)
        self.assertAlmostEqual(item["recommended_fallback_spread_price"], 0.6)
        self.assertAlmostEqual(item["stress_spread_price"], 0.6)
        self.assertEqual(item["point_size"], 0.01)
        self.assertFalse(report["execution_observations"]["available"])
        self.assertTrue(any("aggregated bar value" in limitation for limitation in report["limitations"]))

        api_report = spread_quality_report()
        self.assertEqual(api_report["totals"]["rows_total"], 5)

        upsert_market_bars([{
            "source": "yahoo", "symbol": "XAUUSD", "source_symbol": "XAUUSD=X", "timeframe": "M15",
            "timestamp": "2024-01-01T00:00:00Z", "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
        }])
        public_report = build_spread_quality_report()
        self.assertTrue(any("Do not use yahoo" in action and "public feed has no broker spread field" in action for action in public_report["recommended_actions"]))
        self.assertFalse(any("Repopulate yahoo" in action for action in public_report["recommended_actions"]))


if __name__ == "__main__":
    unittest.main()
