# MT5 data-depth audit and training-pipeline design

Audit run: 2026-12-27, terminal build 6416, server **MetaQuotes-Demo** (demo, USD, 1:100, hedging).
Symbols audited: XAUUSD and EURUSD. Raw output: `tester_runs/data_audit/MoneyMore_data_audit.txt`.
Reproduce with `python tools/run_mt5_data_audit.py --symbols XAUUSD,EURUSD`.

Everything below describes this demo server only. History depth, tick depth, spreads and
contract terms are broker-specific, so the audit must be rerun on the broker and account
type that will be traded before any training window is fixed.

## 1. Audit results

### Candle depth

| Symbol | Server first date | M1 bars returned (21-year request) | First M1 bar | Other timeframes |
|---|---|---|---|---|
| XAUUSD | 2004-06-11 | 6,927,338 | 2005-12-12 | M5 to MN1 all cover the same 21 years |
| EURUSD | 1971-01-04 | 7,694,199 | 2005-12-12 | M5 to MN1 all cover the same 21 years |

The first M1 bar equals the start of the 21-year request, so M1 depth is at least 21 years.
How much older M1 the server holds was not measured.

### M1 quality by era

| Era | XAUUSD | EURUSD |
|---|---|---|
| 2006-2007 | Thin: 166k-242k bars/year against about 350k normal; 4,600-8,900 gaps of 5-60 min per year | 79 gaps of 5-60 min in 2006, 1,208 in 2007; spread field is a constant 20 points |
| 2008-2012 | 310-650 gaps of 5-60 min per year | 1-387 gaps per year; spread becomes variable in 2009 |
| 2013-2026 | Clean: 0-46 gaps of 5-60 min per year | Clean: 0-113 gaps per year |

Gaps longer than 3 days occur 0-3 times a year; the largest each year falls at Christmas, New Year or Easter.

### Spread coverage in the M1 bars

| Symbol | Finding |
|---|---|
| XAUUSD | Spread is 0 on every bar through 2009 and on 85% of 2010. Usable from 2011. Yearly mean: 66 points in 2011, 21-23 in 2018-2020, 7-9 in 2021-2023, 11-18 in 2024-2026 |
| EURUSD | 2005-2008 is a placeholder constant. 2021-2023 and 2026 show 57-70% of bars with spread 0, which is not credible as a trading cost |

The bar spread field is therefore not a reliable cost source on this server. Costs must come from ticks.

### Real-tick depth

| Symbol | Coverage |
|---|---|
| XAUUSD | Earliest tick 2019-01-02. Tick files exist for 2019-01 to 2020-12 (small: 4-20 MB/month) and 2025-05 to 2026-12. **No ticks 2021-01 to 2025-04** (sample weeks in 2023, 2024 and Jan 2025 returned 0 ticks). Jul 2025 sample week: 0.39M ticks. Dense from 2025-12 (35-76 MB/month; 2.8M-4.0M ticks per sample week in 2026) |
| EURUSD | Monthly tick files are continuous from 2015-06 to 2026-12. The run timed out while still downloading older months, so the earliest tick and the tick-spread statistics were not captured |

All sampled XAUUSD ticks carry bid and ask, none carry a last price, and none have a zero or negative spread.

XAUUSD tick spread, in points (1 point = 0.01 USD):

| Sample | Median | 95th pct | 99th pct | Max |
|---|---|---|---|---|
| 15-21 Jul 2025 | 16 | 17 | 18 | 143 |
| 15-21 Jan 2026 | 17 | 23 | 27 | 167 |
| 15-21 Jul 2026 | 29 | 46 | 57 | 5,902 |
| 22-25 Dec 2026 | 15 | 23 | 77 | 2,716 |

Strategy Tester model 4 generates ticks from M1 wherever real ticks are missing. For XAUUSD
that means a test window reaching back before 2025-12 is not a full real-tick test,
and 2021-01 to 2025-04 has no real ticks at all.

### Server time

- Server clock was GMT+2 at the time of the audit (winter).
- From 2012 the first bar of the week is at the same server hour in January and July
  (XAUUSD Monday 01:00, EURUSD Monday 00:00). That is consistent with a server clock that
  follows US daylight saving (GMT+2 winter, GMT+3 summer); the summer offset itself was not measured.
- The last Friday bar is one hour earlier in some sampled months (XAUUSD 2006-2010, EURUSD 2007-2009 and parts of
  2010-2014), so check session features built on server time before using data older than 2015.

### Contract specifications

| Field | XAUUSD | EURUSD |
|---|---|---|
| Contract size | 100 | 100,000 |
| Digits / point | 2 / 0.01 | 5 / 0.00001 |
| Tick size / tick value | 0.01 / 1.00 USD | 0.00001 / 1.00 USD |
| Volume min / step / max | 0.01 / 0.01 / 100 | 0.01 / 0.01 / 500 |
| Stops level / freeze level | 0 / 0 | 0 / 0 |
| Execution | Market, floating spread | Market, floating spread |
| Swap long / short (points) | -12.6 / -4.6 | -0.7 / -1.0 |
| Trade session (server time) | Mon-Fri 00:00-23:00 | Mon-Fri 24h |

