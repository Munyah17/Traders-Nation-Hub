import unittest

import pandas as pd

from backend.app.services.ea_management_labels import (
    EAManagementSpec,
    SCALP_LABEL_V3,
    derive_session_end_timestamps,
    ea_management_outcomes_v3,
)
from backend.app.services.scalp_training import ScalpCostModel


def frame(rows, start="2024-01-01T20:00:00Z"):
    timestamps = pd.date_range(start, periods=len(rows), freq="5min", tz="UTC")
    data = {
        "timestamp": timestamps,
        "open": [row[0] for row in rows],
        "high": [row[1] for row in rows],
        "low": [row[2] for row in rows],
        "close": [row[3] for row in rows],
        "atr_14": [1.0] * len(rows),
        "spread_price": [row[4] if len(row) > 4 else 0.0 for row in rows],
        "point_size": [0.01] * len(rows),
    }
    return pd.DataFrame(data)


def spec(**overrides):
    values = dict(
        stop_atr_mult=2.0,
        target_atr_mult=5.0,
        max_bars=4,
        expected_bar_minutes=5.0,
        break_even_buffer_points=10.0,
        flatten_before_session_end_minutes=0.0,
        no_entry_before_session_end_minutes=0.0,
    )
    values.update(overrides)
    return EAManagementSpec(**values)


