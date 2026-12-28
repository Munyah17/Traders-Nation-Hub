# MT5 data-depth audit and training-pipeline design

Audit run: 2026-12-27, terminal build 6416, server **MetaQuotes-Demo** (demo, USD, 1:100, hedging).
Symbols audited at full depth: XAUUSD and EURUSD (sections 1-4). 50 symbols in low-disk mode (section 4). Raw output: `tester_runs/data_audit/MoneyMore_data_audit.txt`.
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
  (XAUUSD Monday 01:00, EURUSD Monday 00:00). Those two months alone do **not** identify which
  DST calendar the server follows, because both US and EU DST are in the same state for most of
  those months.
- Follow-up transition-week analysis on the imported XAUUSD series is consistent with an EU-DST
  server clock (GMT+2 winter, GMT+3 summer) and a New-York-anchored market open: the corrected UTC
  weekly open is 22:00 while US DST is active and 23:00 in winter. Treat this as symbol/server-specific
  evidence for MetaQuotes-Demo XAUUSD, not proof for every FX symbol.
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

MT5 does not expose commission as a symbol property. On 2026-12-28 the manually opened XAUUSD demo
position's entry deal showed **0.00 commission**, but no round trip had completed yet, so this is not
confirmation that the account is commission-free. Commission stays an explicit assumption in
`ScalpCostModel` until closed deal history confirms the full round-trip cost; the audit script reports
it from deal history once it exists.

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
| Extraction | MQL5 export scripts write bars and ticks to `MQL5\Files`; Python ingests them. A user-local Python 3.13 install now also has the `MetaTrader5` package, so recent closed bars can be imported directly with `py -3.13 tools/import_mt5_live_bars.py` while the terminal is open; it can page long ranges with `--start-date` because very large terminal copy requests are rejected | Bars: `MoneyMoreExportBars.mq5`, `mt5_bars.py`, `tools/import_mt5_live_bars.py`. Ticks: not built |
| Features | Closed-bar features only, with session and time features in server time | `training_pipeline.py` |
| Labels | Cost-aware triple barrier. With ticks: walk the tick path, long exits on bid and short exits on ask, spread taken from the ticks. With M1 bars only: when stop and target fall in the same bar, count the stop first | Bar-based labels in `scalp_training.py`. Tick-path labels not built |
| Validation | Walk-forward in time order, purge gap of at least the maximum trade lifetime, threshold and calibration fitted on training data only, followed by a frozen-model holdout reserved from the end of the dataset | `scalp_training.py` and the `holdout_bars` scalp-training parameter |
| Stress | Re-net every trade at 1.5x and 2x slippage, and at the 95th-percentile tick spread from the audit (17-46 points for XAUUSD) | Slippage and spread-percentile stress exist in `scalp_training.py`; the strict validation screen requires the supplied high-spread scenario to stay positive |
| Export | Fit the final model once, convert to ONNX, store with its feature list, threshold, training window and data hash | Shadow joblib artifacts now store feature list, thresholds, validation metrics, training scope and data hash; when a holdout is reserved, the shadow artifact is fit only through the pre-holdout boundary so later shadow outcomes remain genuine forward evidence. ONNX export is not built; `onnx` and `skl2onnx` are not installed, and their support for Python 3.15 is unverified |
| EA inference | EA loads the ONNX file, rebuilds the same features on the closed bar, and uses the output only as a gate. All hard risk limits stay in the EA | Not built |
| Tester validation | Model 4 on a window with real ticks only (XAUUSD: 2025-12 onward), compared trade by trade with the Python simulation | Tester runner exists |
| Forward validation | Demo, then cent account, comparing live fills with simulated fills | `scalp_shadow.py` records shadow predictions, refreshes recent MT5 bars on the backend timer when available, and scores closed predictions in R after their barrier horizon; execution remains shadow-only |

### Current XAUUSD broker-data validation status (2026-12-28)

