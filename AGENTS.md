# AGENTS.md

## Project layout

This repository contains both the Vite/React app and MetaTrader 5 MQL5 source code.

- React app source: `src/`
- MQL5 source root: `mql5/`
  - Expert Advisors: `mql5/Experts/MoneyMore/`
  - Custom indicators: `mql5/Indicators/MoneyMore/`
  - Scripts: `mql5/Scripts/MoneyMore/`
  - Services: `mql5/Services/MoneyMore/`
  - Project includes: `mql5/Include/MoneyMore/`
- Project compile wrapper: `tools/compile_mql5_local.py`
- Vendored MQL5 validation tools: `tools/mq5skills/tools/`

Keep MQL5 source in this repository. Do not treat the terminal's copy as the primary source of truth.

## Product objective

The primary product goal is automated MetaTrader 5 trading supervised by the dashboard. Machine learning, candlestick analysis, macro data, and backtesting are means to improve the EA's automated entries, bias, and risk control—not separate research ends. Keep the EA deterministic and hard-limited, validate changes out-of-sample before enabling them by default, and never present unverified results as proof that the bot will make money.

## Trading objective and capital-preservation priorities

The primary product objective is profitable automated MT5 trading supervised by the dashboard. ML, fundamentals, economic-calendar analysis, candlestick patterns, and backtesting are tools for improving automated entries, directional bias, and risk control — not separate research ends in themselves.

Priority order for trading behavior:

1. Make money with validated, repeatable edges.
2. Lock break-even before pursuing larger profit once a trade has moved meaningfully in favor.
3. Preserve capital so the account survives to trade again.
4. If break-even protection and normal risk controls fail, enforce a final catastrophic equity cutoff at 50% of starting equity. Existing stricter daily and maximum drawdown guards still apply first.
5. Do not create a prediction-based exemption from the catastrophic floor. A suspected stop-loss sweep is not certainty; any exception must be an explicit user override, never an automated claim of confidence.

Volatile high-impact event trading such as NFP must never run automatically. It requires either explicit bot configuration opt-in or explicit one-event approval backed by analysis and explanation.

Supported execution timeframes are native MT5 periods from M1 through MN1 (including M1/M5/M15/M30/H1/H2/H4/H6/H12/D1/W1/MN1). MT5 does not natively provide 3-day, 14-day, 3-month, or 6-month chart periods. Treat those longer requests as research aggregations or maximum holding horizons, not native execution timeframes. Enforce a hard maximum position age of 4,320 hours (approximately six months); never design one-year trades. Scalp mode flattens before the daily session close to reduce overnight gap risk; adaptive mode applies the same protection on M30 and lower, while swing mode may hold positions across sessions within the maximum-age cap.

## Verified local MetaTrader 5 environment

- MetaEditor: `C:\Program Files\MetaTrader 5\MetaEditor64.exe`
- Terminal: `C:\Program Files\MetaTrader 5\terminal64.exe`
- Active terminal MQL5 root: `C:\Program Files\MetaTrader 5\MQL5`
- Standard library include root: `C:\Program Files\MetaTrader 5\MQL5\Include`

This installation was verified to use the `C:\Program Files\MetaTrader 5` data layout. A roaming terminal ID exists at `C:\Users\3D\AppData\Roaming\MetaQuotes\Terminal\D0E8209F77C8CF37AD8BF550E51FF075`, but it is not the active MQL5 data root on this machine. Do not compile into or copy artifacts to the roaming path unless MetaTrader is reinstalled/reconfigured and the active layout is verified again.

## Required compile workflow

Use the project wrapper:

```bash
python tools/compile_mql5_local.py mql5/Experts/MoneyMore/MyEA.mq5
```

Or compile every project `.mq5` file:

```bash
python tools/compile_mql5_local.py
```

The wrapper:

1. Creates a temporary MQL5 include tree by merging the terminal's standard library with `mql5/Include`.
2. Runs MetaEditor against project source files.
3. Reads the compiler log, including UTF-16 logs.
4. Requires exactly **0 errors and 0 warnings**.
5. Copies the resulting `.ex5` into the matching path under `C:\Program Files\MetaTrader 5\MQL5` only after a clean compile.

Do not trust MetaEditor's process exit code; it can be nonzero after a successful compile or zero after doing nothing. Always inspect the generated compilation log and report errors, warnings, and whether the expected `.ex5` was produced.

The manual command pattern is:

```text
"C:\Program Files\MetaTrader 5\MetaEditor64.exe" /compile:"<path-to-file.mq5>" /log:"<path-to-file.log>" /inc:"<temporary-merged-mql5-root>"
```

Quoting is important because this project path contains spaces and an apostrophe. Prefer the wrapper over invoking MetaEditor manually.

## Backtesting and optimization

For isolated template validation:

```bash
python tools/mq5skills/tools/compile_mql5.py
```

For a Strategy Tester run, use the vendored runner:

```bash
python tools/mq5skills/tools/run_mt5_tester.py <file.mq5> --symbol <SYMBOL> --period <TF> --from YYYY.MM.DD --to YYYY.MM.DD --model 4
```

Backtest rules:

