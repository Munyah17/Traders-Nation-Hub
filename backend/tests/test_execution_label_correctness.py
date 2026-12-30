import hashlib
import json
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import joblib
import numpy as np
import pandas as pd
from fastapi import HTTPException
from sklearn.ensemble import HistGradientBoostingClassifier

import backend.app.db as db
from backend.app.routers.bots import delete_bot
from backend.app.routers.training import training_model_registry
from backend.app.services.market_data import upsert_market_bars, upsert_market_bars_detailed
from backend.app.services.model_governance import build_dataset_manifest, register_model_artifact, register_training_dataset, review_model_artifact
from backend.app.services.mt5_bars import parse_export_file
from backend.app.services.scalp_shadow import artifact_label_version, evaluate_pending_scalp_shadow, record_scalp_shadow
from backend.app.services.training_pipeline import load_bars
from backend.app.services.scalp_training import (
    CALIBRATION_METHOD_V2,
    SCALP_LABEL_V1,
    SCALP_LABEL_V2,
    DynamicBarrierSpec,
    ScalpCostModel,
    fit_timeaware_calibrator,
    probability_quality_summary,
    reprice_trades_for_cost,
    train_scalp_model_v2,
    triple_barrier_outcomes_v2,
)


class TempDatabaseCase(unittest.TestCase):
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


def scalp_cost() -> ScalpCostModel:
    return ScalpCostModel(
        spread=0.3,
        slippage_price=0.0,
        commission_per_lot=0.0,
        contract_size=100.0,
        quote_to_account_rate=1.0,
    )


def label_frame() -> pd.DataFrame:
    timestamps = pd.date_range("2024-01-01", periods=8, freq="5min", tz="UTC")
    open_values = np.array([100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 106.0, 107.0])
    frame = pd.DataFrame({
        "timestamp": timestamps,
        "open": open_values,
        "high": open_values + 1.0,
        "low": open_values - 1.0,
        "close": open_values + 0.2,
        "spread_price": [np.nan, 0.2, 0.4, 0.2, 0.2, 0.2, 0.2, 0.2],
        "atr_14": [2.0, 4.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0],
    })
    # Entry for decision bar 0 is 101. With ATR 2, target is 104 and stop 99;
    # bar index 2 touches both and must resolve conservatively as stop-first.
    frame.loc[2, "high"] = 105.0
    frame.loc[2, "low"] = 98.0
    return frame