Direct terminal import now stores **99,999 XAUUSD M15 broker bars** from
2022-09-21 02:45 UTC through 2026-12-28 12:45 UTC and **35,198 H1 bars** from
2021-01-03 23:00 UTC through 2026-12-28 12:00 UTC. The M15 request started in 2021,
but the terminal only materialized about 100k M15 bars, so the usable M15 depth is
approximately 4.25 years rather than the full requested window. The rows have no duplicate
timestamps or invalid OHLC rows. Two feature-data defects were corrected during this validation:
XAUUSD real volume is zero on this feed, so training now falls back to tick volume; and sparse
calendar columns below the 20% coverage floor are excluded instead of being carried as mostly-empty features.


The first direct importer incorrectly applied the current winter GMT+2 offset to every historical bar.
Weekend-opening evidence for XAUUSD on MetaQuotes-Demo is consistent with an **EU-DST server clock**
(GMT+2 winter / GMT+3 summer) and a New-York-anchored market open: after correction the first weekly
bar is 22:00 UTC while US DST is active and 23:00 UTC in winter. `tools/import_mt5_live_bars.py` now
uses per-bar DST-aware conversion (`eu-dst` default) and `tools/correct_mt5_import_dst.py` rewrote
77,825 affected M15/H1 rows in the local database after creating a timestamped SQLite backup. Validation
metrics produced before that correction are pipeline evidence only; activation screening must be rerun
on corrected timestamps.

Before the DST correction, the first complete cost-aware M15 screen used the micro-barrier configuration
0.7 ATR stop / 0.8 ATR target / 12-bar time exit, realistic observed-entry costs
(0.17 spread, 0.05 slippage per side, 0 commission pending round-trip confirmation),
five walk-forward folds, a 10,000-bar frozen holdout, and 0.46 spread stress.
Results:

- Walk-forward: 154 trades, 55.8% win rate, **+0.071R expectancy**, profit factor **1.16**.
- 2x slippage stress: still positive but thin, **+0.029R**, profit factor **1.06**.
- 0.46 spread stress: negative, **-0.051R**, profit factor **0.90**; with 2x slippage, **-0.093R**.
- Frozen final holdout (2026-07-20 to 2026-12-28): **zero trades**. The frozen consensus
  abstention thresholds (0.78 long, 0.70 short) were never reached. This is not a losing result,
  but it is also no forward evidence of usefulness.
- Strict validation result: **failed / not activation-eligible**. The apparent walk-forward edge is
  too fragile to spread stress and the model does not currently produce enough high-confidence out-of-sample signals.

Important alignment caveat: that screen validates the pipeline, not the exact production EA.
The current database bot is adaptive M15. The EA's normal adaptive barriers are 2.2/3.2 ATR,
while its micro-scalp mode uses 0.7/0.8 ATR with a 45-minute maximum hold; 12 M15 bars are
three hours. A production activation decision must validate the exact mode and execution logic,
not merely a generic triple-barrier approximation.

A second pre-correction screen moved the width closer to normal adaptive risk (2.2 ATR stop / 3.2 ATR target /
64-bar time exit) while keeping the same walk-forward, costs, stress and holdout. Results:

- Walk-forward: 140 trades, 45.0% win rate, **+0.056R expectancy**, profit factor **1.10**.
- Cost share fell to 5.8% of gross winning profit because the stops are wider.
- 0.46 spread stress remained barely positive: **+0.017R**, profit factor **1.03**.
- Combined spread-stress plus 2x slippage was only **+0.004R**, profit factor **1.007** — effectively zero edge after frictions.
- The distribution was unstable: 129 of 140 out-of-sample trades came from one fold, all were longs,
  short-side consensus produced no executable trades, maximum losing streak was 21, and maximum drawdown was 35.5R.
- Frozen final holdout: **zero trades**. Long consensus threshold 0.72 was never reached and short had no
  consensus threshold.
- Strict validation result: **failed / not activation-eligible**. Wider barriers reduce cost sensitivity,
  but the learned signal remains sparse, one-sided and unstable.

The first shadow inference from this artifact was recorded on the 2026-12-28 12:45 UTC closed bar:
probability long 0.369, probability short 0.412, thresholds 0.72 / unavailable, signal **abstain**,
shadow bias neutral, risk multiplier 0.00. Because it abstained, it creates no hypothetical trade outcome.
That is the intended safety behavior, not evidence of an edge.

