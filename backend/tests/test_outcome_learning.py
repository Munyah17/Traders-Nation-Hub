import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

import backend.app.db as db
from backend.app.routers.ai import analyze_now, latest_reference_bar
from backend.app.routers.training import outcome_learning_report as outcome_learning_endpoint, outcome_learning_snapshot as outcome_learning_snapshot_endpoint
from backend.app.schemas import AnalyzeRequest
from backend.app.services.ai_outcomes import evaluate_decision, evaluate_pending_outcomes
from backend.app.services.knowledge_base import ingest_text_material
from backend.app.services.model_governance import (
    backfill_model_registry,
    build_dataset_manifest,
    register_model_artifact,
    register_training_dataset,
    registry_state_for_model_path,
    registry_summary,
    review_model_artifact,
)
from backend.app.services.outcome_learning import (
    build_outcome_learning_report,
    circular_block_bootstrap_mean_interval,
    overlap_aware_shadow_analysis,
    maintain_outcome_learning_snapshots,
    snapshot_outcome_learning_evidence,
)
from backend.app.services.scalp_shadow import latest_scalp_model_path, record_scalp_shadow
from backend.app.services.trade_learning import (
    classify_round_trip_outcome,
    linked_shadow_prediction,
    market_excursions,
    parse_server_time,
)
from backend.app.services.training_pipeline import probability_calibration_report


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