class SpreadPersistenceTests(TempDatabaseCase):
    def test_spread_is_preserved_without_overwriting_core_bars_or_erasing_missing_values(self):
        timestamp = "2024-01-01T10:00:00Z"
        upsert_market_bars([{
            "source": "mt5", "symbol": "XAUUSD", "source_symbol": "XAUUSD", "timeframe": "M5",
            "timestamp": timestamp, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
            "volume": 0.0, "tick_volume": 10.0,
        }])
        stored = db.row("SELECT * FROM market_bars WHERE timestamp=?", (timestamp,))
        self.assertIsNone(stored["spread_points"])
        self.assertEqual(stored["spread_provenance"], "unavailable")

        upsert_market_bars([{
            "source": "mt5", "symbol": "XAUUSD", "source_symbol": "XAUUSD", "timeframe": "M5",
            "timestamp": timestamp, "open": 999.0, "high": 999.0, "low": 999.0, "close": 999.0,
            "volume": 0.0, "tick_volume": 10.0,
            "spread_points": 20.0, "spread_price": 0.2, "point_size": 0.01, "spread_provenance": "observed",
        }])
        stored = db.row("SELECT * FROM market_bars WHERE timestamp=?", (timestamp,))
        self.assertAlmostEqual(stored["open"], 100.0)
        self.assertAlmostEqual(stored["close"], 100.5)
        self.assertAlmostEqual(stored["spread_points"], 20.0)
        self.assertAlmostEqual(stored["spread_price"], 0.2)
        self.assertAlmostEqual(stored["point_size"], 0.01)
        self.assertEqual(stored["spread_provenance"], "observed")

        upsert_market_bars([{
            "source": "mt5", "symbol": "XAUUSD", "source_symbol": "XAUUSD", "timeframe": "M5",
            "timestamp": timestamp, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
        }])
        stored = db.row("SELECT * FROM market_bars WHERE timestamp=?", (timestamp,))
        self.assertAlmostEqual(stored["spread_points"], 20.0)
        self.assertAlmostEqual(stored["spread_price"], 0.2)
        self.assertEqual(stored["spread_provenance"], "observed")

    def test_broker_export_spread_price_and_legacy_unpriced_points_have_explicit_provenance(self):
        export_path = Path(self.tempdir.name) / "MoneyMore_bars_test.csv"
        export_path.write_text(
            "symbol,timeframe,time_server,time_utc_estimate,open,high,low,close,volume,tick_volume,spread,point,digits,server_gmt_offset_seconds\n"
            "XAUUSD,M5,2024.01.01 12:00,,100.0,101.0,99.0,100.5,0,10,20,0.01,2,7200\n",
            encoding="utf-8",
        )
        result = parse_export_file(export_path)
        self.assertEqual(result["rows_parsed"], 1)
        stored = db.row("SELECT * FROM market_bars WHERE timestamp='2024-01-01T10:00:00Z'")
        self.assertAlmostEqual(stored["spread_points"], 20.0)
        self.assertAlmostEqual(stored["spread_price"], 0.2)
        self.assertAlmostEqual(stored["point_size"], 0.01)
        self.assertEqual(stored["spread_provenance"], "observed")

        legacy_path = Path(self.tempdir.name) / "MoneyMore_bars_legacy.csv"
        legacy_path.write_text(
            "symbol,timeframe,time_server,time_utc_estimate,open,high,low,close,volume,tick_volume,spread,server_gmt_offset_seconds\n"
            "XAUUSD,M5,2024.01.01 12:05,,100.0,101.0,99.0,100.5,0,10,20,7200\n",
            encoding="utf-8",
        )
        parse_export_file(legacy_path)
        legacy = db.row("SELECT * FROM market_bars WHERE timestamp='2024-01-01T10:05:00Z'")
        self.assertAlmostEqual(legacy["spread_points"], 20.0)
        self.assertIsNone(legacy["spread_price"])
        self.assertEqual(legacy["spread_provenance"], "observed-points-unpriced")

    def test_case_sensitive_synthetic_symbol_names_are_not_uppercased(self):
        upsert_market_bars([{
            "source": "mt5", "symbol": "Volatility 75 Index", "source_symbol": "Volatility 75 Index", "timeframe": "m5",
            "timestamp": "2024-01-01T10:00:00Z", "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
        }])
        stored = db.row("SELECT * FROM market_bars WHERE timestamp='2024-01-01T10:00:00Z'")
        self.assertEqual(stored["symbol"], "Volatility 75 Index")
        self.assertEqual(stored["timeframe"], "M5")

    def test_training_loader_finds_case_sensitive_mt5_symbol_without_uppercasing_it(self):
        records = []
        stamps = pd.date_range("2024-01-01T00:00:00Z", periods=110, freq="5min", tz="UTC")
        for index, stamp in enumerate(stamps):
            close = 100.0 + index * 0.01
            records.append({
                "source": "mt5", "symbol": "Volatility 75 Index", "source_symbol": "Volatility 75 Index", "timeframe": "M5",
                "timestamp": stamp.strftime("%Y-%m-%dT%H:%M:%SZ"), "open": close, "high": close + 0.2,
                "low": close - 0.2, "close": close,
            })
        upsert_market_bars(records)
        loaded = load_bars("Volatility 75 Index", "M5", "mt5")
        self.assertEqual(len(loaded), 110)

    def test_conflicting_broker_contexts_in_one_batch_are_not_silently_mixed(self):
        base = {
            "source": "mt5", "symbol": "XAUUSD", "source_symbol": "XAUUSD", "timeframe": "M5",
            "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
        }
        detail = upsert_market_bars_detailed([
            {**base, "timestamp": "2024-01-01T10:00:00Z", "broker_server": "Server-A", "server_timezone_model": "eu-dst"},
            {**base, "timestamp": "2024-01-01T10:05:00Z", "broker_server": "Server-B", "server_timezone_model": "eu-dst"},
        ])
        self.assertEqual(detail["rows_rejected"], 1)
        stored = db.rows("SELECT DISTINCT broker_server FROM market_bars WHERE symbol='XAUUSD'")
        self.assertEqual([item["broker_server"] for item in stored], ["Server-A"])

    def test_broker_context_is_preserved_and_conflicting_context_is_rejected(self):
        def record(timestamp, server="", company="", login=0, timezone_model=""):
            return {
                "source": "mt5", "symbol": "XAUUSD", "source_symbol": "XAUUSD", "timeframe": "M5",
                "timestamp": timestamp, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
                "broker_server": server, "broker_company": company, "account_login": login,
                "server_timezone_model": timezone_model, "import_batch": "test-batch",
            }

        timestamp = "2024-01-01T10:00:00Z"
        upsert_market_bars_detailed([record(timestamp)])
        first = upsert_market_bars_detailed([record(timestamp, "MetaQuotes-Demo", "MetaQuotes Ltd.", 117567197, "eu-dst")])
        self.assertEqual(first["rows_rejected"], 0)
        stored = db.row("SELECT * FROM market_bars WHERE timestamp=?", (timestamp,))
        self.assertEqual(stored["broker_server"], "MetaQuotes-Demo")
        self.assertEqual(stored["account_login"], 117567197)

        conflict = upsert_market_bars_detailed([record(timestamp, "Other-Server", "Other Broker", 222, "fixed")])
        self.assertEqual(conflict["rows_rejected"], 1)
        self.assertEqual(conflict["context_conflicts"], 1)
        stored = db.row("SELECT * FROM market_bars WHERE timestamp=?", (timestamp,))
        self.assertEqual(stored["broker_server"], "MetaQuotes-Demo")
        self.assertEqual(stored["account_login"], 117567197)

        blank = upsert_market_bars_detailed([record(timestamp)])
        self.assertEqual(blank["rows_rejected"], 0)
        stored = db.row("SELECT * FROM market_bars WHERE timestamp=?", (timestamp,))
        self.assertEqual(stored["broker_server"], "MetaQuotes-Demo")
        self.assertEqual(stored["server_timezone_model"], "eu-dst")

    def test_broker_export_context_columns_are_persisted(self):
        export_path = Path(self.tempdir.name) / "MoneyMore_bars_context.csv"
        export_path.write_text(
            "symbol,timeframe,time_server,time_utc_estimate,open,high,low,close,volume,tick_volume,spread,point,digits,server_gmt_offset_seconds,broker_server,broker_company,account_login,server_timezone_model\n"
            "XAUUSD,M5,2024.01.01 12:00,,100.0,101.0,99.0,100.5,0,10,20,0.01,2,7200,MetaQuotes-Demo,MetaQuotes Ltd.,117567197,eu-dst\n",
            encoding="utf-8",
        )
        result = parse_export_file(export_path)
        self.assertEqual(result["rows_parsed"], 1)
        self.assertEqual(result["rows_rejected_context"], 0)
        stored = db.row("SELECT * FROM market_bars WHERE timestamp='2024-01-01T10:00:00Z'")
        self.assertEqual(stored["broker_server"], "MetaQuotes-Demo")
        self.assertEqual(stored["broker_company"], "MetaQuotes Ltd.")
        self.assertEqual(stored["account_login"], 117567197)
        self.assertEqual(stored["server_timezone_model"], "eu-dst")
        self.assertEqual(stored["import_batch"], export_path.name)


