import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import backend.app.db as db
from fastapi import HTTPException

from backend.app.routers.bots import create_bot
from backend.app.routers.training import ScalpTrainRequest, resolve_scalp_bot_execution_contract
from backend.app.schemas import BotIn
from backend.app.services import autonomous_supervisor
from backend.app.services.control_plane import read_control_file, write_bot_control


class TempDatabaseCase(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.old_data_dir = db.DATA_DIR
        self.old_database_path = db.DATABASE_PATH
        db.DATA_DIR = Path(self.tempdir.name)
        db.DATABASE_PATH = Path(self.tempdir.name) / "test.db"
        db.init_db()
        self.old_files_root = os.environ.get("MT5_FILES_ROOT")
        self.old_common_root = os.environ.get("MT5_COMMON_FILES_ROOT")
        os.environ["MT5_FILES_ROOT"] = str(Path(self.tempdir.name) / "files")
        os.environ["MT5_COMMON_FILES_ROOT"] = str(Path(self.tempdir.name) / "common")

    def tearDown(self):
        if self.old_files_root is None:
            os.environ.pop("MT5_FILES_ROOT", None)
        else:
            os.environ["MT5_FILES_ROOT"] = self.old_files_root
        if self.old_common_root is None:
            os.environ.pop("MT5_COMMON_FILES_ROOT", None)
        else:
            os.environ["MT5_COMMON_FILES_ROOT"] = self.old_common_root
        db.DATA_DIR = self.old_data_dir
        db.DATABASE_PATH = self.old_database_path
        self.tempdir.cleanup()

    def insert_account_and_bot(self, *, autonomy="ml-gated-autonomous", stop=0.0, target=0.0):
        account_id = db.execute(
            "INSERT INTO accounts(label,login,server,data_path) VALUES(?,?,?,?)",
            ("Demo", "12345", "Demo-Server", str(Path(self.tempdir.name) / "terminal")),
        )
        bot_id = db.execute(
            """
            INSERT INTO bots(account_id,name,symbols,timeframe,strategy_mode,status,ai_enabled,autonomy_level,
                             atr_stop_mult,atr_target_mult,max_positions,max_spread_points)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                account_id, "Autonomous XAU", json.dumps(["XAUUSD"]), "M15", "micro-scalp", "running", 1,
                autonomy, stop, target, 1, 350,
            ),
        )
        return db.row("SELECT * FROM bots WHERE id=?", (bot_id,))


class ControlContractTests(TempDatabaseCase):
    def test_bot_control_writes_explicit_mode_defaults_and_autonomy(self):
        bot = self.insert_account_and_bot(stop=0.0, target=0.0)
        path = write_bot_control(bot, enabled=True)
        control = read_control_file(path.name, path.parent)
        self.assertEqual(control["strategy_mode"], "micro-scalp")
        self.assertEqual(control["autonomy_level"], "guided-autonomous")
        self.assertEqual(control["atr_stop_mult"], "0.7000")
        self.assertEqual(control["atr_target_mult"], "0.8000")

    def test_bot_control_writes_explicit_custom_atr_contract(self):
        bot = self.insert_account_and_bot(stop=1.1, target=1.6)
        path = write_bot_control(bot, enabled=True)
        control = read_control_file(path.name, path.parent)
        self.assertEqual(control["atr_stop_mult"], "1.1000")
        self.assertEqual(control["atr_target_mult"], "1.6000")


class BotExecutionSchemaTests(TempDatabaseCase):
    def test_create_bot_persists_autonomy_and_custom_atr_contract(self):
        created = create_bot(BotIn(
            name="Contract test", symbols=["XAUUSD"], autonomy_level="ml-gated-autonomous",
            atr_stop_mult=1.2, atr_target_mult=2.4,
        ))
        self.assertEqual(created["autonomy_level"], "guided-autonomous")
        self.assertEqual(created["atr_stop_mult"], 1.2)
        self.assertEqual(created["atr_target_mult"], 2.4)
        self.assertEqual(created["effective_atr_stop_mult"], 1.2)
        self.assertEqual(created["effective_atr_target_mult"], 2.4)

    def test_invalid_autonomy_and_multiplier_are_rejected(self):
        with self.assertRaises(HTTPException):
            create_bot(BotIn(name="Bad autonomy", symbols=["XAUUSD"], autonomy_level="fully-autonomous"))
        with self.assertRaises(HTTPException):
            create_bot(BotIn(name="Bad multiplier", symbols=["XAUUSD"], atr_stop_mult=9.0))


class TrainingExecutionContractTests(TempDatabaseCase):
    def test_scalp_training_resolves_exact_bot_execution_contract(self):
        bot = self.insert_account_and_bot(stop=0.9, target=1.3)
        payload = ScalpTrainRequest(
            symbol="XAUUSD", timeframe="M15", source="mt5", max_bars=12,
            use_bot_execution_config=True,
        )
        contract = resolve_scalp_bot_execution_contract(payload)
        self.assertEqual(contract["bot_id"], bot["id"])
        self.assertEqual(payload.stop_atr_mult, 0.9)
        self.assertEqual(payload.target_atr_mult, 1.3)
        self.assertEqual(contract["atr_stop_mult"], 0.9)
        self.assertEqual(contract["atr_target_mult"], 1.3)
        self.assertEqual(contract["strategy_mode"], "micro-scalp")
        self.assertEqual(contract["control_file"], "MoneyMore_control.csv")

    def test_scalp_training_rejects_timeframe_mismatch_instead_of_shadowing_wrong_mode(self):
        self.insert_account_and_bot(stop=0.9, target=1.3)
        payload = ScalpTrainRequest(
            symbol="XAUUSD", timeframe="M5", source="mt5", max_bars=12,
            use_bot_execution_config=True,
        )
        with self.assertRaisesRegex(RuntimeError, "executes on M15"):
            resolve_scalp_bot_execution_contract(payload)


class AutonomousSupervisorTests(TempDatabaseCase):
    def insert_champion_and_prediction(self, bot):
        contract = {
            "bot_id": bot["id"], "bot_name": bot["name"], "timeframe": "M15",
            "strategy_mode": "micro-scalp", "atr_stop_mult": 0.7, "atr_target_mult": 0.8,
            "bot_max_spread_points": 350,
        }
        model_path = "models/test-shadow.joblib"
        db.execute(
            """
            INSERT INTO model_registry(
                artifact_type,model_path,symbol,timeframe,source,role,status,validation_edge,
                validation_summary,manifest
            ) VALUES(?,?,?,?,?,?,?,?,?,?)
            """,
            (
                "scalp_shadow", model_path, "XAUUSD", "M15", "mt5", "champion", "shadow_champion", 1,
                json.dumps({"out_of_sample": {"trades": 50, "expectancy_r": 0.2}, "stress_2x": {"expectancy_r": 0.1}}),
                json.dumps({"dataset_manifest": {"extra": {"bot_execution_contract": contract}}}),
            ),
        )
        payload = {
            "probability_long": 0.72, "probability_short": 0.38,
            "threshold_long": 0.60, "threshold_short": 0.60,
            "raw_model_signal": "long", "label_version": "scalp-dynamic-atr-v2",
            "execution_mode": "shadow_only", "validation_edge": True,
            "out_of_sample": {"trades": 50, "expectancy_r": 0.2},
            "stress_2x": {"expectancy_r": 0.1},
        }
        db.execute(
            """
            INSERT INTO scalp_shadow_predictions(
                model_path,symbol,timeframe,source,bar_timestamp,probability_long,probability_short,
                label_version,raw_signal,shadow_bias,validation_edge,execution_mode,payload
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                model_path, "XAUUSD", "M15", "mt5", "2026-01-01T10:00:00+00:00",
                0.72, 0.38, "scalp-dynamic-atr-v2", "long", "long_only", 1, "shadow_only", json.dumps(payload),
            ),
        )
        return model_path

    def test_missing_champion_blocks_new_entries_but_keeps_deterministic_boundary(self):
        bot = self.insert_account_and_bot()
        result = autonomous_supervisor.supervise_autonomous_bots(bot_id=bot["id"], force=True)
        item = result["bots"][0]
        self.assertTrue(item["written"])
        self.assertFalse(item["tradable"])
        control = read_control_file(root=Path(self.tempdir.name) / "terminal" / "MQL5" / "Files")
        self.assertEqual(control["ai_bias"], "blocked")
        self.assertEqual(control["risk_multiplier"], "0.00")
        self.assertEqual(control["autonomy_level"], "guided-autonomous")

    def test_promoted_compatible_fresh_signal_writes_bounded_directional_authority(self):
        bot = self.insert_account_and_bot()
        self.insert_champion_and_prediction(bot)
        fixed_now = datetime(2026, 1, 1, 10, 15, 30, tzinfo=timezone.utc)
        with patch.object(autonomous_supervisor, "utc_now", return_value=fixed_now):
            result = autonomous_supervisor.supervise_autonomous_bots(bot_id=bot["id"], force=True)
        item = result["bots"][0]
        self.assertTrue(item["tradable"], item.get("reason"))
        self.assertEqual(item["bias"], "long_only")
        self.assertGreater(item["risk_multiplier"], 0.0)
        self.assertLessEqual(item["risk_multiplier"], 1.0)
        control = read_control_file(root=Path(self.tempdir.name) / "terminal" / "MQL5" / "Files")
        self.assertEqual(control["ai_bias"], "long_only")
        self.assertEqual(control["analysis_signal"], "long_only")
        self.assertEqual(control["atr_stop_mult"], "0.7000")
        self.assertEqual(control["atr_target_mult"], "0.8000")
        decision = db.row("SELECT * FROM ai_decisions WHERE action='autonomous-pretrade-analysis' ORDER BY id DESC LIMIT 1")
        self.assertIsNotNone(decision)
        self.assertEqual(decision["provider"], "autonomous-supervisor")

    def test_stale_prediction_is_not_executable(self):
        bot = self.insert_account_and_bot()
        self.insert_champion_and_prediction(bot)
        fixed_now = datetime(2026, 1, 1, 10, 20, 0, tzinfo=timezone.utc)
        with patch.object(autonomous_supervisor, "utc_now", return_value=fixed_now):
            result = autonomous_supervisor.supervise_autonomous_bots(bot_id=bot["id"], force=True)
        item = result["bots"][0]
        self.assertFalse(item["tradable"])
        self.assertIn("next-open execution window", item["reason"])
        control = read_control_file(root=Path(self.tempdir.name) / "terminal" / "MQL5" / "Files")
        self.assertEqual(control["ai_bias"], "blocked")

    def test_full_autonomous_trades_deterministically_without_ml_gate(self):
        bot = self.insert_account_and_bot(autonomy="full-autonomous")
        result = autonomous_supervisor.supervise_autonomous_bots(bot_id=bot["id"], force=True)
        item = result["bots"][0]
        self.assertTrue(item["tradable"])
        self.assertTrue(item["written"])
        self.assertGreater(item["risk_multiplier"], 0.0)
        self.assertLessEqual(item["risk_multiplier"], 1.0)

    def test_legacy_guarded_autonomous_normalizes_to_full(self):
        bot = self.insert_account_and_bot(autonomy="guarded-autonomous")
        result = autonomous_supervisor.supervise_autonomous_bots(bot_id=bot["id"], force=True)
        item = result["bots"][0]
        self.assertEqual(item["autonomy_level"], "full-autonomous")
        self.assertTrue(item["tradable"])

    def test_analysis_only_blocks_entries_but_records_computed_signal(self):
        bot = self.insert_account_and_bot(autonomy="analysis-only")
        self.insert_champion_and_prediction(bot)
        fixed_now = datetime(2026, 1, 1, 10, 15, 30, tzinfo=timezone.utc)
        with patch.object(autonomous_supervisor, "utc_now", return_value=fixed_now):
            result = autonomous_supervisor.supervise_autonomous_bots(bot_id=bot["id"], force=True)
        item = result["bots"][0]
        self.assertTrue(item["written"])
        self.assertFalse(item["tradable"])
        control = read_control_file(root=Path(self.tempdir.name) / "terminal" / "MQL5" / "Files")
        self.assertEqual(control["ai_bias"], "blocked")
        self.assertEqual(control["risk_multiplier"], "0.00")
        self.assertEqual(control["analysis_signal"], "long_only")
        self.assertEqual(control["autonomy_level"], "analysis-only")

    def test_analysis_signal_writes_advisory_filter_when_validated(self):
        bot = self.insert_account_and_bot(autonomy="analysis-signal")
        self.insert_champion_and_prediction(bot)
        fixed_now = datetime(2026, 1, 1, 10, 15, 30, tzinfo=timezone.utc)
        with patch.object(autonomous_supervisor, "utc_now", return_value=fixed_now):
            result = autonomous_supervisor.supervise_autonomous_bots(bot_id=bot["id"], force=True)
        item = result["bots"][0]
        self.assertTrue(item["tradable"])
        control = read_control_file(root=Path(self.tempdir.name) / "terminal" / "MQL5" / "Files")
        self.assertEqual(control["ai_bias"], "long_only")
        self.assertEqual(control["risk_multiplier"], "1.00")

    def test_analysis_signal_without_artifact_stays_unfiltered(self):
        bot = self.insert_account_and_bot(autonomy="analysis-signal")
        result = autonomous_supervisor.supervise_autonomous_bots(bot_id=bot["id"], force=True)
        item = result["bots"][0]
        self.assertTrue(item["tradable"])
        control = read_control_file(root=Path(self.tempdir.name) / "terminal" / "MQL5" / "Files")
        self.assertEqual(control["ai_bias"], "neutral")

    def test_semi_autonomous_caps_entry_risk_at_half(self):
        bot = self.insert_account_and_bot(autonomy="semi-autonomous")
        self.insert_champion_and_prediction(bot)
        fixed_now = datetime(2026, 1, 1, 10, 15, 30, tzinfo=timezone.utc)
        with patch.object(autonomous_supervisor, "utc_now", return_value=fixed_now):
            result = autonomous_supervisor.supervise_autonomous_bots(bot_id=bot["id"], force=True)
        item = result["bots"][0]
        self.assertTrue(item["tradable"], item.get("reason"))
        self.assertLessEqual(float(item["risk_multiplier"]), 0.5)
        control = read_control_file(root=Path(self.tempdir.name) / "terminal" / "MQL5" / "Files")
        self.assertLessEqual(float(control["risk_multiplier"]), 0.5)


if __name__ == "__main__":
    unittest.main()