- Confirm the expert, symbol, timeframe, date range, deposit, currency, leverage, tick model, optimization setting, and visualization setting before launching a test.
- Close `terminal64.exe` before command-line tester runs; a running terminal can ignore `/config`.
- Use model `4` (`every tick based on real ticks`) before making any performance claim, especially for intrabar entries, trailing stops, tight stops, or tick-sensitive logic.
- Use `open prices` only for strategies that act strictly on bar open/closed-bar logic.
- Never use `1-minute OHLC` for a verdict on logic that acts inside a bar.
- Read the tester journal before trusting a report. A failed run can return an older report while still superficially appearing successful.
- Report every result with symbol, broker/data source, date window, model, costs, and whether it was in-sample or out-of-sample.
- Treat optimization peaks as fitted results. Validate on untouched hold-out dates and preferably a second broker/data source before drawing conclusions.

## MQL5 coding standards

- Do **not** use `#property strict`; it is MQL4-only and has no useful effect in MQL5.
- Use the standard library, normally `#include <Trade\Trade.mqh>`, for order execution.
- Use relative includes for project files, for example `#include "..\\..\\Include\\MoneyMore\\Config.mqh"` where appropriate. Reserve angle-bracket includes for platform libraries.
- Decide trading signals on closed bars. Index `0` is the forming bar; do not use its close as a confirmed signal.
- Call `ArraySetAsSeries(..., true)` when using series indexing so index `0` is the current bar and index `1` is the last closed bar.
- Create indicator handles in `OnInit`, check them against `INVALID_HANDLE`, release them in `OnDeinit`, and check every `CopyBuffer`/`CopyRates` result before use.
- Validate inputs in `OnInit` and return `INIT_PARAMETERS_INCORRECT` or `INIT_FAILED` for invalid configuration.
- Normalize prices to `_Digits` and `SYMBOL_TRADE_TICK_SIZE`.
- Validate stop distance against `SYMBOL_TRADE_STOPS_LEVEL` and modification restrictions against `SYMBOL_TRADE_FREEZE_LEVEL`.
- Use `CTrade` with `SetTypeFillingBySymbol()`, `SetMarginMode()`, and explicit deviation; always inspect `ResultRetcode()` after trade operations.
- Iterate positions by ticket and filter by both symbol and magic number. Close by ticket rather than ambiguous symbol-level operations.
- Every trading EA must have configurable `MagicNumber`, spread filtering such as `MaxSpreadPoints`, and equity- or money-based risk sizing.
- Calculate money-at-risk per lot with `OrderCalcProfit()` where possible, round volume down to the symbol step, and skip the trade if the result is below minimum volume. Never clamp upward to minimum volume because that silently increases risk.
- Keep a stop loss or an equity/prop-firm guard in every EA unless the user explicitly accepts unbounded risk.
- Do not retry order submission every tick when the market is closed or when a retcode indicates a persistent configuration problem.
- Do not use `TimeGMT()` for trading logic in the Strategy Tester; model server time explicitly when session or DST behavior matters.
- Use structured log tags such as `[INIT]`, `[ENTRY]`, `[EXIT]`, `[SKIP]`, `[RISK]`, and `[TRADE]`.

## Network, licensing, and account safety

- Do not add `WebRequest`, sockets, Telegram alerts, licensing checks, account-number transmission, or other network/telemetry behavior unless the user explicitly asks for it.
- If network behavior is explicitly requested, disclose every endpoint, keep tokens in user configuration or environment variables, and never hard-code secrets or commit them.
- Never print or commit account credentials, investor passwords, API keys, or authentication tokens.
- Do not place, modify, close, or delete live orders unless the user explicitly requested that exact operation for that account. Prefer demo or paper validation.
- If MetaTrader MCP is configured later, keep dangerous shell operations disabled and do not expose order tools to an agent that only needs testing or compilation.

## AI assistant skills

This workspace intentionally uses a small curated skill set. Do not bulk-install hundreds of third-party skills into the project; doing so previously put more than 2,000 skill files under `.agents/skills` and made sessions slow. The active local copies live in ignored directories:

- `.agents/skills/`: trading, position-sizing, backtest, market-data, and UI skills required by existing cross-tool symlinks.
- `.devin/skills/`: six curated project skills for MQL5, MetaTrader validation, backtesting, ML pipelines, forex context, and candle/time-series correctness.
- `.agents/skills-archive/`: inactive local archive of the former bulk installation; do not load it as project skills.

`.devin/config.json` disables unrelated Claude/Codex/Kiro/Windsurf/Copilot imports for this repository while keeping standard `AGENTS.md` rules. Keep skill usage selective and relevant to the user's prompt.

## Git workflow

The GitHub remote is `https://github.com/Munyah17/Traders-Nation-Hub.git` (branch `main`).

- Always commit and push updates after verifying them: run the build/lint checks first, then commit and push to `origin main` in the same session.
- Do not commit machine-local AI tooling directories, `backend/data/` (DPAPI credential store), runtime state, or build artifacts — see `.gitignore`.
- No git identity is configured globally. Use per-commit identity flags (`git -c user.name="Munyah17" -c user.email="Munyah17@users.noreply.github.com" commit ...`) unless the user says otherwise.

## Verification commands

React app:

```bash
npm run lint
npm run build
```

MQL5 compile validation:

```bash
python tools/compile_mql5_local.py
python tools/mq5skills/tools/compile_mql5.py
```

Compilation is not complete unless the log shows exactly 0 errors and 0 warnings and the expected `.ex5` file exists.
