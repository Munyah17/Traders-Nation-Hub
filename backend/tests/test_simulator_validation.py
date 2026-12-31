import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

import backend.app.db as db
from backend.app.services.market_data import upsert_market_bars
from backend.app.services.scalp_training import ensure_atr_column
from backend.app.services.simulator_validation import normalize_symbol_for_storage, validate_ea_management_simulator, validation_spec_for_trip


class SimulatorValidationTests(unittest.TestCase):
    def test_symbol_normalization_preserves_case_sensitive_synthetic_names(self):
        self.assertEqual(normalize_symbol_for_storage("xauusd"), "XAUUSD")
        self.assertEqual(normalize_symbol_for_storage("Volatility 75 Index"), "Volatility 75 Index")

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

    def insert_bars(self, count=45):
        timestamps = pd.date_range("2024-01-01T00:00:00Z", periods=count, freq="5min", tz="UTC")
        records = []
        for index, timestamp in enumerate(timestamps):
            base = 100.0
            records.append({
                "source": "mt5", "symbol": "XAUUSD", "source_symbol": "XAUUSD", "timeframe": "M5",
                "timestamp": timestamp.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "open": base, "high": base + 0.2, "low": base - 0.2, "close": base,
                "spread_price": 0.0, "spread_points": 0.0, "point_size": 0.01,
                "spread_provenance": "observed",
            })
        return timestamps, records

    def test_realized_round_trip_is_compared_with_explicit_tolerance_report(self):
        timestamps, records = self.insert_bars()
        frame = pd.DataFrame(records)
        frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True)
        atr_frame = ensure_atr_column(frame, "atr_14")
        decision_index = 20
        entry_index = decision_index + 1
        entry = float(records[entry_index]["open"])
        atr = float(atr_frame.iloc[decision_index]["atr_14"])
        stop = entry - atr * 2.0
        target = entry + atr * 2.0
        # The exit bar must clear the target without dipping below the break-even
        # lock it would arm (~entry + 0.2). A bar containing both the trigger and
        # the improved stop is honestly ambiguous in OHLC simulation and is now
        # excluded rather than forced, so keep the whole bar above the lock.
        records[entry_index + 1].update({
            "open": entry + atr,
            "high": target + 0.1,
            "low": entry + atr,
            "close": target + 0.05,
        })
        upsert_market_bars(records)

        entry_utc = timestamps[entry_index] + pd.Timedelta(seconds=2)
        exit_utc = timestamps[entry_index + 1] + pd.Timedelta(minutes=2)
        payload = {"excursions": {"entry_time_utc": entry_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), "exit_time_utc": exit_utc.strftime("%Y-%m-%dT%H:%M:%SZ")}}
        db.execute(
            """
            INSERT INTO trade_learning_round_trips(
                account,magic,position_id,symbol,direction,volume,open_time,close_time,open_price,close_price,
                profit,closed,timeframe,executed_price,stop_price,target_price,duration_minutes,market_context,payload
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                1, 90241001, 123, "XAUUSD", "buy", 0.01,
                "2024.01.01 01:45:02", "2024.01.01 01:47:00",
                entry, target, 1.0, 1, "M5", entry, stop, target, 2.0,
                json.dumps({"entry_time_utc": payload["excursions"]["entry_time_utc"]}), json.dumps(payload),
            ),
        )
        report = validate_ea_management_simulator(symbol="XAUUSD", timeframe="M5")
        self.assertEqual(report["trips_considered"], 1)
        self.assertEqual(report["matched_trips"], 1)
        self.assertEqual(report["validation_state"], "insufficient-evidence")
        self.assertFalse(report["training_target_allowed"])
        comparison = report["sample_comparisons"][0]
        self.assertLessEqual(comparison["entry_time_error_seconds"], 2.1)
        self.assertLess(comparison["r_error"], 0.02)
        self.assertIn("insufficient matched realized/tester round trips", report["failures"][0])
        self.assertIn("decision-timeframe OHLC bars only", report["limitations"][0])

    def test_tester_strategy_mode_controls_session_flattening_and_time_exit_spec(self):
        swing = validation_spec_for_trip(
            {"payload": json.dumps({"tester_inputs": {"InpStrategyMode": "swing", "InpScalpFlattenBeforeEndMinutes": "5"}})},
            atr_value=1.0, entry_price=100.0, timeframe_minutes=15, duration_minutes=60.0,
        )
        self.assertEqual(swing.flatten_before_session_end_minutes, 0.0)
        adaptive_h1 = validation_spec_for_trip(
            {"payload": json.dumps({"tester_inputs": {"InpStrategyMode": "adaptive", "InpScalpFlattenBeforeEndMinutes": "5"}})},
            atr_value=1.0, entry_price=100.0, timeframe_minutes=60, duration_minutes=60.0,
        )
        self.assertEqual(adaptive_h1.flatten_before_session_end_minutes, 0.0)
        self.assertEqual(adaptive_h1.max_bars, 2)
        micro = validation_spec_for_trip(
            {"payload": json.dumps({"tester_inputs": {"InpStrategyMode": "micro-scalp", "InpMicroScalpMaxHoldMinutes": "45", "InpMaxPositionHoldHours": "4320"}})},
            atr_value=1.0, entry_price=100.0, timeframe_minutes=15, duration_minutes=60.0,
        )
        self.assertEqual(micro.max_holding_minutes, 45.0)
        self.assertEqual(micro.max_bars, 4)


    def test_missing_bars_are_counted_as_skips_not_matches(self):
        db.execute(
            """
            INSERT INTO trade_learning_round_trips(
                account,magic,position_id,symbol,direction,open_time,close_time,closed,timeframe,payload
            ) VALUES(?,?,?,?,?,?,?,?,?,?)
            """,
            (1, 90241001, 456, "XAUUSD", "buy", "2024.01.01 01:45:00", "2024.01.01 02:00:00", 1, "M5", "{}"),
        )
        report = validate_ea_management_simulator(symbol="XAUUSD", timeframe="M5")
        self.assertEqual(report["matched_trips"], 0)
        self.assertEqual(report["skipped_trips"], 1)
        self.assertIn("no stored mt5 bars", report["skip_reasons"])


if __name__ == "__main__":
    unittest.main()