class DynamicLabelTests(unittest.TestCase):
    def test_dynamic_atr_next_open_spread_cost_and_stop_first_tie(self):
        frame = label_frame()
        barriers = DynamicBarrierSpec(stop_atr_mult=1.0, target_atr_mult=1.5, max_bars=3, expected_bar_minutes=5)
        outcomes = triple_barrier_outcomes_v2(frame, 1, barriers, scalp_cost())
        self.assertEqual(outcomes.attrs["label_version"], SCALP_LABEL_V2)
        self.assertGreaterEqual(len(outcomes), 2)

        first = outcomes.iloc[0]
        self.assertEqual(first["bar_index"], 0)
        self.assertEqual(first["entry_bar_index"], 1)
        self.assertEqual(pd.Timestamp(first["entry_timestamp"]), frame["timestamp"].iloc[1])
        self.assertNotEqual(pd.Timestamp(first["entry_timestamp"]), pd.Timestamp(first["timestamp"]))
        self.assertAlmostEqual(first["entry_price"], 101.0)
        self.assertAlmostEqual(first["atr_at_decision"], 2.0)
        self.assertAlmostEqual(first["stop_distance"], 2.0)
        self.assertAlmostEqual(first["target_distance"], 3.0)
        self.assertEqual(first["hit"], "stop")
        self.assertEqual(first["bars_held"], 2)
        self.assertAlmostEqual(first["spread_price"], 0.2)
        self.assertEqual(first["spread_provenance"], "observed")
        self.assertAlmostEqual(first["gross_r"], -1.0)
        self.assertAlmostEqual(first["cost_r"], 0.1)
        self.assertAlmostEqual(first["net_r"], -1.1)

        second = outcomes.iloc[1]
        self.assertAlmostEqual(second["entry_price"], 102.0)
        self.assertAlmostEqual(second["atr_at_decision"], 4.0)
        self.assertAlmostEqual(second["stop_distance"], 4.0)
        self.assertAlmostEqual(second["target_distance"], 6.0)
        self.assertAlmostEqual(second["spread_price"], 0.4)

    def test_missing_spread_uses_explicit_configured_fallback(self):
        frame = label_frame()
        frame["spread_price"] = np.nan
        barriers = DynamicBarrierSpec(stop_atr_mult=1.0, target_atr_mult=1.5, max_bars=3, expected_bar_minutes=5)
        outcomes = triple_barrier_outcomes_v2(frame, 1, barriers, scalp_cost())
        self.assertFalse(outcomes.empty)
        self.assertTrue((outcomes["spread_provenance"] == "configured-fallback").all())
        self.assertTrue((outcomes["spread_price"] == 0.3).all())

    def test_spread_stress_repricing_uses_each_trade_observed_spread_baseline(self):
        frame = label_frame()
        barriers = DynamicBarrierSpec(stop_atr_mult=1.0, target_atr_mult=1.5, max_bars=3, expected_bar_minutes=5)
        base_cost = scalp_cost()
        trades = triple_barrier_outcomes_v2(frame, 1, barriers, base_cost).iloc[:1].copy()
        original_net = float(trades.iloc[0]["net_price"])
        stressed_cost = replace(base_cost, spread=0.6)
        stressed = reprice_trades_for_cost(trades, base_cost=base_cost, stressed_cost=stressed_cost, stop_distance=2.0)
        # The trade observed 0.2 spread, so moving to a 0.6 stress spread adds 0.4,
        # not merely the 0.3 fallback-to-stress difference.
        self.assertAlmostEqual(float(stressed.iloc[0]["net_price"]), original_net - 0.4)

        high_spread_frame = label_frame()
        high_spread_frame["spread_price"] = 0.8
        high_spread_trade = triple_barrier_outcomes_v2(high_spread_frame, 1, barriers, base_cost).iloc[:1].copy()
        high_original_net = float(high_spread_trade.iloc[0]["net_price"])
        high_stressed = reprice_trades_for_cost(high_spread_trade, base_cost=base_cost, stressed_cost=stressed_cost, stop_distance=2.0)
        # A 0.6 stress assumption must never reduce the cost of a trade that already
        # observed a worse 0.8 spread.
        self.assertAlmostEqual(float(high_stressed.iloc[0]["net_price"]), high_original_net)

    def test_session_and_weekend_gap_entries_are_skipped(self):
        base = label_frame()
        entry_gap = base.copy()
        entry_gap.loc[1, "timestamp"] = entry_gap.loc[0, "timestamp"] + pd.Timedelta(minutes=60)
        horizon_gap = base.copy()
        horizon_gap.loc[2, "timestamp"] = horizon_gap.loc[1, "timestamp"] + pd.Timedelta(minutes=120)
        barriers = DynamicBarrierSpec(stop_atr_mult=1.0, target_atr_mult=1.5, max_bars=3, expected_bar_minutes=5)

        entry_outcomes = triple_barrier_outcomes_v2(entry_gap, 1, barriers, scalp_cost())
        horizon_outcomes = triple_barrier_outcomes_v2(horizon_gap, 1, barriers, scalp_cost())
        self.assertGreaterEqual(entry_outcomes.attrs["skipped_entry_gap"], 1)
        self.assertGreaterEqual(horizon_outcomes.attrs["skipped_horizon_gap"], 1)

    def test_label_versions_are_explicitly_separate(self):
        self.assertNotEqual(SCALP_LABEL_V1, SCALP_LABEL_V2)
        self.assertEqual(artifact_label_version({}), SCALP_LABEL_V1)
        self.assertEqual(artifact_label_version({"label_version": SCALP_LABEL_V2}), SCALP_LABEL_V2)