### Corrected-timestamp validation result

After the DST correction, the same wide-barrier screen was rerun. A sensitivity run using the old
full-frame median ATR reference produced 279 trades, **-0.145R expectancy** and profit factor **0.779**.
The final methodological run also removed that future-volatility leakage by freezing the ATR reference
on the first 35,000 training rows. That reduced the reference ATR from 3.398 to 1.947 and therefore the
fixed screening barriers from 7.48/10.87 to 4.28/6.22 price units. Results:

- Walk-forward: 394 trades, 42.1% win rate, **-0.0289R expectancy**, profit factor **0.953**,
  total **-11.39R**, maximum losing streak 19, maximum drawdown 41.6R.
- 2x slippage: **-0.0523R**, profit factor **0.917**.
- 0.46 spread stress: **-0.0966R**, profit factor **0.852**; combined spread stress plus 2x slippage
  **-0.120R**, profit factor **0.820**.
- Trade distribution remained unstable: 356 of 394 trades were in one fold, all effective trades were long,
  and three folds produced no trades.
- Frozen final holdout: again **zero trades**; long consensus threshold 0.64 was never reached and short had
  no consensus threshold.
- Strict validation result: **failed / not activation-eligible**. Correcting timestamps did not reveal a
  hidden edge; it weakened the apparent pre-correction result.

The artifact from that run stores data hash `4d97f4c1fd33150ac7cd88febc6217212ba5f9e59d3a271a293ad72887888881`,
but it was created before the final artifact-boundary fix and therefore refit on the full frame. Since validation
failed, it is not a candidate for forward activation. New shadow artifacts are now fit only through the
pre-holdout boundary whenever a holdout is reserved.

Automatic shadow maintenance is operational: it imported the corrected broker series through the
2026-12-28 14:00 UTC closed bar and recorded another abstain/neutral prediction (long 0.374, short 0.388).

Because the necessary bar-level screen fails before costs are even favorable, there is currently no reason to
spend real-tick tester time validating this ML gate as an activation candidate. The next activation candidate
must come from either the deterministic EA logic passing real-tick validation directly or a materially revised,
pre-specified model hypothesis.


Existing Strategy Tester evidence is also insufficient for activation:

| EA evidence | Result | Why it is insufficient |
|---|---|---|
| 18-month adaptive baseline through 2026-12-20 | PF 0.92, net -$594 on $10k | Negative and mostly generated ticks, not a full real-tick test |
| December 2026 adaptive validation | PF 0.72, net -$110 | Negative and the report did not establish real-tick coverage |
| Structure sweep, 2025-06 to 2026-04 | PF 1.15, net +$767 | Sweep/fitted result, mostly generated ticks; cannot be treated as untouched evidence |
| Structure variant, 2026-05-01 to 2026-06-24 | PF 1.04, net +$34, 36 trades | Real ticks reported, but weak edge and too few trades/regimes |

Therefore autonomous trading correctly remains disabled. The minimum activation ladder is:

1. Exact-mode historical screening passes net of costs across walk-forward folds.
2. A frozen pre-holdout twin produces enough holdout trades and remains positive under slippage and audit-spread stress.
3. The exact EA configuration passes model-4 Strategy Tester validation on a dense real-tick window, with journal inspection and risk-size reconciliation.
4. Shadow/demo forward evidence accumulates for at least 2-3 months after the model and EA inputs are frozen.
5. Only then may guarded autonomous demo trading be explicitly enabled, still with the kill switch, spread cap, position cap, daily-loss/drawdown guards, floating-loss shield, and catastrophic floor intact.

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

## 4. Wide audit: 50 symbols in low-disk mode

Run on 2026-12-27 (a Sunday, markets closed) on the same MetaQuotes-Demo server. Raw output:
`tester_runs/data_audit_majors/` and `tester_runs/data_audit_majors2/`. Reproduce with
`python tools/run_mt5_data_audit.py --symbols <list> --bar-days 355 --tick-years 0 --no-earliest-tick`.