### Commission

MT5 does not expose commission as a symbol property. The account has no deals in its history,
so no commission could be observed. Commission stays an explicit assumption in `ScalpCostModel`
until real deals exist on the target account; the audit script reports it from deal history once they do.

## 2. Which window suits which trading style (on this data)

| Window | Scalping (M1/M5, tick-sensitive) | Swing (H1-D1) | Event trading |
|---|---|---|---|
| 1 year | The only window with dense XAUUSD real ticks (2025-12 onward). Use it for tick-accurate labels and all tester verdicts. Too few regimes to train on alone | Too short | About 12 NFP releases: far too few |
| 2 years | Bars are clean, but the older year has sparse or no XAUUSD ticks, so labels fall back to M1 bars | Too short | Too few events |
| 5 years | Best training window for M1-bar labels with stressed costs. Most of it has no XAUUSD real ticks, so results are approximate | Minimum useful | About 60 NFP releases: coarse rules only |
| 10 years | Regime and stress context, not the main training distribution. XAUUSD bar spreads were 2-3 times wider before 2021 | Good core window | Usable when paired with actual/forecast/previous/revision history |
| 15 years | Stress only. 2011-2012 spreads do not resemble today | Good | Good with calendar history |
| 20 years | Not appropriate: 2005-2010 has no XAUUSD spread data and thousands of gaps | D1/H4 only, as stress context | Price history exists; the calendar data is the limit, not MT5 |

## 3. Pipeline design

| Stage | Design | State in the repo |
|---|---|---|
| Audit | `MoneyMoreDataAudit.mq5` + `tools/run_mt5_data_audit.py`, rerun per broker | Done |
| Extraction | MQL5 export scripts write bars and ticks to `MQL5\Files`; Python ingests them. This keeps one path that works without the `MetaTrader5` Python package (not installed here, Python 3.15.2) | Bars: `MoneyMoreExportBars.mq5`, `mt5_bars.py`. Ticks: not built |
| Features | Closed-bar features only, with session and time features in server time | `training_pipeline.py` |
| Labels | Cost-aware triple barrier. With ticks: walk the tick path, long exits on bid and short exits on ask, spread taken from the ticks. With M1 bars only: when stop and target fall in the same bar, count the stop first | Bar-based labels in `scalp_training.py`. Tick-path labels not built |
| Validation | Walk-forward in time order, purge gap of at least the maximum trade lifetime, embargo after each test block, threshold and calibration fitted on training data only | `scalp_training.py` |
| Stress | Re-net every trade at 1.5x and 2x slippage, and at the 95th-percentile tick spread from the audit (17-46 points for XAUUSD) | Slippage stress exists; spread-percentile stress not built |
| Export | Fit the final model once, convert to ONNX, store with its feature list, threshold, training window and data hash | Not built. `onnx` and `skl2onnx` are not installed, and their support for Python 3.15 is unverified |
| EA inference | EA loads the ONNX file, rebuilds the same features on the closed bar, and uses the output only as a gate. All hard risk limits stay in the EA | Not built |
| Tester validation | Model 4 on a window with real ticks only (XAUUSD: 2025-12 onward), compared trade by trade with the Python simulation | Tester runner exists |
| Forward validation | Demo, then cent account, comparing live fills with simulated fills | `scalp_shadow.py` exists |

### Proposed XAUUSD scalping split

| Block | Period | Purpose |
|---|---|---|
| Stress context | 2013-2020 M1 | Not trained on. Checks that the rule does not collapse in older regimes |
| Training, bar labels | 2021-01 to 2025-11 | Walk-forward folds: train 2-3 years, test the next 3 months, roll |
| Training and test, tick labels | 2025-12 to 2026-09 | Tick-accurate labels and the Strategy Tester comparison |
| Final out-of-sample | After the model is frozen | See the caveat below |

Caveat: `tester_runs/` already holds EA runs on 2026-05-01 to 2026-06-24 and 2026-12-01 to
2026-12-20, plus 18-month baselines. Those dates have been looked at, so they cannot serve as
an untouched holdout. The clean final out-of-sample period is data that does not exist yet:
freeze the model, then judge it on the following 2-3 months of demo trading.

## 4. Limits of this audit

- Only XAUUSD and EURUSD were audited, on a demo server.
- The run timed out after 90 minutes during the EURUSD tick download; EURUSD tick results are missing.
- The audit downloaded about 4.7 GB of history into the terminal (`Bases\MetaQuotes-Demo`), leaving 7.6 GB free on C:.
  Auditing more symbols at full depth needs disk space first.
- None of this is evidence that a strategy is profitable.
