import tempfile
import unittest
from pathlib import Path

import pandas as pd

import backend.app.db as db
from backend.app.services.symbol_sessions import import_symbol_sessions_file, latest_symbol_session_rows, session_end_timestamps


class SymbolSessionTests(unittest.TestCase):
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

    def write_sessions(self, rows, name="MoneyMore_symbol_sessions.csv"):
        path = self.root / name
        header = "symbol,day_of_week,session_index,session_type,start_seconds,end_seconds,start_time,end_time,broker_server,broker_company,account_login,server_timezone_model,server_time\n"
        lines = []
        for row in rows:
            lines.append(
                f"XAUUSD,{row[0]},{row[1]},{row[2]},{row[3]},{row[4]},01:00,23:00,MetaQuotes-Demo,MetaQuotes Ltd.,123,eu-dst,2024.01.02 00:00:00"
            )
        path.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
        return path

    def test_import_is_batch_insert_only_and_latest_rows_are_available(self):
        rows = [(day, 0, "trade", 3600, 23 * 3600) for day in range(1, 6)]
        path = self.write_sessions(rows)
        first = import_symbol_sessions_file(path)
        second = import_symbol_sessions_file(path)
        self.assertEqual(first["rows_inserted"], 5)
        self.assertEqual(second["rows_inserted"], 0)
        stored = latest_symbol_session_rows("XAUUSD")
        self.assertEqual(len(stored), 5)
        self.assertEqual(stored[0]["server_timezone_model"], "eu-dst")

    def test_session_end_uses_broker_server_time_and_dst_model(self):
        rows = [(day, 0, "trade", 3600, 23 * 3600) for day in range(1, 6)]
        stored = [
            {
                "day_of_week": row[0], "session_index": row[1], "session_type": row[2],
                "start_seconds": row[3], "end_seconds": row[4], "server_timezone_model": "eu-dst",
            }
            for row in rows
        ]
        winter, winter_meta = session_end_timestamps([pd.Timestamp("2024-01-01T12:00:00Z")], stored)
        summer, summer_meta = session_end_timestamps([pd.Timestamp("2024-07-01T12:00:00Z")], stored)
        self.assertEqual(winter[0], pd.Timestamp("2024-01-01T21:00:00Z"))
        self.assertEqual(summer[0], pd.Timestamp("2024-07-01T20:00:00Z"))
        self.assertEqual(winter_meta["provenance"], "broker-session-table")
        self.assertEqual(summer_meta["trade_rows"], 5)

    def test_midnight_continuous_week_sessions_merge_to_friday_close(self):
        stored = [
            {
                "day_of_week": day, "session_index": 0, "session_type": "trade",
                "start_seconds": 0, "end_seconds": 86400, "server_timezone_model": "fixed",
            }
            for day in range(1, 6)
        ]
        ends, meta = session_end_timestamps(
            [pd.Timestamp("2024-01-03T12:00:00Z")],
            stored,
            server_timezone_model="fixed",
            fixed_gmt_offset_hours=2,
        )
        self.assertEqual(ends[0], pd.Timestamp("2024-01-05T22:00:00Z"))
        self.assertEqual(meta["timestamps_inside_trade_sessions"], 1)

    def test_overnight_session_end_crosses_midnight(self):
        stored = [{
            "day_of_week": 1, "session_index": 0, "session_type": "trade",
            "start_seconds": 22 * 3600, "end_seconds": 2 * 3600,
            "server_timezone_model": "fixed",
        }]
        ends, _meta = session_end_timestamps(
            [pd.Timestamp("2024-01-01T21:30:00Z")],
            stored,
            server_timezone_model="fixed",
            fixed_gmt_offset_hours=2,
        )
        self.assertEqual(ends[0], pd.Timestamp("2024-01-02T00:00:00Z"))


if __name__ == "__main__":
    unittest.main()