class CalibrationCorrectnessTests(unittest.TestCase):
    def test_calibrated_model_is_not_refit_after_isotonic_calibration(self):
        rng = np.random.default_rng(7)
        x_values = rng.normal(0.0, 1.0, 300)
        X = pd.DataFrame({"x": x_values})
        y = (np.arange(300) % 2).astype(int)
        original_fit = HistGradientBoostingClassifier.fit
        fit_rows = []

        def counting_fit(model, X_fit, y_fit, sample_weight=None):
            fit_rows.append(len(X_fit))
            return original_fit(model, X_fit, y_fit, sample_weight=sample_weight)

        with patch.object(HistGradientBoostingClassifier, "fit", counting_fit):
            model, calibrator = fit_timeaware_calibrator(X, y)
        self.assertIsNotNone(calibrator)
        self.assertEqual(fit_rows, [225])
        raw = model.predict_proba(X)[:, 1]
        calibrated = calibrator.predict(raw)
        quality = probability_quality_summary(raw, calibrated)
        self.assertIn("raw", quality)
        self.assertIn("calibrated", quality)

    def test_degenerate_calibration_is_reported(self):
        raw = np.array([0.2, 0.4, 0.6, 0.8])
        collapsed = np.array([0.37357, 0.37357, 0.37357, 0.37357])
        quality = probability_quality_summary(raw, collapsed)
        self.assertTrue(quality["degenerate_calibrated"])
        healthy = probability_quality_summary(raw, raw)
        self.assertFalse(healthy["degenerate_calibrated"])

    def test_v2_walkforward_integration_reports_label_lineage_and_probability_quality(self):
        rng = np.random.default_rng(4)
        rows_count = 420
        direction = rng.choice([-1, 1], size=rows_count)
        open_values = 100 + np.cumsum(rng.normal(0, 0.5, rows_count))
        close_values = open_values + direction * 1.1 + rng.normal(0, 0.15, rows_count)
        frame = pd.DataFrame({
            "timestamp": pd.date_range("2024-01-01", periods=rows_count, freq="5min", tz="UTC"),
            "open": open_values,
            "high": np.maximum(open_values, close_values) + 0.25,
            "low": np.minimum(open_values, close_values) - 0.25,
            "close": close_values,
            "atr_14": np.full(rows_count, 1.0),
            "spread_price": np.full(rows_count, 0.01),
            "direction_lag": pd.Series(direction).shift(1).fillna(0).to_numpy(),
            "noise": rng.normal(size=rows_count),
        })
        result = train_scalp_model_v2(
            frame,
            ["direction_lag", "noise"],
            barriers=DynamicBarrierSpec(stop_atr_mult=1.0, target_atr_mult=1.5, max_bars=2, expected_bar_minutes=5),
            cost=ScalpCostModel(spread=0.03, slippage_price=0.0, commission_per_lot=0.0, contract_size=100.0),
            n_splits=2,
            min_train=200,
            test_size=80,
            min_trades_for_threshold=5,
        )
        self.assertEqual(result["label_version"], SCALP_LABEL_V2)
        self.assertEqual(result["cost_model"]["spread_provenance_counts"], {"observed": 836})
        self.assertEqual(result["data_quality"]["skipped_entry_gap"], 0)
        self.assertGreaterEqual(len(result["folds"]), 1)
        for fold in result["folds"]:
            for side in ("long", "short"):
                if "skipped" in fold.get(side, {}):
                    continue
                self.assertIn("calibration_method", fold[side])
                self.assertIn("probability_quality", fold[side])
                self.assertIn("raw", fold[side]["probability_quality"])
                self.assertIn("calibrated", fold[side]["probability_quality"])