Low-disk mode costs about 70 MB per symbol instead of about 2.3 GB. It reports contract specs,
sessions, the server's first candle date, M1 quality for 2026 only, and tick spread for the last
5 days (22-25 Dec 2026, a holiday week). It does not measure how far back real ticks go: MT5
downloads every month between the requested date and today, so that check needs the full tick history.

| Symbol | Group | Server first date | M1 bars 2026 | Zero-spread bars | Gaps 5-60 min | Ticks, 5 days | Tick spread median / p95 / p99 / max (points) | Contract | Tick value USD | Min lot / step | Swap long / short | Monday session |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| EURUSD | Forex | 1971-01-04 | 362,817 | 57% | 4 | 311,656 | 3 / 4 / 4 / 300 | 100000 | 1 | 0.01 / 0.01 | -0.7 / -1 | 24h |
| GBPUSD | Forex | 1993-05-12 | 362,590 | 45% | 7 | 389,001 | 4 / 4 / 5 / 400 | 100000 | 1 | 0.01 / 0.01 | -0.2 / -2.2 | 24h |
| USDJPY | Forex | 1971-01-04 | 362,722 | 45% | 4 | 325,399 | 5 / 8 / 55 / 284 | 100000 | 0.617014 | 0.01 / 0.01 | -0.1 / -0.6 | 24h |
| USDCHF | Forex | 1971-01-04 | 362,689 | 42% | 5 | 547,169 | 4 / 5 / 6 / 383 | 100000 | 1.158413 | 0.01 / 0.01 | 0.1 / -1 | 24h |
| AUDUSD | Forex | 1993-04-27 | 362,751 | 44% | 4 | 235,079 | 4 / 4 / 6 / 183 | 100000 | 1 | 0.01 / 0.01 | 6.3 / -14.8 | 24h |
| USDCAD | Forex | 1993-04-28 | 362,731 | 43% | 5 | 608,247 | 4 / 5 / 5 / 279 | 100000 | 0.696976 | 0.01 / 0.01 | -0.8 / -0.4 | 24h |
| NZDUSD | Forex | 1994-02-01 | 362,724 | 42% | 4 | 373,881 | 4 / 5 / 5 / 252 | 100000 | 1 | 0.01 / 0.01 | 2.8 / -6.7 | 24h |
| EURJPY | Forex | 1993-04-27 | 362,825 | 39% | 4 | 500,367 | 4 / 7 / 7 / 252 | 100000 | 0.617014 | 0.01 / 0.01 | -0.2 / -1.2 | 24h |
| GBPJPY | Forex | 1993-04-19 | 362,753 | 19% | 6 | 270,238 | 9 / 11 / 14 / 483 | 100000 | 0.617014 | 0.01 / 0.01 | 0.3 / -2.2 | 24h |
| EURGBP | Forex | 1993-05-03 | 362,736 | 32% | 5 | 253,275 | 4 / 5 / 7 / 325 | 100000 | 1.27891 | 0.01 / 0.01 | -1.2 / -0.4 | 24h |
| AUDJPY | Forex | 1993-05-17 | 362,728 | 36% | 4 | 587,505 | 6 / 7 / 8 / 329 | 100000 | 0.617014 | 0.01 / 0.01 | 5.6 / -12.8 | 24h |
| EURAUD | Forex | 2004-06-17 | 362,797 | 34% | 4 | 485,490 | 6 / 9 / 13 / 537 | 100000 | 0.65158 | 0.01 / 0.01 | -23.5 / 9.6 | 24h |
| EURCHF | Forex | 1993-04-28 | 362,769 | 28% | 4 | 279,466 | 5 / 6 / 8 / 352 | 100000 | 1.158413 | 0.01 / 0.01 | 0.1 / -1.7 | 24h |
| CADJPY | Forex | 2007-02-12 | 362,766 | 10% | 4 | 519,283 | 9 / 10 / 11 / 502 | 100000 | 0.617014 | 0.01 / 0.01 | -1.1 / -0.9 | 24h |
| CHFJPY | Forex | 1992-02-19 | 362,437 | 25% | 23 | 605,029 | 8 / 12 / 12 / 511 | 100000 | 0.617014 | 0.01 / 0.01 | -0.5 / -0.1 | 24h |
| NZDJPY | Forex | 2007-02-12 | 362,765 | 18% | 4 | 129,332 | 6 / 8 / 20 / 326 | 100000 | 0.617014 | 0.1 / 0.01 | -2.8 / -6.1 | 24h |
| GBPAUD | Forex | 2007-08-21 | 362,738 | 18% | 5 | 708,370 | 11 / 14 / 14 / 1750 | 100000 | 0.65158 | 0.01 / 0.01 | -20.9 / 7.2 | 24h |
| EURCAD | Forex | 1999-08-02 | 362,743 | 32% | 5 | 520,701 | 5 / 8 / 9 / 581 | 100000 | 0.696976 | 0.01 / 0.01 | -1.1 / -0.9 | 24h |
| AUDNZD | Forex | 1993-04-05 | 362,719 | 19% | 4 | 144,262 | 5 / 7 / 32 / 516 | 100000 | 0.53915 | 0.01 / 0.01 | -2.5 / -15.2 | 24h |
| GBPCHF | Forex | 1993-04-07 | 362,764 | 25% | 4 | 480,560 | 6 / 8 / 10 / 462 | 100000 | 1.158413 | 0.01 / 0.01 | 0.8 / -3.1 | 24h |
| AUDCAD | Forex | 1993-04-27 | 362,735 | 14% | 4 | 635,318 | 8 / 9 / 9 / 223 | 100000 | 0.696976 | 0.01 / 0.01 | 6.4 / -15.4 | 24h |
| GBPCAD | Forex | 2007-08-21 | 359,862 | 20% | 8 | 942,455 | 8 / 10 / 12 / 361 | 100000 | 0.696976 | 0.01 / 0.01 | -6.6 / 1.8 | 24h |
| EURNZD | Forex | 1999-01-05 | 362,771 | 14% | 4 | 809,158 | 10 / 13 / 15 / 801 | 100000 | 0.53915 | 0.01 / 0.01 | -17.1 / 6.6 | 24h |
| XAGUSD | Metals | 2008-11-07 | 339,478 | 2% | 2 | 606,697 | 6 / 8 / 8 / 110 | 5000 | 5 | 0.01 / 0.01 | -2.3 / 0.2 | 00:00-23:00 |
| XPTUSD | Metals | 2015-03-30 | 335,008 | 0% | 3 | 131,313 | 360 / 5417 / 5947 / 12997 | 1 | 0.001 | 0.1 / 0.1 | 0 / 0 | 00:00-23:00 |
| US500 | Indexes | 2012-08-06 | 342,319 | 0% | 13 | 187,934 | 50 / 70 / 70 / 70 | 1 | 0.01 | 0.1 / 0.1 | -0.31 / -0.26 | 00:00-22:59 |
| US30 | Indexes | 2012-08-06 | 342,492 | 0% | 12 | 229,062 | 120 / 170 / 170 / 1420 | 1 | 0.01 | 0.1 / 0.1 | -2.21 / -1.99 | 00:00-22:59 |
| USTEC | Indexes | 2022-07-06 | 342,354 | 0% | 20 | 633,253 | 100 / 140 / 140 / 400 | 1 | 0.01 | 0.1 / 0.1 | -0.82 / -0.75 | 00:00-22:59 |
| DE40 | Indexes | 2012-08-06 | 322,732 | 0% | 34 | 102,586 | 50 / 200 / 400 / 1000 | 1 | 0.010703 | 0.1 / 0.1 | -0.7 / -1.12 | 00:02-02:15,02:16-22:59 |
| UK100 | Indexes | 2020-09-23 | 56,200 | 0% | 0 | 0 | none | 10 | 0.1 | 0.1 / 0.1 | -5.1 / -2 | 01:30-23:00 |
| JPN225 | Indexes | 2019-04-29 | 342,388 | 0% | 32 | 207,770 | 9 / 19 / 21 / 54 | 100 | 100 | 1 / 1 | 294.231 / -304.231 | 24h |
| NZDCAD | Forex | 2007-08-20 | 362,711 | 22% | 4 | 511,688 | 6 / 7 / 7 / 519 | 100000 | 0.696976 | 0.1 / 0.01 | -3 / -7.1 | 24h |
| NZDCHF | Forex | 2007-08-21 | 362,717 | 19% | 4 | 298,754 | 4 / 6 / 7 / 409 | 100000 | 1.158413 | 0.1 / 0.01 | -2.8 / -6.8 | 24h |
| CADCHF | Forex | 1993-05-19 | 362,711 | 2% | 5 | 315,423 | 10 / 13 / 13 / 564 | 100000 | 1.158413 | 0.01 / 0.01 | 0.2 / -1.2 | 24h |
| AUDCHF | Forex | 1993-05-14 | 362,739 | 12% | 4 | 319,778 | 6 / 7 / 9 / 310 | 100000 | 1.158413 | 0.01 / 0.01 | 7.1 / -15.8 | 24h |
| USDZAR | Forex | 2006-01-13 | 362,564 | 3% | 5 | 126,443 | 202 / 1325 / 3383 / 4869 | 100000 | not reported | 0.01 / 0.01 | -192.9 / 93.5 | 24h |
| USDMXN | Forex | 2007-07-23 | 362,582 | 13% | 5 | 929,378 | 175 / 318 / 390 / 3276 | 100000 | not reported | 0.01 / 0.01 | 432.7 / 200 | 24h |
| USDSGD | Forex | 2006-01-10 | 362,565 | 5% | 5 | 166,080 | 5 / 7 / 8 / 256 | 100000 | not reported | 0.01 / 0.01 | -3 / -4 | 24h |
| USDNOK | Forex | 2006-02-06 | 362,541 | 2% | 11 | 167,202 | 72 / 82 / 1384 / 21482 | 100000 | not reported | 0.01 / 0.01 | -49.9 / 15.5 | 24h |
| USDSEK | Forex | 1998-04-15 | 362,445 | 2% | 18 | 110,751 | 62 / 82 / 1578 / 3600 | 100000 | 0.095331 | 0.01 / 0.01 | -4.5 / -4.9 | 24h |
| USDCNH | Forex | 2015-11-17 | 362,285 | 2% | 24 | 496,494 | 17 / 18 / 24 / 474 | 100000 | 0.149679 | 0.01 / 0.01 | 0 / 0 | 24h |
| USDTRY | Forex | 2010-05-31 | 360,410 | 1% | 78 | 39,177 | 64 / 1919 / 13392 / 18282 | 100000 | not reported | 0.01 / 0.01 | 0 / 0 | 24h |
| XAUEUR | Metals | 2012-09-24 | 333,960 | 8% | 1 | 1,402,654 | 19 / 24 / 28 / 302 | 100 | 1.07027 | 0.01 / 0.01 | 0.62 / -3.24 | 00:00-23:00 |
| XPDUSD | Metals | 2015-03-30 | 334,476 | 0% | 1 | 36,056 | 4131 / 7271 / 9700 / 19801 | 1 | 0.001 | 0.1 / 0.1 | 0 / 0 | 00:00-23:00 |
| COPPER | Metals | 2023-05-09 | 264,456 | 0% | 20 | 195,236 | 700 / 1400 / 1425 / 2140 | 1 | 0.01 | 0.01 / 0.01 | -9.83 / -2.66 | 03:00-21:00 |
| US2000 | Indexes | 2012-08-06 | 342,683 | 0% | 2 | 124,866 | 510 / 520 / 520 / 620 | 1 | 0.01 | 1 / 1 | -0.15 / -0.14 | 00:00-22:59 |
| FRA40 | Indexes | 2019-04-29 | 337,059 | 0% | 13 | 77,274 | 16 / 84 / 84 / 129 | 1 | 0.1 | 1 / 1 | -5 / -5 | 24h |
| EUSTX50 | Indexes | 2019-04-29 | 338,692 | 0% | 12 | 13,599 | 19 / 44 / 74 / 74 | 1 | 0.1 | 1 / 1 | -5 / -5 | 24h |
| AUS200 | Indexes | 2019-04-29 | 319,720 | 0% | 8 | 29,810 | 20 / 20 / 96 / 182 | 10 | 0.1 | 0.1 / 0.1 | -6.83 / -0.42 | 01:30-23:00 |
| HK50 | Indexes | 2019-10-23 | 323,706 | 0% | 13 | 109,636 | 90 / 280 / 280 / 290 | 1 | 0.5 | 1 / 1 | -5.37 / -4.63 | 24h |

