import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

import backend.app.db as db
from backend.app.services.market_data import upsert_market_bars
from backend.app.services.scalp_training import ensure_atr_column
from backend.app.services.tester_evidence import import_tester_report, parse_tester_report, validate_tester_run


def report_html(deals, inputs=None):
    inputs = inputs or {}
    rows = [
        '<tr><td>Expert:</td><td><b>MoneyMoreAutonomousEA</b></td></tr>',
        '<tr><td>Symbol:</td><td><b>XAUUSD</b></td></tr>',
        '<tr><td>Period:</td><td><b>M15 (2024.01.01 - 2024.01.02)</b></td></tr>',
        '<tr><td>Company:</td><td><b>MetaQuotes Ltd.</b></td></tr>',
        '<tr><td>Currency:</td><td><b>USD</b></td></tr>',
        '<tr><td>Initial Deposit:</td><td><b>10 000.00</b></td></tr>',
        '<tr><td>Leverage:</td><td><b>1:100</b></td></tr>',
        '<tr><td>History Quality:</td><td><b>100% real ticks</b></td></tr>',
        '<tr><td>Total Trades:</td><td><b>1</b></td></tr>',
    ]
    rows.extend(f'<tr><td></td><td><b>{key}={value}</b></td></tr>' for key, value in inputs.items())
    for deal in deals:
        rows.append('<tr>' + ''.join(f'<td>{cell}</td>' for cell in deal) + '</tr>')
    return '<html><body><table>' + ''.join(rows) + '</table></body></html>'


class TesterEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.old_data_dir = db.DATA_DIR
        self.old_database_path = db.DATABASE_PATH
        db.DATA_DIR = Path(self.tempdir.name)
        db.DATABASE_PATH = Path(self.tempdir.name) / "test.db"
        db.init_db()
        self.root = Path(self.tempdir.name)

    def tearDown(self):
        db.DATA_DIR = self.old_data_dir
        db.DATABASE_PATH = self.old_database_path
        self.tempdir.cleanup()

    def write_report(self, name="tester.htm", open_time="2024.01.01 03:45:02", close_time="2024.01.01 03:47:00", open_price=100.0, close_price=101.0):
        inputs = {
            "InpAtrStopMult": "2.2",
            "InpAtrTargetMult": "3.2",
            "InpUseBreakEvenLock": "true",
            "InpBreakEvenTriggerAtr": "1.2",
            "InpBreakEvenBufferPoints": "20",
            "InpTrailTriggerAtr": "1.2",
            "InpTrailDistanceAtr": "1.6",
            "InpScalpFlattenBeforeEndMinutes": "5",
            "InpMaxPositionHoldHours": "4320",
        }
        deals = [
            [open_time, "2", "XAUUSD", "buy", "in", "0.01", f"{open_price:.2f}", "2", "0.00", "0.00", "0.00", "10 000.00", "MoneyMore"],
            [close_time, "3", "XAUUSD", "sell", "out", "0.01", f"{close_price:.2f}", "3", "0.00", "0.00", "10.00", "10 010.00", "tp"],
        ]
        path = self.root / name
        path.write_text(report_html(deals, inputs), encoding="utf-8")
        return path

    def write_telemetry(self, name="tester_execution.csv", intended=100.0, executed=100.0, stop=97.8, target=103.2):
        path = self.root / name
        header = "time,row_type,event,symbol,magic,order,deal,position_id,order_type,volume,intended_price,executed_price,slippage_points,spread_points,stop,tp,retcode,retcode_description,comment,extra\n"
        attempt = (
            "2024.01.01 03:45:02,attempt,trend pullback,XAUUSD,90241001,2,2,,buy,0.01,"
            f"{intended},{executed},0.0,12.0,{stop},{target},,,MoneyMore,opened=true;mode=adaptive\n"
        )
        transaction = (
            "2024.01.01 03:45:02,transaction,deal_buy,XAUUSD,90241001,2,2,777,buy,0.01,"
            f"{intended},{executed},0.0,12.0,{stop},{target},,,MoneyMore,mode=adaptive\n"
        )
        path.write_text(header + attempt + transaction, encoding="latin-1")
        return path

    def test_parse_report_extracts_settings_inputs_and_deals(self):
        path = self.write_report()
        parsed = parse_tester_report(path)
        self.assertEqual(parsed["symbol"], "XAUUSD")
        self.assertEqual(parsed["timeframe"], "M15")
        self.assertEqual(len(parsed["deals"]), 2)
        self.assertEqual(parsed["inputs"]["InpAtrStopMult"], "2.2")
        self.assertEqual(parsed["summary"]["History Quality"], "100% real ticks")

    def test_import_joins_telemetry_and_preserves_duplicate_evidence(self):
        report = self.write_report()
        telemetry = self.write_telemetry()
        first = import_tester_report(report, telemetry_path=telemetry)
        self.assertTrue(first["imported"])
        self.assertEqual(first["paired_trips"], 1)
        trip = db.rows("SELECT * FROM tester_round_trips WHERE run_id=?", (first["run_id"],))[0]
        self.assertEqual(trip["stop_price"], 97.8)
        self.assertEqual(trip["target_price"], 103.2)
        payload = json.loads(trip["payload"])
        self.assertEqual(payload["position_id_from_telemetry"], "777")
        duplicate = import_tester_report(report, telemetry_path=telemetry)
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(duplicate["run_id"], first["run_id"])

    def insert_bars_for_validation(self):
        count = 45
        timeframe = "M15"
        timestamps = pd.date_range("2024-01-01T00:00:00Z", periods=count, freq="15min", tz="UTC")
        records = []
        for timestamp in timestamps:
            records.append({
                "source": "mt5", "symbol": "XAUUSD", "source_symbol": "XAUUSD", "timeframe": timeframe,
                "timestamp": timestamp.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "open": 100.0, "high": 100.2, "low": 99.8, "close": 100.0,
                "spread_price": 0.0, "spread_points": 0.0, "point_size": 0.01,
                "spread_provenance": "observed",
            })
        return timestamps, records

    def test_overlapping_report_positions_are_stored_but_not_simulator_evaluable(self):
        inputs = {"InpAtrStopMult": "2.2", "InpAtrTargetMult": "3.2"}
        deals = [
            ["2024.01.01 10:00:00", "2", "XAUUSD", "buy", "in", "0.01", "100.00", "2", "0.00", "0.00", "0.00", "10 000.00", "MoneyMore"],
            ["2024.01.01 10:15:00", "4", "XAUUSD", "buy", "in", "0.01", "101.00", "4", "0.00", "0.00", "0.00", "10 000.00", "MoneyMore"],
            ["2024.01.01 10:30:00", "5", "XAUUSD", "sell", "out", "0.01", "102.00", "5", "0.00", "0.00", "10.00", "10 010.00", "tp"],
        ]
        report = self.root / "overlap.htm"
        report.write_text(report_html(deals, inputs), encoding="utf-8")
        imported = import_tester_report(report)
        self.assertEqual(imported["paired_trips"], 1)
        self.assertEqual(imported["pairing_warnings"]["ambiguous_pairings"], 1)
        validation = validate_tester_run(imported["run_id"])
        self.assertEqual(validation["matched_trips"], 0)
        self.assertEqual(validation["skipped_trips"], 1)
        self.assertIn("ambiguous report pairing", validation["sample_skips"][0]["skip_reason"])


    def test_tester_round_trip_is_validated_against_simulator(self):
        timestamps, records = self.insert_bars_for_validation()
        frame = pd.DataFrame(records)
        frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True)
        atr_frame = ensure_atr_column(frame, "atr_14")
        decision_index = 20
        entry_index = decision_index + 1
        entry = 100.0
        atr = float(atr_frame.iloc[decision_index]["atr_14"])
        stop = entry - atr * 2.2
        target = entry + atr * 2.2
        records[entry_index + 1].update({
            "open": entry + atr,
            "high": target + 0.1,
            "low": entry + atr,
            "close": target + 0.05,
        })
        upsert_market_bars(records)

        entry_utc = timestamps[entry_index] + pd.Timedelta(seconds=2)
        exit_utc = timestamps[entry_index + 1] + pd.Timedelta(minutes=2)
        open_server = entry_utc + pd.Timedelta(hours=2)
        close_server = exit_utc + pd.Timedelta(hours=2)
        report = self.write_report(
            open_time=open_server.strftime("%Y.%m.%d %H:%M:%S"),
            close_time=close_server.strftime("%Y.%m.%d %H:%M:%S"),
            open_price=entry,
            close_price=target,
        )
        telemetry = self.write_telemetry(stop=stop, target=target)
        imported = import_tester_report(report, telemetry_path=telemetry)
        validation = validate_tester_run(imported["run_id"])
        self.assertEqual(validation["trips_considered"], 1)
        self.assertEqual(validation["matched_trips"], 1)
        self.assertEqual(validation["validation_state"], "insufficient-evidence")
        self.assertEqual(validation["telemetry"]["attempts"], 1)
        self.assertTrue(validation["evidence_quality"]["high_fidelity_telemetry"])
        self.assertEqual(validation["management_event_agreement"]["comparable_trips"], 1)
        comparison = validation["sample_comparisons"][0]
        self.assertLess(comparison["r_error"], 0.02)


    def test_management_event_disagreement_blocks_training_target_permission(self):
        timestamps, records = self.insert_bars_for_validation()
        frame = pd.DataFrame(records)
        frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True)
        atr_frame = ensure_atr_column(frame, "atr_14")
        decision_index = 20
        entry_index = decision_index + 1
        entry = 100.0
        atr = float(atr_frame.iloc[decision_index]["atr_14"])
        stop = entry - atr * 2.2
        target = entry + atr * 2.2
        records[entry_index + 1].update({
            "open": entry + atr,
            "high": target + 0.1,
            "low": entry + atr,
            "close": target + 0.05,
        })
        upsert_market_bars(records)
        entry_utc = timestamps[entry_index] + pd.Timedelta(seconds=2)
        exit_utc = timestamps[entry_index + 1] + pd.Timedelta(minutes=2)
        open_server = entry_utc + pd.Timedelta(hours=2)
        close_server = exit_utc + pd.Timedelta(hours=2)
        report = self.write_report(
            open_time=open_server.strftime("%Y.%m.%d %H:%M:%S"),
            close_time=close_server.strftime("%Y.%m.%d %H:%M:%S"),
            open_price=entry,
            close_price=target,
        )
        telemetry = self.write_telemetry(stop=stop, target=target)
        with telemetry.open("a", encoding="latin-1") as handle:
            handle.write(
                "2024.01.01 03:46:00,stop-modification,trailing stop,XAUUSD,90241001,,,777,buy,0.01,"
                f"{entry},{entry + 0.2},0.0,12.0,{entry + 0.2},{target},,,MoneyMore,mode=adaptive\n"
            )
        imported = import_tester_report(report, telemetry_path=telemetry)
        validation = validate_tester_run(imported["run_id"], min_matched=1)
        self.assertEqual(validation["matched_trips"], 1)
        self.assertEqual(validation["validation_state"], "failed-tolerance-check")
        self.assertFalse(validation["training_target_allowed"])
        self.assertEqual(validation["management_event_agreement"]["agreement_rate"], 0.0)
        self.assertIn("management-event agreement", validation["failures"][-1])



if __name__ == "__main__":
    unittest.main()