def promotable_test_registry(artifact_path: Path) -> int:
    frame = pd.DataFrame({
        "timestamp": pd.date_range("2024-01-01T00:00:00Z", periods=30, freq="5min", tz="UTC"),
        "open": [100.0] * 30,
        "high": [100.5] * 30,
        "low": [99.5] * 30,
        "close": [100.0] * 30,
        "feature": [1.0] * 30,
    })
    manifest = build_dataset_manifest(
        kind="scalp-triple-barrier",
        frame=frame,
        feature_columns=["feature"],
        symbol="XAUUSD",
        timeframe="M5",
        source="mt5",
        horizon_bars=4,
        label_definition="test corrected scalp label",
        label_version="scalp-triple-barrier-dynamic-atr-next-open-v2",
        validation_method="test validation",
        purge_bars=4,
    )
    fingerprint = register_training_dataset(manifest)
    registry_id = register_model_artifact(
        artifact_type="scalp_shadow",
        model_path=str(artifact_path),
        symbol="XAUUSD",
        timeframe="M5",
        source="mt5",
        validation_edge=True,
        dataset_fingerprint_value=fingerprint,
        manifest={"dataset_manifest": manifest},
    )
    for index in range(5):
        prediction_id = db.execute(
            """
            INSERT INTO scalp_shadow_predictions(
                model_path,symbol,timeframe,source,bar_timestamp,probability_long,probability_short,
                raw_signal,shadow_bias,validation_edge,execution_mode,payload
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                str(artifact_path), "XAUUSD", "M5", "mt5", f"2024-01-02T00:{index:02d}:00Z",
                0.7, 0.2, "long", "long", 1, "shadow_only", "{}",
            ),
        )
        db.execute(
            """
            INSERT INTO scalp_shadow_outcomes(
                prediction_id,model_path,symbol,timeframe,source,bar_timestamp,side,outcome_role,label_version,
                hit,bars_held,gross_r,net_r,payload
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                prediction_id, str(artifact_path), "XAUUSD", "M5", "mt5", f"2024-01-02T00:{index:02d}:00Z",
                "long", "selected", "scalp-triple-barrier-dynamic-atr-next-open-v2", "target", 2, 0.2, 0.15, "{}",
            ),
        )
    return registry_id


