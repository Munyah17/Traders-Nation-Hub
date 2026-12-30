import os
import tempfile
import unittest
from pathlib import Path

from backend.app.services.execution_analytics import EXECUTION_FILE_NAME, execution_telemetry, parse_execution_lines


class ExecutionTelemetryTests(unittest.TestCase):
    def test_stop_modification_and_exit_rows_are_ingested(self):
        header = "time,row_type,event,symbol,magic,order,deal,position_id,order_type,volume,intended_price,executed_price,slippage_points,spread_points,stop,tp,retcode,retcode_description,comment,extra"
        rows = [
            header,
            '2026.01.01 10:00:00,stop-modification,break-even lock,XAUUSD,1,,,777,buy,0.01,2400.00,2400.20,,22.0,2400.20,2410.00,10009,done,MM,"mode=scalp;control_version=3;previous_stop=2400.00;new_stop=2400.20;trigger_price=2402.00"',
            '2026.01.01 10:05:00,stop-modification,trailing stop,XAUUSD,1,,,777,buy,0.01,2400.20,2401.00,,23.0,2401.00,2410.00,10009,done,MM,"mode=scalp;control_version=3;previous_stop=2400.20;new_stop=2401.00;trigger_price=2402.60"',
            '2026.01.01 10:20:00,exit-intent,scalp session-end flatten,XAUUSD,1,,,777,buy,0.01,2400.00,2401.50,,21.0,2401.00,2410.00,,EA requested protective close,MM,"mode=scalp;control_version=3;minutes_to_session_end=4"',
        ]
        parsed = parse_execution_lines(rows)
        self.assertEqual(len(parsed), 3)
        self.assertEqual(parsed[0]["row_type"], "stop-modification")
        self.assertEqual(parsed[0]["extra_fields"]["new_stop"], "2400.20")

        with tempfile.TemporaryDirectory() as tempdir:
            Path(tempdir, EXECUTION_FILE_NAME).write_text("\n".join(rows) + "\n", encoding="latin-1")
            old_root = os.environ.get("MT5_FILES_ROOT")
            os.environ["MT5_FILES_ROOT"] = tempdir
            try:
                report = execution_telemetry()
            finally:
                if old_root is None:
                    os.environ.pop("MT5_FILES_ROOT", None)
                else:
                    os.environ["MT5_FILES_ROOT"] = old_root
        self.assertTrue(report["available"])
        self.assertEqual(report["summary"]["stop_modifications"], 2)
        self.assertEqual(report["summary"]["break_even_locks"], 1)
        self.assertEqual(report["summary"]["trailing_stop_updates"], 1)
        self.assertEqual(report["summary"]["exit_intents"], 1)
        self.assertEqual(report["summary"]["exit_events"][0]["reason"], "scalp session-end flatten")
        self.assertEqual(len(report["latest_stop_modifications"]), 2)
        self.assertEqual(len(report["latest_exit_intents"]), 1)


if __name__ == "__main__":
    unittest.main()