Points are the symbol's own point size, so spreads are not comparable across symbols without the tick value.

### Findings

- **Coverage:** 34 FX pairs, 5 metals (XAUUSD is in section 1), and 11 indices. The server also lists
  126 FX pairs, 14 metals, 26 indices and 12,874 Nasdaq symbols in total. It has no crypto, energy or synthetic symbols.
- **Indices cannot be traded on this server:** all 11 indices report trade mode DISABLED and COPPER is close-only.
  They can supply data but an EA cannot be tested live on them here.
- **UK100 data is stale:** M1 bars run only from 2026-03-06 to 2026-05-15 and there are no recent ticks.
- **Candle depth:** the server's first date is 2007 or earlier for 32 of the 34 FX pairs, 2008-2015 for metals (COPPER 2023),
  and 2012-2022 for indices. This is the server's stated first date, not a measured count of clean bars.
- **M1 quality in 2026:** FX pairs have 359,000-363,000 bars and 4-78 gaps of 5-60 minutes. No symbol returned an error.
- **Bar spread field:** 42-57% of M1 bars carry a zero spread on the seven FX majors (1-57% across all FX pairs),
  so costs must come from ticks for FX, not only for EURUSD. Metals and indices have 0-8% zero-spread bars.
- **Cheapest to scalp by tick spread:** EURUSD, GBPUSD, AUDUSD, USDCHF, USDCAD, NZDUSD, EURGBP and EURJPY have a median of 3-4 points
  and a 99th percentile of 4-7. USDJPY has a median of 5 but a 99th percentile of 55.