class GovernanceLineageTests(TempDatabaseCase):
    def test_artifact_hash_source_lineage_and_read_only_registry_inspection(self):
        artifact_path = Path(self.tempdir.name) / "lineage.joblib"
        content = b"artifact-content"
        artifact_path.write_bytes(content)
        registry_id = register_model_artifact(
            artifact_type="scalp_shadow",
            model_path=str(artifact_path),
            symbol="XAUUSD",
            timeframe="M5",
            source="mt5",
            validation_edge=True,
        )
        stored = db.row("SELECT * FROM model_registry WHERE id=?", (registry_id,))
        self.assertEqual(stored["artifact_sha256"], hashlib.sha256(content).hexdigest())
        manifest = json.loads(stored["manifest"])
        self.assertEqual(manifest["artifact_sha256"], hashlib.sha256(content).hexdigest())
        self.assertIn("source_lineage", manifest)
        self.assertIn("git_commit", manifest["source_lineage"])
        self.assertIn("working_tree_clean", manifest["source_lineage"])
        self.assertIn("package_versions", manifest["source_lineage"])

        count_before_read = db.row("SELECT COUNT(*) AS count FROM model_registry")["count"]
        report = training_model_registry()
        after_count = db.row("SELECT COUNT(*) AS count FROM model_registry")["count"]
        self.assertEqual(after_count, count_before_read)
        self.assertIn("read_boundary", report)

    def test_shadow_champion_rollback_uses_explicit_lineage(self):
        registry_ids = []
        for index in (1, 2):
            artifact_path = Path(self.tempdir.name) / f"champion-{index}.joblib"
            artifact_path.write_bytes(f"artifact-{index}".encode("utf-8"))
            registry_ids.append(promotable_test_registry(artifact_path))
        first = review_model_artifact(registry_ids[0], action="promote-shadow-champion", reason="first champion")
        self.assertEqual(first["status"], "shadow_champion")
        second = review_model_artifact(registry_ids[1], action="promote-shadow-champion", reason="second champion")
        self.assertEqual(second["status"], "shadow_champion")
        self.assertEqual(second["replaced_champion_id"], registry_ids[0])

        rolled_back = review_model_artifact(registry_ids[1], action="rollback-shadow-champion", reason="rollback test")
        self.assertEqual(rolled_back["status"], "shadow_candidate")
        restored = db.row("SELECT * FROM model_registry WHERE id=?", (registry_ids[0],))
        self.assertEqual(restored["status"], "shadow_champion")
        self.assertEqual(restored["replaced_champion_id"], registry_ids[1])

    def test_shadow_champion_rollback_fails_closed_on_tampered_previous_artifact(self):
        artifact_paths = []
        registry_ids = []
        for index in (1, 2):
            artifact_path = Path(self.tempdir.name) / f"tamper-champion-{index}.joblib"
            artifact_path.write_bytes(f"artifact-{index}".encode("utf-8"))
            artifact_paths.append(artifact_path)
            registry_ids.append(promotable_test_registry(artifact_path))
        review_model_artifact(registry_ids[0], action="promote-shadow-champion", reason="first champion")
        review_model_artifact(registry_ids[1], action="promote-shadow-champion", reason="second champion")
        artifact_paths[0].write_bytes(b"tampered-artifact")
        with self.assertRaisesRegex(ValueError, "artifact_sha256_matches_file"):
            review_model_artifact(registry_ids[1], action="rollback-shadow-champion", reason="rollback after tamper")
        current = db.row("SELECT * FROM model_registry WHERE id=?", (registry_ids[1],))
        self.assertEqual(current["status"], "shadow_champion")

    def test_ai_decision_history_blocks_bot_cascade_delete(self):
        bot_id = db.execute("INSERT INTO bots(name,symbols) VALUES('lineage-test','XAUUSD')")
        db.execute(
            "INSERT INTO ai_decisions(bot_id,symbol,timeframe,action,confidence,risk_multiplier,rationale,payload) VALUES(?,'XAUUSD','M15','hold',0.5,1.0,'test','{}')",
            (bot_id,),
        )
        with self.assertRaises(HTTPException) as raised:
            delete_bot(bot_id)
        self.assertEqual(raised.exception.status_code, 409)
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute("DELETE FROM bots WHERE id=?", (bot_id,))
        self.assertIsNotNone(db.row("SELECT id FROM ai_decisions WHERE bot_id=?", (bot_id,)))