class LegacyMigrationTests(unittest.TestCase):
    def test_existing_database_receives_lineage_columns_and_governance_tables(self):
        old_data_dir = db.DATA_DIR
        old_database_path = db.DATABASE_PATH
        with tempfile.TemporaryDirectory() as tempdir:
            db.DATA_DIR = Path(tempdir)
            db.DATABASE_PATH = Path(tempdir) / "legacy.db"
            conn = sqlite3.connect(db.DATABASE_PATH)
            conn.execute(
                """
                CREATE TABLE ai_decisions(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    bot_id INTEGER,
                    account_id INTEGER,
                    symbol TEXT NOT NULL DEFAULT '',
                    timeframe TEXT NOT NULL DEFAULT '',
                    action TEXT NOT NULL,
                    confidence REAL NOT NULL DEFAULT 0,
                    risk_multiplier REAL NOT NULL DEFAULT 1,
                    rationale TEXT NOT NULL,
                    payload TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute("CREATE TABLE trade_learning_round_trips(id INTEGER PRIMARY KEY AUTOINCREMENT, fingerprint TEXT)")
            conn.execute(
                """
                CREATE TABLE market_bars(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,source TEXT NOT NULL,symbol TEXT NOT NULL,source_symbol TEXT NOT NULL DEFAULT '',
                    timeframe TEXT NOT NULL,timestamp TEXT NOT NULL,open REAL NOT NULL,high REAL NOT NULL,low REAL NOT NULL,close REAL NOT NULL,
                    volume REAL NOT NULL DEFAULT 0,tick_volume REAL NOT NULL DEFAULT 0,ingested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(source,symbol,timeframe,timestamp)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE model_registry(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,training_run_id INTEGER,job_id TEXT NOT NULL DEFAULT '',artifact_type TEXT NOT NULL,
                    model_path TEXT NOT NULL UNIQUE,symbol TEXT NOT NULL DEFAULT '',timeframe TEXT NOT NULL DEFAULT '',source TEXT NOT NULL DEFAULT '',
                    role TEXT NOT NULL DEFAULT 'challenger',status TEXT NOT NULL DEFAULT 'shadow_candidate',validation_edge INTEGER NOT NULL DEFAULT 0,
                    validation_summary TEXT NOT NULL DEFAULT '{}',dataset_fingerprint TEXT NOT NULL DEFAULT '',manifest TEXT NOT NULL DEFAULT '{}',
                    review_reason TEXT NOT NULL DEFAULT '',reviewed_at TEXT,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE scalp_shadow_predictions(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,model_path TEXT NOT NULL,symbol TEXT NOT NULL,timeframe TEXT NOT NULL,source TEXT NOT NULL,
                    bar_timestamp TEXT NOT NULL,probability_long REAL NOT NULL,probability_short REAL NOT NULL,raw_signal TEXT NOT NULL,
                    shadow_bias TEXT NOT NULL,validation_edge INTEGER NOT NULL DEFAULT 0,execution_mode TEXT NOT NULL DEFAULT 'shadow_only',
                    payload TEXT NOT NULL DEFAULT '{}',created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(model_path,bar_timestamp)
                )
                """
            )
            conn.commit()
            conn.close()
            try:
                db.init_db()
                conn = sqlite3.connect(db.DATABASE_PATH)
                ai_columns = {item[1] for item in conn.execute("PRAGMA table_info(ai_decisions)")}
                learning_columns = {item[1] for item in conn.execute("PRAGMA table_info(trade_learning_round_trips)")}
                market_columns = {item[1] for item in conn.execute("PRAGMA table_info(market_bars)")}
                registry_columns = {item[1] for item in conn.execute("PRAGMA table_info(model_registry)")}
                scalp_columns = {item[1] for item in conn.execute("PRAGMA table_info(scalp_shadow_predictions)")}
                tables = {item[0] for item in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                triggers = {item[0] for item in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
                conn.close()
                self.assertIn("prediction_target", ai_columns)
                self.assertIn("reference_price", ai_columns)
                self.assertIn("outcome_horizon_bars", ai_columns)
                self.assertIn("mfe_atr", learning_columns)
                self.assertIn("outcome_category", learning_columns)
                self.assertIn("spread_price", market_columns)
                self.assertIn("spread_provenance", market_columns)
                self.assertIn("artifact_sha256", registry_columns)
                self.assertIn("replaced_champion_id", registry_columns)
                self.assertIn("raw_probability_long", scalp_columns)
                self.assertIn("label_version", scalp_columns)
                self.assertIn("outcome_type", scalp_columns)
                self.assertIn("training_datasets", tables)
                self.assertIn("model_registry", tables)
                self.assertIn("scalp_shadow_outcomes", tables)
                self.assertIn("prevent_ai_decision_cascade_delete", triggers)
            finally:
                db.DATA_DIR = old_data_dir
                db.DATABASE_PATH = old_database_path


class DatasetManifestTests(unittest.TestCase):
    def test_manifest_identity_is_stable_for_same_inputs(self):
        frame = pd.DataFrame({
            "timestamp": pd.date_range("2024-01-01", periods=8, freq="h", tz="UTC"),
            "open": np.linspace(100, 107, 8),
            "high": np.linspace(101, 108, 8),
            "low": np.linspace(99, 106, 8),
            "close": np.linspace(100.5, 107.5, 8),
            "volume": [10] * 8,
            "tick_volume": [10] * 8,
            "feature": np.linspace(0, 1, 8),
        })
        first = build_dataset_manifest(
            kind="directional-research", frame=frame, feature_columns=["feature"], symbol="XAUUSD",
            timeframe="M15", source="mt5", horizon_bars=4, label_definition="test label",
            label_version="v1", validation_method="test validation", purge_bars=4,
        )
        second = build_dataset_manifest(
            kind="directional-research", frame=frame, feature_columns=["feature"], symbol="XAUUSD",
            timeframe="M15", source="mt5", horizon_bars=4, label_definition="test label",
            label_version="v1", validation_method="test validation", purge_bars=4,
        )
        self.assertEqual(first["fingerprint"], second["fingerprint"])
        changed = build_dataset_manifest(
            kind="directional-research", frame=frame, feature_columns=["feature"], symbol="XAUUSD",
            timeframe="M15", source="mt5", horizon_bars=5, label_definition="test label",
            label_version="v1", validation_method="test validation", purge_bars=5,
        )
        self.assertNotEqual(first["fingerprint"], changed["fingerprint"])

        changed_feature_frame = frame.copy()
        changed_feature_frame["feature"] = changed_feature_frame["feature"] + 0.5
        changed_feature = build_dataset_manifest(
            kind="directional-research", frame=changed_feature_frame, feature_columns=["feature"], symbol="XAUUSD",
            timeframe="M15", source="mt5", horizon_bars=4, label_definition="test label",
            label_version="v1", validation_method="test validation", purge_bars=4,
        )
        self.assertNotEqual(first["data_sha256"], changed_feature["data_sha256"])
        self.assertNotEqual(first["fingerprint"], changed_feature["fingerprint"])


def corrected_scalp_dataset_manifest():
    frame = pd.DataFrame({
        "timestamp": pd.date_range("2024-01-01T00:00:00Z", periods=30, freq="5min", tz="UTC"),
        "open": [100.0] * 30,
        "high": [100.5] * 30,
        "low": [99.5] * 30,
        "close": [100.0] * 30,
        "feature": [1.0] * 30,
    })
    return build_dataset_manifest(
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


def insert_forward_shadow_episodes(model_path: str, count: int = 5) -> None:
    for index in range(count):
        prediction_id = db.execute(
            """
            INSERT INTO scalp_shadow_predictions(
                model_path,symbol,timeframe,source,bar_timestamp,probability_long,probability_short,
                raw_signal,shadow_bias,validation_edge,execution_mode,payload
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                model_path, "XAUUSD", "M5", "mt5", f"2024-01-02T00:{index:02d}:00Z",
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
                prediction_id, model_path, "XAUUSD", "M5", "mt5", f"2024-01-02T00:{index:02d}:00Z",
                "long", "selected", "scalp-triple-barrier-dynamic-atr-next-open-v2", "target", 2, 0.2, 0.15, "{}",
            ),
        )


def register_promotable_scalp_artifact(artifact_path: Path, *, validation_edge: bool = True) -> int:
    manifest = corrected_scalp_dataset_manifest()
    fingerprint = register_training_dataset(manifest)
    registry_id = register_model_artifact(
        artifact_type="scalp_shadow",
        model_path=str(artifact_path),
        symbol="XAUUSD",
        timeframe="M5",
        source="mt5",
        validation_edge=validation_edge,
        validation_summary={"expectancy_r": 0.1},
        dataset_fingerprint_value=fingerprint,
        manifest={"dataset_manifest": manifest},
    )
    if validation_edge:
        insert_forward_shadow_episodes(str(artifact_path))
    return registry_id


class CalibrationTests(unittest.TestCase):
    def test_probability_calibration_reports_bins_and_scores(self):
        y_true = np.array([0, 0, 1, 1])
        probabilities = np.array([0.1, 0.2, 0.8, 0.9])
        report = probability_calibration_report(y_true, probabilities, bins=2)
        self.assertLess(report["brier_score"], 0.05)
        self.assertIn("log_loss", report)
        self.assertTrue(report["bins"])
        self.assertIn("calibration_error", report)


class OverlapAwareEvidenceTests(unittest.TestCase):
    def test_non_overlapping_episode_metrics_and_dependence_summary(self):
        rows = [
            {"prediction_id": 1, "bar_timestamp": "2024-01-01T00:00:00Z", "timeframe": "M5", "outcome_bars_held": 4, "outcome_net_r": 0.5},
            {"prediction_id": 2, "bar_timestamp": "2024-01-01T00:05:00Z", "timeframe": "M5", "outcome_bars_held": 4, "outcome_net_r": -0.2},
            {"prediction_id": 3, "bar_timestamp": "2024-01-01T00:20:00Z", "timeframe": "M5", "outcome_bars_held": 4, "outcome_net_r": 0.3},
        ]
        report = overlap_aware_shadow_analysis(rows)
        self.assertTrue(report["available"])
        self.assertEqual(report["non_overlapping_episodes"], 2)
        self.assertEqual(report["overlapping_episodes_excluded"], 1)
        self.assertEqual(report["max_concurrent_episodes"], 2)
        self.assertEqual(report["non_overlapping_metrics"]["count"], 2)
        self.assertIn("overlapping forward labels", report["note"])

    def test_block_bootstrap_interval_is_deterministic_and_dependence_aware(self):
        values = [(-1.0 if index % 5 == 0 else 0.4) for index in range(30)]
        first = circular_block_bootstrap_mean_interval(values, block_length=5, resamples=300)
        second = circular_block_bootstrap_mean_interval(values, block_length=5, resamples=300)
        self.assertTrue(first["available"])
        self.assertEqual(first, second)
        self.assertEqual(first["block_length"], 5)
        self.assertLessEqual(first["low_95"], first["mean"])
        self.assertGreaterEqual(first["high_95"], first["mean"])


class ModelGovernanceTests(TempDatabaseCase):
    def test_shadow_champion_review_and_rejection_are_explicit(self):
        run_id = db.execute(
            "INSERT INTO training_runs(job_id,status,symbol,timeframe,source) VALUES('job','completed','XAUUSD','M5','mt5')"
        )
        artifact_path = Path(self.tempdir.name) / "review-model.joblib"
        artifact_path.write_bytes(b"artifact")
        registry_id = register_promotable_scalp_artifact(artifact_path)
        promoted = review_model_artifact(registry_id, action="promote-shadow-champion", reason="test")
        self.assertEqual(promoted["status"], "shadow_champion")
        self.assertEqual(promoted["role"], "champion")
        self.assertEqual(registry_state_for_model_path(str(artifact_path))["status"], "shadow_champion")
        rejected = review_model_artifact(registry_id, action="reject", reason="test rejection")
        self.assertEqual(rejected["status"], "rejected")
        self.assertIn("shadow/research governance only", rejected["governance_boundary"])

        unproven_path = Path(self.tempdir.name) / "unproven.joblib"
        unproven_path.write_bytes(b"artifact")
        unproven_id = register_model_artifact(
            artifact_type="scalp_shadow",
            model_path=str(unproven_path),
            symbol="XAUUSD",
            timeframe="M5",
            source="mt5",
            validation_edge=False,
        )
        with self.assertRaisesRegex(ValueError, "validation-edge"):
            review_model_artifact(unproven_id, action="promote-shadow-champion", reason="unproven")


    def test_promotion_requires_corrected_lineage_and_forward_episode_evidence(self):
        artifact_path = Path(self.tempdir.name) / "lineage-gated.joblib"
        artifact_path.write_bytes(b"artifact")
        missing_lineage_id = register_model_artifact(
            artifact_type="scalp_shadow",
            model_path=str(artifact_path),
            symbol="XAUUSD",
            timeframe="M5",
            source="mt5",
            validation_edge=True,
        )
        with self.assertRaisesRegex(ValueError, "corrected_label_version"):
            review_model_artifact(missing_lineage_id, action="promote-shadow-champion", reason="missing lineage")

        manifest = corrected_scalp_dataset_manifest()
        fingerprint = register_training_dataset(manifest)
        no_forward_path = Path(self.tempdir.name) / "no-forward.joblib"
        no_forward_path.write_bytes(b"artifact")
        no_forward_id = register_model_artifact(
            artifact_type="scalp_shadow",
            model_path=str(no_forward_path),
            symbol="XAUUSD",
            timeframe="M5",
            source="mt5",
            validation_edge=True,
            dataset_fingerprint_value=fingerprint,
            manifest={"dataset_manifest": manifest},
        )
        with self.assertRaisesRegex(ValueError, "forward shadow episodes"):
            review_model_artifact(no_forward_id, action="promote-shadow-champion", reason="no forward evidence")

    def test_backfill_preserves_registered_dataset_lineage_and_summary_counts(self):
        run_id = db.execute(
            "INSERT INTO training_runs(job_id,status,symbol,timeframe,source,model_path) VALUES('job-backfill','completed','XAUUSD','M5','mt5','C:/tmp/model.joblib')"
        )
        registry_id = register_model_artifact(
            training_run_id=run_id,
            job_id="job-backfill",
            artifact_type="scalp_shadow",
            model_path="C:/tmp/model.joblib",
            symbol="XAUUSD",
            timeframe="M5",
            source="mt5",
            validation_edge=True,
            validation_summary={"out_of_sample": {"expectancy_r": 0.1}},
            dataset_fingerprint_value="dataset-fingerprint",
            manifest={"dataset_manifest": {"fingerprint": "dataset-fingerprint"}},
        )
        self.assertIsNotNone(registry_id)
        backfill_model_registry()
        stored = db.row("SELECT * FROM model_registry WHERE model_path='C:/tmp/model.joblib'")
        self.assertEqual(stored["dataset_fingerprint"], "dataset-fingerprint")
        self.assertIn("dataset_manifest", stored["manifest"])
        self.assertIn("out_of_sample", stored["validation_summary"])

        register_training_dataset({
            "fingerprint": "dataset-fingerprint",
            "kind": "scalp-triple-barrier",
            "symbol": "XAUUSD",
            "timeframe": "M5",
            "source": "mt5",
            "horizon_bars": 8,
            "rows_total": 10,
            "feature_count": 1,
            "feature_hash": "feature-hash",
            "label_definition": "test label",
            "label_version": "v1",
            "cost_model": {},
            "validation_method": "test validation",
            "purge_bars": 8,
            "embargo_bars": 0,
            "data_start": "2024-01-01T00:00:00Z",
            "data_end": "2024-01-01T01:00:00Z",
            "data_sha256": "data-hash",
            "manifest": {},
        })
        summary = registry_summary()
        self.assertEqual(summary["artifacts"], 1)
        self.assertEqual(summary["datasets"], 1)
        self.assertIn("latest_dataset_at", summary)

    def test_shadow_champion_is_preferred_and_invalid_champion_fails_closed(self):
        artifact_path = Path(self.tempdir.name) / "champion.joblib"
        joblib.dump({"models": {}, "metadata": {"artifact_type": "scalp_shadow"}}, artifact_path)
        registry_id = register_promotable_scalp_artifact(artifact_path)
        review_model_artifact(registry_id, action="promote-shadow-champion", reason="validated in test")
        self.assertEqual(latest_scalp_model_path("XAUUSD", "M5", "mt5"), str(artifact_path))

        artifact_path.unlink()
        with self.assertRaisesRegex(RuntimeError, "shadow champion artifact"):
            latest_scalp_model_path("XAUUSD", "M5", "mt5")


class AIDecisionContractTests(TempDatabaseCase):
    def test_decision_contract_is_immutable_and_outcome_uses_reference_bar(self):
        reference_end = pd.Timestamp.now(tz="UTC").floor("15min") - pd.Timedelta(minutes=15)
        stamps = pd.date_range(end=reference_end + pd.Timedelta(minutes=240), periods=24, freq="15min")

        def insert_bar(index: int) -> None:
            stamp = stamps[index]
            close = 100.0 + index * 0.25
            db.execute(
                "INSERT INTO market_bars(source,symbol,source_symbol,timeframe,timestamp,open,high,low,close) VALUES('mt5','XAUUSD','XAUUSD','M15',?,?,?,?,?)",
                (stamp.isoformat().replace("+00:00", "Z"), close - 0.1, close + 0.2, close - 0.3, close),
            )

        for index in range(8):
            insert_bar(index)
        conflicting_user_stamp = stamps[7].isoformat().replace("+00:00", "Z")
        db.execute(
            "INSERT INTO market_bars(source,symbol,source_symbol,timeframe,timestamp,open,high,low,close) VALUES('user','XAUUSD','XAUUSD','M15',?,?,?,?,?)",
            (conflicting_user_stamp, 998.9, 999.2, 998.7, 999.0),
        )
        result = analyze_now(AnalyzeRequest(symbol="XAUUSD", timeframe="M15", context="growth and liquidity", apply=False))
        fresh_reference = latest_reference_bar("XAUUSD", "M15")
        self.assertIsNotNone(fresh_reference)
        self.assertAlmostEqual(fresh_reference["close"], 101.75)
        for index in range(8, 24):
            insert_bar(index)
        self.assertIn("decision_contract", result)
        stored = db.row("SELECT * FROM ai_decisions WHERE id=?", (result["id"],))
        self.assertEqual(stored["prediction_target"], "risk-governor-control")
        self.assertEqual(stored["execution_owner"], "deterministic-ea")
        self.assertEqual(stored["reference_source"], "mt5")
        self.assertAlmostEqual(stored["reference_price"], 101.75)
        self.assertEqual(stored["applied"], 0)

        evaluation = evaluate_pending_outcomes()
        self.assertEqual(evaluation["evaluated"], 1)
        evaluated = db.row("SELECT * FROM ai_decisions WHERE id=?", (result["id"],))
        self.assertEqual(evaluated["prediction_horizon_bars"], 16)
        self.assertEqual(evaluated["outcome_horizon_bars"], 16)
        self.assertAlmostEqual(evaluated["outcome_reference_price"], 101.75)
        self.assertIsNotNone(evaluated["outcome_return_pct"])

    def test_cost_exceeded_means_cost_consumed_the_directional_edge(self):
        stamps = pd.date_range("2024-01-01", periods=4, freq="15min", tz="UTC").tz_localize(None)
        series = [(stamp.to_pydatetime(), close) for stamp, close in zip(stamps, [100.0, 100.1, 100.2, 100.3])]
        decision = {
            "created_at": "2024-01-01 00:16:00",
            "timeframe": "M15",
            "reference_bar_timestamp": "2024-01-01T00:00:00Z",
            "prediction_horizon_bars": 2,
            "expected_round_trip_cost_pct": 0.5,
            "payload": json.dumps({"ai_bias": "long_only"}),
        }
        outcome = evaluate_decision(decision, series, 16)
        self.assertIsNotNone(outcome)
        self.assertLess(outcome["outcome_cost_adjusted_return_pct"], 0)
        self.assertEqual(outcome["outcome_cost_exceeded"], 1)


class KnowledgeBaseTests(TempDatabaseCase):
    def test_educational_ml_articles_remain_reference_not_training_rows(self):
        educational_article = """
        Random Forest is an ensemble of decision trees that combines predictions by voting
        for classification or averaging for regression. It exposes feature importance and
        does not require feature normalization, but it can be computationally expensive.

        RNN, LSTM, GRU, and Transformer architectures process sequential data differently.
        Transformers use self-attention and parallelism, while recurrent architectures process
        sequences step by step. Model complexity alone is not evidence of trading edge.

        ```python
        RandomForestClassifier(n_estimators=100, random_state=42)
        X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2)
        ```
        """
        result = ingest_text_material(
            title="Educational ML architecture reference",
            content=educational_article,
            data_role="auto",
            symbol="XAUUSD",
            timeframe="M15",
        )
        self.assertEqual(result["training_use"], "reference")
        self.assertEqual(result["status"], "stored")
        for table in ("market_bars", "macro_series", "economic_events"):
            count = db.rows(f"SELECT COUNT(*) AS count FROM {table}")[0]["count"]
            self.assertEqual(count, 0, table)


class ShadowPredictionTests(TempDatabaseCase):
    def test_shadow_prediction_for_model_and_bar_is_immutable(self):
        prediction = {
            "model_path": "model-a",
            "symbol": "XAUUSD",
            "timeframe": "M15",
            "source": "mt5",
            "bar_timestamp": "2024-01-01T10:00:00Z",
            "probability_long": 0.61,
            "probability_short": 0.20,
            "raw_model_signal": "long",
            "shadow_bias": "long_only",
            "validation_edge": True,
            "execution_mode": "shadow_only",
        }
        record_scalp_shadow(dict(prediction))
        changed = dict(prediction, probability_long=0.95, raw_model_signal="abstain", shadow_bias="neutral")
        record_scalp_shadow(changed)
        rows_out = db.rows("SELECT * FROM scalp_shadow_predictions WHERE model_path='model-a'")
        self.assertEqual(len(rows_out), 1)
        self.assertAlmostEqual(rows_out[0]["probability_long"], 0.61)
        self.assertEqual(rows_out[0]["raw_signal"], "long")
        self.assertEqual(rows_out[0]["shadow_bias"], "long_only")


class TradeLearningTests(TempDatabaseCase):
    def test_excursions_shadow_link_and_bounded_attribution(self):
        for stamp, open_price, high, low, close in [
            ("2024-01-01T09:45:00Z", 100.0, 101.0, 99.0, 100.5),
            ("2024-01-01T10:00:00Z", 100.5, 102.0, 99.5, 101.0),
            ("2024-01-01T10:15:00Z", 101.0, 101.5, 100.2, 101.2),
        ]:
            db.execute(
                "INSERT INTO market_bars(source,symbol,source_symbol,timeframe,timestamp,open,high,low,close) VALUES('mt5','XAUUSD','XAUUSD','M15',?,?,?,?,?)",
                (stamp, open_price, high, low, close),
            )
        open_dt = parse_server_time("2024.01.01 12:00:10")
        close_dt = parse_server_time("2024.01.01 12:20:00")
        excursions = market_excursions(
            "XAUUSD", "M15", open_dt, close_dt, 100.5, "buy", 1.0, server_tz_model="eu-dst"
        )
        self.assertTrue(excursions["available"])
        self.assertAlmostEqual(excursions["mfe_price"], 1.5)
        self.assertAlmostEqual(excursions["mae_price"], 1.0)

        db.execute(
            """
            INSERT INTO scalp_shadow_predictions(
                model_path,symbol,timeframe,source,bar_timestamp,probability_long,probability_short,
                raw_signal,shadow_bias,payload,created_at
            ) VALUES('model','XAUUSD','M15','mt5','2024-01-01T09:45:00Z',0.7,0.2,'long','long_only','{}','2024-01-01 10:00:03')
            """
        )
        self.assertEqual(linked_shadow_prediction("XAUUSD", "M15", open_dt, server_tz_model="eu-dst"), 1)
        for index in range(60):
            db.execute(
                """
                INSERT INTO scalp_shadow_predictions(
                    model_path,symbol,timeframe,source,bar_timestamp,probability_long,probability_short,
                    raw_signal,shadow_bias,payload,created_at
                ) VALUES(?,'XAUUSD','M15','mt5','2024-01-01T10:15:00Z',0.7,0.2,'long','long_only','{}',?)
                """,
                (f"newer-model-{index}", f"2024-01-01 10:01:{index % 60:02d}"),
            )
        self.assertEqual(linked_shadow_prediction("XAUUSD", "M15", open_dt, server_tz_model="eu-dst"), 1)

        classification = classify_round_trip_outcome({
            "closed": 1,
            "profit": -5.0,
            "gross_before_cost": -4.0,
            "cost_amount": 1.0,
            "mfe_atr": excursions["mfe_atr"],
            "mae_atr": excursions["mae_atr"],
        })
        self.assertEqual(classification["outcome_category"], "trade-management-candidate")
        self.assertIn("before blaming direction alone", classification["attribution_reason"])


class ContinuousOutcomeLearningTests(TempDatabaseCase):
    def seed_continuous_evidence(self) -> str:
        artifact_path = Path(self.tempdir.name) / "continuous-shadow.joblib"
        artifact_path.write_bytes(b"shadow artifact")
        register_model_artifact(
            artifact_type="scalp_shadow",
            model_path=str(artifact_path),
            symbol="XAUUSD",
            timeframe="M5",
            source="mt5",
            validation_edge=True,
            validation_summary={"expectancy_r": 0.05},
        )

        conn = db.connect()
        try:
            with conn:
                stamps = pd.date_range("2024-01-01", periods=120, freq="5min", tz="UTC")
                conn.executemany(
                    """
                    INSERT INTO market_bars(source,symbol,source_symbol,timeframe,timestamp,open,high,low,close)
                    VALUES('mt5','XAUUSD','XAUUSD','M5',?,?,?,?,?)
                    """,
                    [
                        (stamp.isoformat().replace("+00:00", "Z"), 100.0, 100.3, 99.8, 100.1)
                        for stamp in stamps
                    ],
                )
                conn.executemany(
                    """
                    INSERT INTO trade_learning_round_trips(
                        account,magic,position_id,symbol,direction,volume,open_time,close_time,open_day,close_day,
                        open_price,close_price,profit,commission,swap,cost_amount,gross_before_cost,closed,timeframe,
                        spread_points,slippage_points,intended_price,executed_price,exit_reason,attribution,
                        outcome_category,excursion_bars
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    [
                        (
                            117567197, 90241001, 1000 + index, "XAUUSD", "buy", 0.01,
                            "2024.01.02 10:00:00", "2024.01.02 10:30:00", "2024-01-02", "2024-01-02",
                            100.0, 100.5, 5.0 if index % 2 == 0 else -3.0, -0.2, 0.0, 0.2,
                            5.2 if index % 2 == 0 else -2.8, 1, "M5", 20.0, 1.0, 100.0, 100.01,
                            "target" if index % 2 == 0 else "stop", "order-position",
                            "positive-outcome-unproven-edge" if index % 2 == 0 else "prediction-or-entry-candidate", 2,
                        )
                        for index in range(20)
                    ],
                )
                conn.execute(
                    """
                    INSERT INTO trade_learning_round_trips(account,magic,position_id,symbol,direction,closed)
                    VALUES(117567197,90241001,1999,'XAUUSD','buy',0)
                    """
                )
                shadow_stamps = pd.date_range("2024-01-03", periods=50, freq="5min", tz="UTC")
                conn.executemany(
                    """
                    INSERT INTO scalp_shadow_predictions(
                        model_path,symbol,timeframe,source,bar_timestamp,probability_long,probability_short,
                        raw_signal,shadow_bias,validation_edge,execution_mode,outcome_hit,outcome_bars_held,
                        outcome_net_r,outcome_gross_r,outcome_evaluated_at,payload
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    [
                        (
                            str(artifact_path), "XAUUSD", "M5", "mt5", stamp.isoformat().replace("+00:00", "Z"),
                            0.62, 0.24, "long", "long_only", 1, "shadow_only", "target", 4,
                            0.2 if index % 2 == 0 else -0.4, 0.25 if index % 2 == 0 else -0.35,
                            "2024-01-03 01:00:00", "{}",
                        )
                        for index, stamp in enumerate(shadow_stamps)
                    ],
                )
                conn.execute(
                    """
                    INSERT INTO scalp_shadow_predictions(
                        model_path,symbol,timeframe,source,bar_timestamp,probability_long,probability_short,
                        raw_signal,shadow_bias,validation_edge,execution_mode,payload
                    ) VALUES(?,'XAUUSD','M5','mt5','2024-01-03T05:00:00Z',0.61,0.2,'long','long_only',1,'shadow_only','{}')
                    """,
                    (str(artifact_path),),
                )
                conn.executemany(
                    """
                    INSERT INTO ai_decisions(
                        symbol,timeframe,action,confidence,risk_multiplier,rationale,payload,outcome_direction_correct,
                        outcome_return_pct,outcome_cost_adjusted_return_pct,outcome_cost_exceeded,outcome_evaluated_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    [
                        ("XAUUSD", "M15", "increase-risk", 0.7, 1.0, "test", "{}", 1, 0.2, 0.1, 0, "2024-01-03 01:00:00"),
                        ("XAUUSD", "M15", "reduce-risk", 0.6, 0.5, "test", "{}", 0, -0.2, -0.3, 1, "2024-01-03 01:15:00"),
                    ],
                )
                conn.execute(
                    """
                    INSERT INTO ai_decisions(symbol,timeframe,action,confidence,risk_multiplier,rationale,payload)
                    VALUES('XAUUSD','M15','hold',0.5,1.0,'pending','{}')
                    """
                )
        finally:
            conn.close()
        return str(artifact_path)

    def test_outcome_evidence_gates_snapshots_and_incomplete_label_exclusion(self):
        empty_api_report = outcome_learning_endpoint(baseline_min_rows=100, min_realized=20, min_shadow=50)
        self.assertEqual(empty_api_report["composition"]["completed_total"], 0)
        artifact_path = self.seed_continuous_evidence()
        report = build_outcome_learning_report(baseline_min_rows=100, min_realized=20, min_shadow=50)
        self.assertEqual(report["composition"]["realized_round_trips_included"], 20)
        self.assertEqual(report["composition"]["shadow_outcomes_included"], 50)
        self.assertEqual(report["composition"]["ai_context_outcomes_included"], 2)
        self.assertEqual(report["composition"]["open_or_pending_excluded_total"], 3)
        self.assertEqual(report["composition"]["knowledge_material_rows_included"], 0)
        self.assertTrue(report["readiness"]["continuous_outcome_learning_ready"])
        self.assertTrue(report["readiness"]["baseline_challenger_ready"])
        self.assertFalse(report["safety"]["auto_train"])
        self.assertFalse(report["safety"]["production_activation"])

        realized_interval = report["realized"]["metrics"]["expectancy_interval_95"]
        self.assertTrue(realized_interval["available"])
        self.assertIn("standard_error", realized_interval)
        self.assertIn("max_drawdown", report["shadow"]["metrics"])
        self.assertIn("tail_loss_p05", report["shadow"]["metrics"])
        self.assertIsNotNone(report["shadow"]["calibration"]["brier_score"])
        self.assertTrue(report["shadow"]["calibration"]["bins"])
        self.assertTrue(report["ai_context"]["directional_hit_rate_wilson_95"]["available"])
        artifact_states = report["shadow"]["model_lineage"]["artifacts"]
        self.assertEqual(artifact_states[0]["model_path"], artifact_path)
        self.assertTrue(artifact_states[0]["artifact_file_exists"])

        repeat = build_outcome_learning_report(baseline_min_rows=100, min_realized=20, min_shadow=50)
        self.assertEqual(report["evidence"]["fingerprint"], repeat["evidence"]["fingerprint"])
        api_report = outcome_learning_endpoint(baseline_min_rows=100, min_realized=20, min_shadow=50)
        self.assertEqual(report["evidence"]["fingerprint"], api_report["evidence"]["fingerprint"])
        first = snapshot_outcome_learning_evidence(report)
        second = snapshot_outcome_learning_evidence(report)
        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertTrue(second["already_exists"])
        stored_count = db.row("SELECT COUNT(*) AS count FROM training_datasets WHERE kind='continuous-outcome-evidence'")
        self.assertEqual(stored_count["count"], 1)
        stored = db.row("SELECT * FROM training_datasets WHERE kind='continuous-outcome-evidence'")
        self.assertEqual(stored["rows_total"], 72)
        manifest = json.loads(stored["manifest"])
        self.assertEqual(manifest["extra"]["composition"]["completed_total"], 72)
        self.assertEqual(manifest["extra"]["composition"]["open_or_pending_excluded_total"], 3)
        self.assertIn("incomplete", manifest["label_definition"])

        maintenance = maintain_outcome_learning_snapshots()
        self.assertTrue(maintenance["ok"])
        self.assertFalse(maintenance["snapshot_created"])


if __name__ == "__main__":
    unittest.main()