class EAManagementLabelTests(unittest.TestCase):
    def test_break_even_lock_improves_next_bar_stop(self):
        data = frame([
            (99.0, 99.5, 98.5, 99.0),
            (100.0, 100.8, 99.9, 100.4),
            (100.4, 101.3, 100.2, 101.0),
            (101.0, 101.1, 100.05, 100.2),
            (100.2, 100.3, 100.0, 100.1),
            (100.1, 100.2, 99.9, 100.0),
            (100.0, 100.1, 99.8, 99.9),
        ])
        result = ea_management_outcomes_v3(data, 1, spec(), ScalpCostModel(0.0, 0.0, 0.0, 100.0))
        first = result.iloc[0]
        self.assertEqual(first["hit"], "stop")
        self.assertEqual(first["stop_kind"], "managed-stop")
        self.assertTrue(first["break_even_triggered"])
        self.assertAlmostEqual(first["exit_price"], 100.1)
        self.assertAlmostEqual(first["net_r"], 0.05)

    def test_trailing_stop_uses_favorable_extreme_ratchet(self):
        data = frame([
            (99.0, 99.5, 98.5, 99.0),
            (100.0, 101.15, 99.9, 101.1),
            (101.1, 102.0, 101.2, 102.0),
            (102.0, 102.1, 100.5, 101.8),
            (101.8, 102.0, 101.4, 101.6),
            (101.6, 101.8, 101.2, 101.4),
            (101.4, 101.5, 101.0, 101.2),
        ])
        result = ea_management_outcomes_v3(data, 1, spec(use_break_even=False, trail_distance_atr=1.0), ScalpCostModel(0.0, 0.0, 0.0, 100.0))
        first = result.iloc[0]
        self.assertTrue(first["trailing_activated"])
        self.assertEqual(first["stop_kind"], "managed-stop")
        self.assertAlmostEqual(first["exit_price"], 101.0)
        self.assertAlmostEqual(first["net_r"], 0.5)

    def test_trailing_trigger_without_stop_improvement_is_not_counted_as_activation(self):
        data = frame([
            (99.0, 99.5, 98.5, 99.0),
            (100.0, 101.15, 99.9, 101.1),
            (101.1, 102.2, 101.1, 101.2),
            (101.2, 101.3, 100.0, 101.1),
            (101.1, 101.2, 100.8, 101.0),
            (101.0, 101.1, 100.7, 100.9),
        ])
        result = ea_management_outcomes_v3(
            data,
            1,
            spec(trail_trigger_atr=1.0, trail_distance_atr=2.2, break_even_trigger_atr=1.0),
            ScalpCostModel(0.0, 0.0, 0.0, 100.0),
        )
        first = result.iloc[0]
        self.assertTrue(first["break_even_triggered"])
        self.assertFalse(first["trailing_activated"])


    def test_break_even_trigger_uses_previously_closed_bar_atr(self):
        data = frame([
            (99.0, 99.5, 98.5, 99.0),
            (100.0, 100.5, 99.9, 100.4),
            (100.4, 101.0, 99.9, 100.7),
            (100.7, 101.5, 100.7, 101.0),
            (101.0, 101.0, 100.45, 100.7),
            (100.7, 100.8, 100.6, 100.7),
        ])
        data.loc[data.index[1], "atr_14"] = 2.0
        result = ea_management_outcomes_v3(
            data,
            1,
            spec(break_even_trigger_atr=1.0, use_trailing=False),
            ScalpCostModel(0.0, 0.0, 0.0, 100.0),
        )
        first = result[result["bar_index"] == 1].iloc[0]
        self.assertTrue(first["break_even_triggered"])
        self.assertAlmostEqual(first["exit_price"], 100.5)

    def test_short_stop_trigger_uses_exit_side_ask_approximation(self):
        rows = [
            (99.0, 99.5, 98.5, 99.0, 0.2),
            (100.0, 100.9, 99.7, 100.2, 0.2),
            (100.2, 100.4, 99.8, 100.0, 0.2),
            (100.0, 100.2, 99.6, 99.8, 0.2),
            (99.8, 100.0, 99.4, 99.6, 0.2),
            (99.6, 99.8, 99.2, 99.4, 0.2),
        ]
        result = ea_management_outcomes_v3(
            frame(rows),
            -1,
            spec(stop_atr_mult=1.0, use_break_even=False, use_trailing=False),
            ScalpCostModel(0.0, 0.0, 0.0, 100.0),
        )
        first = result.iloc[0]
        self.assertEqual(first["hit"], "stop")
        self.assertAlmostEqual(first["exit_price"], 101.0)
        self.assertAlmostEqual(first["spread_price"], 0.2)
        self.assertEqual(first["spread_provenance"], "observed")

    def test_same_bar_management_trigger_and_reversal_is_explicitly_ambiguous(self):
        data = frame([
            (99.0, 99.5, 98.5, 99.0),
            (100.0, 101.2, 99.9, 101.2),
            (101.2, 101.3, 100.05, 100.3),
            (100.3, 100.4, 100.0, 100.1),
            (100.1, 100.2, 99.9, 100.0),
            (100.0, 100.1, 99.8, 99.9),
            (99.9, 100.0, 99.7, 99.8),
        ])
        result = ea_management_outcomes_v3(data, 1, spec(), ScalpCostModel(0.0, 0.0, 0.0, 100.0))
        first = result.iloc[0]
        self.assertEqual(first["hit"], "ambiguous-intrabar")
        self.assertEqual(first["outcome_state"], "ambiguous")
        self.assertFalse(bool(first["evaluable"]))
        self.assertEqual(first["ambiguous_reason"], "management-stop-order-unknown-within-ohlc-bar")
        self.assertTrue(pd.isna(first["net_r"]))
        self.assertEqual(result.attrs["ambiguous_intrabar"], 1)

    def test_session_flatten_exits_before_data_derived_session_end(self):
        rows = [
            (99.0, 99.5, 98.5, 99.0),
            (100.0, 100.5, 99.8, 100.2),
            (100.2, 100.6, 100.0, 100.4),
            (100.4, 100.8, 100.2, 100.6),
            (100.6, 101.0, 100.4, 100.8),
            (101.0, 101.2, 100.8, 101.0),
            (101.0, 101.2, 100.8, 101.0),
        ]
        data = frame(rows, start="2024-01-01T22:25:00Z")
        data.loc[6, "timestamp"] = pd.Timestamp("2024-01-02T00:30:00Z")
        result = ea_management_outcomes_v3(
            data,
            1,
            spec(max_bars=6, use_break_even=False, use_trailing=False, flatten_before_session_end_minutes=5.0),
            ScalpCostModel(0.0, 0.0, 0.0, 100.0),
        )
        first = result.iloc[0]
        self.assertEqual(first["hit"], "session-flatten")
        self.assertEqual(first["exit_bar_index"], 5)
        self.assertAlmostEqual(first["exit_price"], 101.0)

    def test_provided_session_table_overrides_bar_gap_inference(self):
        rows = [
            (99.0, 99.5, 98.5, 99.0),
            (100.0, 100.5, 99.8, 100.2),
            (100.2, 100.6, 100.0, 100.4),
            (100.4, 100.8, 100.2, 100.6),
            (100.6, 101.0, 100.4, 100.8),
            (101.0, 101.2, 100.8, 101.0),
            (101.0, 101.2, 100.8, 101.0),
        ]
        data = frame(rows, start="2024-01-01T20:00:00Z")
        session_ends = [None] * len(data)
        session_ends[2] = data.loc[2, "timestamp"] + pd.Timedelta(minutes=5)
        result = ea_management_outcomes_v3(
            data,
            1,
            spec(max_bars=6, use_break_even=False, use_trailing=False, flatten_before_session_end_minutes=5.0),
            ScalpCostModel(0.0, 0.0, 0.0, 100.0),
            session_end_timestamps=session_ends,
            session_end_provenance="broker-session-table",
        )
        first = result.iloc[0]
        self.assertEqual(first["hit"], "session-flatten")
        self.assertEqual(first["exit_bar_index"], 2)
        self.assertEqual(first["session_end_provenance"], "broker-session-table")
        self.assertEqual(result.attrs["session_end_provenance"], "broker-session-table")

    def test_unflattened_horizon_gap_is_skipped_not_fabricated(self):
        rows = [(100.0, 100.4, 99.8, 100.1) for _ in range(7)]
        data = frame(rows, start="2024-01-01T22:25:00Z")
        data.loc[6, "timestamp"] = pd.Timestamp("2024-01-02T00:30:00Z")
        result = ea_management_outcomes_v3(
            data,
            1,
            spec(max_bars=6, use_break_even=False, use_trailing=False),
            ScalpCostModel(0.0, 0.0, 0.0, 100.0),
        )
        self.assertTrue(result.empty)
        self.assertEqual(result.attrs["skipped_horizon_gap"], 1)
        self.assertEqual(result.attrs["label_version"], SCALP_LABEL_V3)

    def test_session_end_derivation_uses_last_bar_before_large_gap(self):
        timestamps = pd.Series(pd.date_range("2024-01-01T22:30:00Z", periods=3, freq="5min", tz="UTC").tolist() + [pd.Timestamp("2024-01-02T00:30:00Z")])
        ends = derive_session_end_timestamps(timestamps, expected_bar_minutes=5.0)
        self.assertEqual(ends[2], pd.Timestamp("2024-01-01T22:45:00Z"))
        self.assertEqual(ends[3], pd.Timestamp("2024-01-02T00:35:00Z"))


if __name__ == "__main__":
    unittest.main()