class ShadowOutcomeEvidenceTests(TempDatabaseCase):
    def write_v2_artifact(self, artifact_path: Path) -> None:
        metadata = {
            "artifact_type": "scalp_shadow",
            "label_version": SCALP_LABEL_V2,
            "calibration_method": CALIBRATION_METHOD_V2,
            "barriers": {
                "stop_atr_mult": 1.0,
                "target_atr_mult": 1.5,
                "max_bars": 2,
                "atr_column": "atr_14",
                "entry_timing": "next_open",
                "expected_bar_minutes": 5,
            },
            "cost_model": {
                "fallback_spread": 0.3,
                "slippage_price_per_side": 0.0,
                "commission_per_lot": 0.0,
                "contract_size": 100.0,
                "quote_to_account_rate": 1.0,
            },
        }
        joblib.dump({"models": {}, "metadata": metadata}, artifact_path)

    def insert_shadow_bars(self, stamps) -> None:
        for index, stamp in enumerate(stamps):
            close = 100.0 + index * 0.1
            db.execute(
                "INSERT INTO market_bars(source,symbol,source_symbol,timeframe,timestamp,open,high,low,close) VALUES('mt5','XAUUSD','XAUUSD','M5',?,?,?,?,?)",
                (stamp.strftime("%Y-%m-%dT%H:%M:%SZ"), close - 0.05, close + 0.2, close - 0.2, close),
            )

    def record_abstain(self, artifact_path: Path, decision_stamp: str) -> None:
        record_scalp_shadow({
            "model_path": str(artifact_path),
            "symbol": "XAUUSD",
            "timeframe": "M5",
            "source": "mt5",
            "bar_timestamp": decision_stamp,
            "probability_long": 0.40,
            "probability_short": 0.35,
            "raw_probability_long": 0.43,
            "raw_probability_short": 0.31,
            "calibration_method": CALIBRATION_METHOD_V2,
            "label_version": SCALP_LABEL_V2,
            "raw_model_signal": "abstain",
            "shadow_bias": "neutral",
            "validation_edge": True,
            "execution_mode": "shadow_only",
        })

    def test_abstain_prediction_evaluates_long_and_short_as_counterfactual_not_realized(self):
        artifact_path = Path(self.tempdir.name) / "shadow-v2.joblib"
        metadata = {
            "artifact_type": "scalp_shadow",
            "label_version": SCALP_LABEL_V2,
            "calibration_method": CALIBRATION_METHOD_V2,
            "barriers": {
                "stop_atr_mult": 1.0,
                "target_atr_mult": 1.5,
                "max_bars": 2,
                "atr_column": "atr_14",
                "entry_timing": "next_open",
                "expected_bar_minutes": 5,
            },
            "cost_model": {
                "fallback_spread": 0.3,
                "slippage_price_per_side": 0.0,
                "commission_per_lot": 0.0,
                "contract_size": 100.0,
                "quote_to_account_rate": 1.0,
            },
        }
        joblib.dump({"models": {}, "metadata": metadata}, artifact_path)

        stamps = pd.date_range("2024-01-01", periods=220, freq="5min", tz="UTC")
        for index, stamp in enumerate(stamps):
            close = 100.0 + index * 0.1
            db.execute(
                "INSERT INTO market_bars(source,symbol,source_symbol,timeframe,timestamp,open,high,low,close) VALUES('mt5','XAUUSD','XAUUSD','M5',?,?,?,?,?)",
                (stamp.strftime("%Y-%m-%dT%H:%M:%SZ"), close - 0.05, close + 0.2, close - 0.2, close),
            )
        decision_stamp = stamps[180].strftime("%Y-%m-%dT%H:%M:%SZ")
        record_scalp_shadow({
            "model_path": str(artifact_path),
            "symbol": "XAUUSD",
            "timeframe": "M5",
            "source": "mt5",
            "bar_timestamp": decision_stamp,
            "probability_long": 0.40,
            "probability_short": 0.35,
            "raw_probability_long": 0.43,
            "raw_probability_short": 0.31,
            "calibration_method": CALIBRATION_METHOD_V2,
            "label_version": SCALP_LABEL_V2,
            "raw_model_signal": "abstain",
            "shadow_bias": "neutral",
            "validation_edge": True,
            "execution_mode": "shadow_only",
        })

        result = evaluate_pending_scalp_shadow()
        self.assertEqual(result["evaluated"], 1)
        prediction = db.row("SELECT * FROM scalp_shadow_predictions WHERE model_path=?", (str(artifact_path),))
        self.assertEqual(prediction["outcome_type"], "counterfactual-only")
        self.assertEqual(prediction["outcome_hit"], "counterfactual-only")
        outcomes = db.rows("SELECT * FROM scalp_shadow_outcomes WHERE prediction_id=? ORDER BY side", (prediction["id"],))
        self.assertEqual(len(outcomes), 2)
        self.assertEqual({item["outcome_role"] for item in outcomes}, {"counterfactual"})
        self.assertEqual({item["label_version"] for item in outcomes}, {SCALP_LABEL_V2})
        self.assertTrue(all(item["entry_price"] is not None for item in outcomes))
        self.assertTrue(all(item["spread_provenance"] == "configured-fallback" for item in outcomes))
        self.assertTrue(all(item["side"] in {"long", "short"} for item in outcomes))

    def test_gap_crossing_shadow_episode_is_marked_unevaluable_not_left_pending(self):
        artifact_path = Path(self.tempdir.name) / "shadow-v2-gap.joblib"
        self.write_v2_artifact(artifact_path)
        stamps = list(pd.date_range("2024-01-01", periods=220, freq="5min", tz="UTC"))
        stamps[182] = stamps[181] + pd.Timedelta(hours=8)
        for index in range(183, len(stamps)):
            stamps[index] = stamps[index - 1] + pd.Timedelta(minutes=5)
        self.insert_shadow_bars(stamps)
        decision_stamp = stamps[180].strftime("%Y-%m-%dT%H:%M:%SZ")
        self.record_abstain(artifact_path, decision_stamp)

        result = evaluate_pending_scalp_shadow()
        self.assertEqual(result["evaluated"], 0)
        self.assertEqual(result["unevaluable"], 1)
        prediction = db.row("SELECT * FROM scalp_shadow_predictions WHERE model_path=?", (str(artifact_path),))
        self.assertEqual(prediction["outcome_type"], "unevaluable-gap-or-invalid-reference")
        self.assertEqual(prediction["outcome_hit"], "unevaluable")
        count = db.row("SELECT COUNT(*) AS count FROM scalp_shadow_outcomes WHERE prediction_id=?", (prediction["id"],))
        self.assertEqual(count["count"], 0)

        repeat = evaluate_pending_scalp_shadow()
        self.assertEqual(repeat["pending_scanned"], 0)


