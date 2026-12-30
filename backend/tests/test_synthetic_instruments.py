import unittest

from backend.app.services.synthetic_instruments import (
    classify_symbol,
    is_synthetic_symbol,
    symbols_profile,
)


class ClassifyDeriv(unittest.TestCase):
    def test_volatility_index(self):
        info = classify_symbol("Volatility 75 Index")
        self.assertIsNotNone(info)
        self.assertEqual(info.provider, "deriv")
        self.assertEqual(info.family, "volatility")
        self.assertFalse(info.spike_driven)

    def test_volatility_1s(self):
        info = classify_symbol("Volatility 75 (1s) Index")
        self.assertIsNotNone(info)
        self.assertEqual(info.family, "volatility_hf")
        self.assertTrue(info.needs_sub_bar_resolution)

    def test_boom_crash(self):
        boom = classify_symbol("Boom 1000 Index")
        crash = classify_symbol("Crash 500 Index")
        self.assertEqual(boom.family, "boom")
        self.assertEqual(boom.directional_bias, "up")
        self.assertEqual(crash.family, "crash")
        self.assertEqual(crash.directional_bias, "down")
        self.assertTrue(boom.spike_driven)
        self.assertTrue(crash.needs_sub_bar_resolution)

    def test_jump_dex_range(self):
        self.assertEqual(classify_symbol("Jump 50 Index").family, "jump")
        self.assertEqual(classify_symbol("DEX 600 UP Index").family, "dex")
        self.assertEqual(classify_symbol("Range Break 200 Index").family, "range_break")

    def test_step_families(self):
        self.assertEqual(classify_symbol("Step Index").family, "step")
        self.assertEqual(classify_symbol("Multi Step 2 Index").family, "multi_step")
        self.assertEqual(classify_symbol("Skew Step 4 Index Down").family, "skew_step")
        self.assertTrue(classify_symbol("Step Index").fixed_step)

    def test_switch_and_misc(self):
        self.assertEqual(classify_symbol("Drift Switch Index 10").family, "drift_switch")
        self.assertEqual(classify_symbol("Volatility Switch Index").family, "volatility_switch")
        self.assertEqual(classify_symbol("Daily Reset Bullish Market Index").family, "daily_reset")
        self.assertEqual(classify_symbol("USD Basket").family, "basket")


class ClassifyWeltrade(unittest.TestCase):
    def test_painx_gainx(self):
        painx = classify_symbol("PainX 400")
        gainx = classify_symbol("GainX 999")
        self.assertEqual(painx.provider, "weltrade")
        self.assertEqual(painx.family, "painx")
        self.assertEqual(painx.directional_bias, "up")
        self.assertEqual(gainx.family, "gainx")
        self.assertEqual(gainx.directional_bias, "down")

    def test_vol_and_flip(self):
        self.assertEqual(classify_symbol("FX Vol.20").family, "fx_vol")
        self.assertEqual(classify_symbol("SFX Vol.30").family, "sfx_vol")
        self.assertTrue(classify_symbol("SFX Vol.30").spike_driven)
        self.assertEqual(classify_symbol("FlipX").family, "flipx")
        self.assertTrue(classify_symbol("FlipX").fixed_step)


class RejectOrdinary(unittest.TestCase):
    def test_ordinary_symbols_rejected(self):
        for symbol in ("XAUUSD", "EURUSD", "USDJPY", "AAPL", "US30", "USTEC", "COPPER", "BITX"):
            self.assertIsNone(classify_symbol(symbol), symbol)
            self.assertFalse(is_synthetic_symbol(symbol), symbol)


class SymbolsProfile(unittest.TestCase):
    def test_profile_marks_synthetic_and_notes(self):
        result = symbols_profile(["XAUUSD", "Volatility 75 Index"])
        self.assertFalse(result["symbols"]["XAUUSD"]["synthetic"])
        self.assertTrue(result["symbols"]["Volatility 75 Index"]["synthetic"])
        self.assertEqual(result["symbols"]["Volatility 75 Index"]["family"], "volatility")
        self.assertTrue(result["notes"])

    def test_empty(self):
        self.assertEqual(symbols_profile([]), {"symbols": {}, "notes": []})


if __name__ == "__main__":
    unittest.main()