- **Expensive or unstable:** USDZAR, USDMXN, USDTRY, USDNOK, USDSEK, XPTUSD and XPDUSD have medians of 62-4,131 points
  and 99th percentiles of 390-13,392. They are unsuitable for scalping on this feed.
- **Tick value not reported:** USDZAR, USDMXN, USDSGD, USDNOK and USDTRY returned a tick value of 0 while the market was closed.
  Read it again during market hours before sizing positions on them.
- **Minimum lot differs:** NZDJPY, NZDCAD and NZDCHF have a 0.1 minimum lot against 0.01 for the other FX pairs;
  indices range from 0.1 to 1. Per-bot position sizing must read this per symbol.
- **Stops level:** JPN225 and EUSTX50 require stops 100 points from price and HK50 5 points; all other symbols report 0.
  HK50 also has a tick size (0.5) larger than its point (0.1).
- **Ticks with zero or negative spread:** XPTUSD 2, US30 12, USTEC 13, DE40 16 in the 5-day sample; none on FX.

### What this means for a multi-symbol, multi-bot setup

- Train and validate one model per symbol, or per group of symbols with similar costs. A model fitted on EURUSD costs
  is not valid on GBPAUD or USDZAR.
- Read `ScalpCostModel` inputs (contract size, tick value, spread percentiles) from this audit per symbol rather than
  hard-coding XAUUSD values.
- Before training a symbol for scalping, run the full-depth audit on it alone to learn its real-tick depth.
  That costs about 2.3 GB per symbol.
- Bots trading correlated pairs (for example EURUSD, GBPUSD, AUDUSD, NZDUSD all against USD) share one risk;
  the portfolio exposure limit has to count them together.

## 5. Limits of this audit

- Only XAUUSD and EURUSD were audited at full depth; the other 48 symbols in section 4 were audited in low-disk mode. All on a demo server.
- The full-depth run timed out after 90 minutes during the EURUSD tick download, so the earliest EURUSD tick is unknown. Section 4 has its recent tick spread.
- The audits downloaded about 7.8 GB of history into the terminal (`Bases\MetaQuotes-Demo`).
  Auditing more symbols at full depth needs about 2.3 GB each.
- None of this is evidence that a strategy is profitable.