class DatasetFingerprintTests(unittest.TestCase):
    def test_observed_spread_changes_dataset_hash_and_fingerprint(self):
        frame = pd.DataFrame({
            "timestamp": pd.date_range("2024-01-01", periods=4, freq="5min", tz="UTC"),
            "open": [100.0, 101.0, 102.0, 103.0],
            "high": [101.0, 102.0, 103.0, 104.0],
            "low": [99.0, 100.0, 101.0, 102.0],
            "close": [100.5, 101.5, 102.5, 103.5],
            "feature": [0.1, 0.2, 0.3, 0.4],
        })

        def manifest_for(input_frame):
            return build_dataset_manifest(
                kind="scalp-triple-barrier", frame=input_frame, feature_columns=["feature"], symbol="XAUUSD",
                timeframe="M5", source="mt5", horizon_bars=2, label_definition="test", label_version=SCALP_LABEL_V2,
                validation_method="test", purge_bars=2,
            )

        without_spread = manifest_for(frame)
        with_spread_frame = frame.copy()
        with_spread_frame["spread_points"] = [20.0] * 4
        with_spread_frame["spread_price"] = [0.2] * 4
        with_spread_frame["point_size"] = [0.01] * 4
        with_spread = manifest_for(with_spread_frame)
        repeat = manifest_for(with_spread_frame)
        self.assertNotEqual(without_spread["data_sha256"], with_spread["data_sha256"])
        self.assertNotEqual(without_spread["fingerprint"], with_spread["fingerprint"])
        self.assertEqual(with_spread["fingerprint"], repeat["fingerprint"])

        contextual = with_spread_frame.copy()
        contextual["broker_server"] = ["MetaQuotes-Demo"] * 4
        contextual["broker_company"] = ["MetaQuotes Ltd."] * 4
        contextual["account_login"] = [117567197] * 4
        contextual["server_timezone_model"] = ["eu-dst"] * 4
        contextual_manifest = manifest_for(contextual)
        other_context = contextual.copy()
        other_context["broker_server"] = ["Other-Server"] * 4
        other_manifest = manifest_for(other_context)
        self.assertNotEqual(with_spread["fingerprint"], contextual_manifest["fingerprint"])
        self.assertNotEqual(contextual_manifest["fingerprint"], other_manifest["fingerprint"])
        self.assertEqual(contextual_manifest["market_contexts"][0]["broker_server"], "MetaQuotes-Demo")
        self.assertEqual(contextual_manifest["market_contexts"][0]["rows"], 4)


if __name__ == "__main__":
    unittest.main()
