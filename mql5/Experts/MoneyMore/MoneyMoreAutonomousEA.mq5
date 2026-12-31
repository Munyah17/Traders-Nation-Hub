//+------------------------------------------------------------------+
//| MoneyMoreAutonomousEA.mq5                                        |
//| Adaptive multi-symbol EA supervised by the Money More dashboard. |
//| Educational prototype: compile, backtest, and forward-test on    |
//| demo before any live use. No profit is claimed or implied.       |
//+------------------------------------------------------------------+
#property copyright "Money More App"
#property version   "1.01"
#property description "Adaptive multi-symbol MT5 execution engine with deterministic risk controls."

#include <SkillKit\SkillKit_Time.mqh>
#include <SkillKit\SkillKit_Risk.mqh>
#include <SkillKit\SkillKit_Trade.mqh>
#include <SkillKit\SkillKit_Structure.mqh>

#define MM_MAX_SYMBOLS 8

input group ".......... Symbols and execution"
input string            InpSymbols             = "XAUUSD";       // Symbols, comma separated; use exact broker names
input ENUM_TIMEFRAMES   InpTimeframe           = PERIOD_M15;     // Signal timeframe
input string            InpStrategyMode        = "adaptive";      // adaptive, scalp, or swing
input bool              InpEnableTrading       = false;          // Fallback trading enabled if no control file exists
input ulong             InpMagic               = 90241001;       // Magic number
input int               InpDeviationPts        = 30;             // Max slippage in points
input string            InpOrderComment        = "MoneyMore";    // Order comment

input group ".......... Risk limits"
input double            InpRiskPercent         = 0.50;           // Base risk per trade, % of balance
input double            InpMaxDailyLossPercent = 2.00;           // Daily loss limit, % of balance
input double            InpMaxDrawdownPercent  = 6.00;           // Max loss from start balance, % of balance
input double            InpFloatShieldPercent  = 1.50;           // Floating loss shield, % of balance (0=off)
input double            InpCommissionPerLot    = 0.0;            // Round-turn commission per lot
input double            InpMarginUse           = 0.50;           // Max free-margin fraction per trade
input int               InpMaxPositions        = 2;              // Maximum concurrent EA positions
input int               InpMaxSpreadPoints     = 350;            // Maximum spread in points (0=off)
input double            InpMaxSpreadAtrFraction = 0.12;          // Max spread as fraction of ATR (0=off)
input bool              InpUseBreakEvenLock    = true;           // Lock break-even plus cost buffer after favorable ATR move
input double            InpBreakEvenTriggerAtr = 1.20;           // Favorable move before break-even lock, in ATR
input int               InpBreakEvenBufferPoints = 20;           // Break-even lock buffer in points
input double            InpCatastrophicEquityFloorPercent = 50.0; // Last-resort equity floor, % of starting balance
input int               InpMaxPositionHoldHours = 4320;          // Maximum position age in hours; 4320=6 months hard cap

input group ".......... Strategy"
input int               InpEmaFast             = 21;             // Fast EMA period
input int               InpEmaSlow             = 55;             // Slow EMA period
input int               InpAtrPeriod           = 14;             // ATR period
input int               InpAdxPeriod           = 14;             // ADX period
input int               InpRsiPeriod           = 14;             // RSI period
input int               InpBandsPeriod         = 20;             // Bollinger period
input double            InpBandsDeviation      = 2.0;            // Bollinger deviation
input double            InpAdxTrendMin         = 20.0;           // Minimum ADX for trend entries
input double            InpAdxRangeMax         = 16.0;           // Maximum ADX for range entries
input double            InpAtrStopMult         = 2.2;            // Stop distance in ATR
input double            InpAtrTargetMult       = 3.2;            // Trend target distance in ATR
input double            InpTrailTriggerAtr     = 1.2;            // Trailing activation in ATR (0=off)
input double            InpTrailDistanceAtr    = 1.6;            // Trailing distance in ATR
input int               InpEntryCooldownMinutes = 30;            // Cooldown after a failed order
input bool              InpAllowTrend          = true;           // Allow trend pullback entries
input bool              InpAllowMeanReversion  = true;           // Allow range mean-reversion entries
input int               InpSwingK              = 3;              // Confirmed swing strength for structure breakouts
input int               InpSwingLookback       = 120;            // Bars scanned for confirmed swings
input int               InpEntryBufferPoints   = 30;             // Breakout confirmation buffer in points
input int               InpStopBufferPoints    = 80;             // Structure stop buffer in points
input double            InpBreakoutRewardRisk  = 1.80;           // Structure breakout target in risk multiples
input double            InpMaxStructureStopAtr = 4.00;           // Skip breakout if stop exceeds ATR multiple (0=off)

input group ".......... Candlestick confirmation"
input bool              InpUseCandlestickFilter = false;         // Require closed-bar candlestick confirmation
input bool              InpBlockIndecisionCandles = true;        // Skip entries after high-range doji/indecision candles
input double            InpRejectionWickFraction  = 0.42;        // Rejection wick fraction of candle range
input double            InpMinBodyAtrFraction     = 0.10;        // Directional body size as ATR fraction

input group ".......... Adaptive volatility"
input int               InpAtrLookback         = 20;             // ATR baseline lookback
input double            InpReduceAtAtrRatio    = 1.35;           // Reduce risk above this ATR ratio
input double            InpBlockAtAtrRatio     = 2.25;           // Block entries above this ATR ratio
input double            InpReducedRiskFactor   = 0.50;           // Risk factor in elevated volatility
input double            InpCalmRiskFactor      = 0.85;           // Risk factor in quiet compression

input group ".......... Dashboard control"
input bool              InpUseControlFile      = true;           // Read dashboard control file (disable for isolated tester runs)
input string            InpControlFile         = "MoneyMore_control.csv";  // Control file in MQL5\Files
input string            InpStatusFile          = "MoneyMore_status.json";  // Status file in MQL5\Files
input bool              InpWriteStatusFile     = true;           // Write dashboard status file
input int               InpTimerSeconds        = 5;              // Control/evaluation timer seconds
input int               InpStatusSeconds       = 15;             // Minimum seconds between status writes
input string            InpTradesFile          = "MoneyMore_trades.json";  // Trades report file in MQL5\Files
input bool              InpWriteExecutionTelemetry = true;         // Write execution telemetry CSV
input bool              InpWriteTesterExecutionTelemetry = false;   // Also write execution telemetry in Strategy Tester agents
input string            InpExecutionFile       = "MoneyMore_execution.csv"; // Execution telemetry file in MQL5\Files
input int               InpTradesHistoryDays   = 90;             // Days of deal history to report
input int               InpMaxDealsReported    = 300;            // Maximum deals in trades report

enum ENUM_MM_ENTRY_MODE
  {
   MM_ENTRY_PULLBACK  = 0,   // EMA/ADX pullback and range reversion
   MM_ENTRY_STRUCTURE = 1,   // Confirmed swing-structure breakout
   MM_ENTRY_HYBRID    = 2    // Structure first, then pullback/reversion
  };

input group ".......... Time model"
input ENUM_SK_SERVER_TZ InpServerTz            = SK_TZ_AUTO_LIVE; // Server time model; measure before live use
input int               InpFixedGmtOffset      = 2;              // Fixed/tester GMT offset hours
input bool              InpUseSessionFilter    = false;          // Restrict entries to UTC session window
input int               InpSessionStartUtc     = 7;              // Session start hour UTC
input int               InpSessionEndUtc       = 20;             // Session end hour UTC (exclusive)
input int               InpNoEntryBeforeEnd    = 15;             // No entries in last N session minutes (-1=off)
input int               InpScalpFlattenBeforeEndMinutes = 5;       // Scalp/adaptive-intraday mode: flatten before session end (0=off)
input double            InpMicroScalpStopAtr     = 0.7;            // Micro-scalp: stop distance in ATR
input double            InpMicroScalpTargetAtr   = 0.8;            // Micro-scalp: target distance in ATR
input int               InpMicroScalpMaxHoldMinutes = 45;          // Micro-scalp: force-exit after N minutes (0=off)
input double            InpMicroScalpSpreadMaxFrac  = 0.20;        // Micro-scalp: skip if spread exceeds this fraction of stop distance
input ENUM_MM_ENTRY_MODE InpEntryMode           = MM_ENTRY_PULLBACK; // Entry model

enum ENUM_MM_SIGNAL
  {
   MM_SIGNAL_NONE  = 0,
   MM_SIGNAL_BUY   = 1,
   MM_SIGNAL_SELL  = -1
  };

struct MMControl
  {
   bool     loaded;
   bool     enabled;
   bool     kill_switch;
   double   risk_multiplier;
   bool     news_block;
   int      max_positions;
   string   ai_bias;
   string   symbols;
   string   timeframe;
   string   strategy_mode;
   double   risk_percent;
   double   atr_stop_mult;
   double   atr_target_mult;
   string   autonomy_level;
   long     analysis_epoch;
   long     analysis_bar_epoch;
   long     analysis_valid_until_epoch;
   string   analysis_signal;
   double   analysis_confidence;
   int      max_spread_points;
   int      max_position_hold_hours;
   double   daily_loss_percent;
   double   drawdown_percent;
   double   float_shield_percent;
   bool     catastrophic_override;
   long     catastrophic_override_expiry_utc;
   long     control_version;
   string   event_mode;
   string   event_key;
   string   event_title;
   string   event_type;
   long     event_pre_start_utc;
   long     event_release_utc;
   long     event_active_start_utc;
   long     event_end_utc;
   string   event_usd_bias;
   double   event_risk_percent;
   int      event_max_spread_points;
   int      event_max_positions;
   string   event_symbols;
   string   event_source;
  };

struct MMSnapshot
  {
   bool     valid;
   double   open1;
   double   high1;
   double   low1;
   double   close1;
   double   open2;
   double   high2;
   double   low2;
   double   close2;
   double   ema_fast1;
   double   ema_fast2;
   double   ema_slow1;
   double   atr;
   double   atr_ratio;
   double   adx;
   double   rsi;
   double   band_middle;
   double   band_upper;
   double   band_lower;
  };

struct MMSignal
  {
   int      direction;
   bool     mean_reversion;
   bool     structure_breakout;
   double   structure_stop;
   double   regime_multiplier;
   string   reason;
  };

CSkClock      g_clock;
CSkPropGuard  g_guard;
CSkTrader     g_traders[MM_MAX_SYMBOLS];
CSkNewBar     g_bars[MM_MAX_SYMBOLS];
string        g_symbols[MM_MAX_SYMBOLS];
int           g_ema_fast[MM_MAX_SYMBOLS];
int           g_ema_slow[MM_MAX_SYMBOLS];
int           g_atr[MM_MAX_SYMBOLS];
int           g_adx[MM_MAX_SYMBOLS];
int           g_rsi[MM_MAX_SYMBOLS];
int           g_bands[MM_MAX_SYMBOLS];
datetime      g_next_entry_allowed[MM_MAX_SYMBOLS];
string        g_gate_reason[MM_MAX_SYMBOLS];
string        g_gate_setup[MM_MAX_SYMBOLS];
double        g_gate_spread_points[MM_MAX_SYMBOLS];
double        g_gate_atr_ratio[MM_MAX_SYMBOLS];
datetime      g_gate_updated[MM_MAX_SYMBOLS];
int           g_symbol_count = 0;
string        g_symbols_key = "";
ENUM_TIMEFRAMES g_active_timeframe = PERIOD_M15;
datetime      g_last_control_read = 0;
datetime      g_last_status_write = 0;
MMControl     g_control;
double        g_start_balance = 0.0;
bool          g_catastrophic_halted = false;
bool          g_catastrophic_override_logged = false;

//+------------------------------------------------------------------+
void ResetControl(MMControl &control)
  {
   control.loaded          = false;
   control.enabled         = InpEnableTrading;
   control.kill_switch     = false;
   control.risk_multiplier = 1.0;
   control.news_block      = false;
   control.max_positions   = InpMaxPositions;
   control.ai_bias         = "neutral";
   control.symbols         = InpSymbols;
   control.timeframe       = "";
   control.strategy_mode    = "";
   control.risk_percent    = -1.0;
   control.atr_stop_mult   = -1.0;
   control.atr_target_mult = -1.0;
   control.autonomy_level  = "full-autonomous";
   control.analysis_epoch = 0;
   control.analysis_bar_epoch = 0;
   control.analysis_valid_until_epoch = 0;
   control.analysis_signal = "";
   control.analysis_confidence = 0.0;
   control.max_spread_points = -1;
   control.max_position_hold_hours = -1;
   control.daily_loss_percent   = -1.0;
   control.drawdown_percent     = -1.0;
   control.float_shield_percent = -1.0;
   control.catastrophic_override = false;
   control.catastrophic_override_expiry_utc = 0;
   control.control_version = 0;
   control.event_mode = "off";
   control.event_key = "";
   control.event_title = "";
   control.event_type = "";
   control.event_pre_start_utc = 0;
   control.event_release_utc = 0;
   control.event_active_start_utc = 0;
   control.event_end_utc = 0;
   control.event_usd_bias = "neutral";
   control.event_risk_percent = 0.0;
   control.event_max_spread_points = 0;
   control.event_max_positions = 0;
   control.event_symbols = "";
   control.event_source = "";
  }

//+------------------------------------------------------------------+
void ResetSlot(const int index)
  {
   g_symbols[index]  = "";
   g_ema_fast[index] = INVALID_HANDLE;
   g_ema_slow[index] = INVALID_HANDLE;
   g_atr[index]      = INVALID_HANDLE;
   g_adx[index]      = INVALID_HANDLE;
   g_rsi[index]      = INVALID_HANDLE;
   g_bands[index]    = INVALID_HANDLE;
   g_next_entry_allowed[index] = 0;
   g_gate_reason[index] = "not configured";
   g_gate_setup[index] = "";
   g_gate_spread_points[index] = -1.0;
   g_gate_atr_ratio[index] = 0.0;
   g_gate_updated[index] = 0;
  }

//+------------------------------------------------------------------+
void SetGateStatus(const int index, const string reason, const string setup = "")
  {
   if(index < 0 || index >= MM_MAX_SYMBOLS)
      return;
   g_gate_reason[index] = reason;
   g_gate_setup[index] = setup;
   g_gate_updated[index] = TimeCurrent();
  }

//+------------------------------------------------------------------+
void UpdateGateMetrics(const int index, const MMSnapshot &snapshot)
  {
   if(index < 0 || index >= MM_MAX_SYMBOLS)
      return;
   g_gate_atr_ratio[index] = snapshot.atr_ratio;
   MqlTick tick;
   double point = SymbolInfoDouble(g_symbols[index], SYMBOL_POINT);
   if(point > 0.0 && SymbolInfoTick(g_symbols[index], tick))
      g_gate_spread_points[index] = (tick.ask - tick.bid) / point;
  }

//+------------------------------------------------------------------+
void ReleaseSlot(const int index)
  {
   int handles[];
   ArrayResize(handles, 6);
   handles[0] = g_ema_fast[index];
   handles[1] = g_ema_slow[index];
   handles[2] = g_atr[index];
   handles[3] = g_adx[index];
   handles[4] = g_rsi[index];
   handles[5] = g_bands[index];
   for(int i = 0; i < 6; i++)
      if(handles[i] != INVALID_HANDLE)
         IndicatorRelease(handles[i]);
   ResetSlot(index);
  }

//+------------------------------------------------------------------+
void ReleaseAllSymbols()
  {
   for(int i = 0; i < MM_MAX_SYMBOLS; i++)
      ReleaseSlot(i);
   g_symbol_count = 0;
   g_symbols_key  = "";
  }

//+------------------------------------------------------------------+
bool CopyValue(const int handle, const int buffer, const int shift, double &value)
  {
   value = 0.0;
   if(handle == INVALID_HANDLE || BarsCalculated(handle) < shift + 2)
      return false;
   double data[];
   ArraySetAsSeries(data, true);
   if(CopyBuffer(handle, buffer, shift, 1, data) != 1)
      return false;
   value = data[0];
   return true;
  }

//+------------------------------------------------------------------+
bool AtrRatio(const int handle, double &atr, double &ratio)
  {
   atr   = 0.0;
   ratio = 1.0;
   int count = MathMax(5, InpAtrLookback);
   if(handle == INVALID_HANDLE || BarsCalculated(handle) < count + 2)
      return false;
   double data[];
   ArraySetAsSeries(data, true);
   if(CopyBuffer(handle, 0, 1, count, data) != count)
      return false;
   atr = data[0];
   double sum = 0.0;
   for(int i = 0; i < count; i++)
      sum += data[i];
   double average = sum / count;
   if(average <= 0.0)
      return false;
   ratio = atr / average;
   return true;
  }

//+------------------------------------------------------------------+
bool SnapshotFailure(const int index, const string stage)
  {
   if((bool)MQLInfoInteger(MQL_TESTER))
     {
      static string last_stage = "";
      if(stage != last_stage)
        {
         PrintFormat("[DIAG] %s snapshot unavailable: %s | calculated ef %d es %d atr %d adx %d rsi %d bands %d | error %d",
                     g_symbols[index], stage,
                     BarsCalculated(g_ema_fast[index]), BarsCalculated(g_ema_slow[index]),
                     BarsCalculated(g_atr[index]), BarsCalculated(g_adx[index]),
                     BarsCalculated(g_rsi[index]), BarsCalculated(g_bands[index]), GetLastError());
         last_stage = stage;
        }
     }
   return false;
  }

//+------------------------------------------------------------------+
bool ReadSnapshot(const int index, MMSnapshot &snapshot)
  {
   snapshot.valid = false;
   string symbol = g_symbols[index];
   if(symbol == "")
      return false;
   snapshot.open1  = iOpen(symbol, g_active_timeframe, 1);
   snapshot.high1  = iHigh(symbol, g_active_timeframe, 1);
   snapshot.low1   = iLow(symbol, g_active_timeframe, 1);
   snapshot.close1 = iClose(symbol, g_active_timeframe, 1);
   snapshot.open2  = iOpen(symbol, g_active_timeframe, 2);
   snapshot.high2  = iHigh(symbol, g_active_timeframe, 2);
   snapshot.low2   = iLow(symbol, g_active_timeframe, 2);
   snapshot.close2 = iClose(symbol, g_active_timeframe, 2);
   if(snapshot.close1 <= 0.0 || snapshot.close2 <= 0.0 || snapshot.high1 <= snapshot.low1 || snapshot.high2 <= snapshot.low2)
      return SnapshotFailure(index, "invalid closed-bar OHLC");
   if(!CopyValue(g_ema_fast[index], 0, 1, snapshot.ema_fast1)) return SnapshotFailure(index, "ema fast shift 1");
   if(!CopyValue(g_ema_fast[index], 0, 2, snapshot.ema_fast2)) return SnapshotFailure(index, "ema fast shift 2");
   if(!CopyValue(g_ema_slow[index], 0, 1, snapshot.ema_slow1)) return SnapshotFailure(index, "ema slow shift 1");
   if(!AtrRatio(g_atr[index], snapshot.atr, snapshot.atr_ratio)) return SnapshotFailure(index, "atr ratio");
   if(!CopyValue(g_adx[index], 0, 1, snapshot.adx)) return SnapshotFailure(index, "adx");
   if(!CopyValue(g_rsi[index], 0, 1, snapshot.rsi)) return SnapshotFailure(index, "rsi");
   if(!CopyValue(g_bands[index], 0, 1, snapshot.band_middle)) return SnapshotFailure(index, "bands middle");
   if(!CopyValue(g_bands[index], 1, 1, snapshot.band_upper)) return SnapshotFailure(index, "bands upper");
   if(!CopyValue(g_bands[index], 2, 1, snapshot.band_lower)) return SnapshotFailure(index, "bands lower");
   snapshot.valid = (snapshot.atr > 0.0);
   if(!snapshot.valid)
      return SnapshotFailure(index, "nonpositive atr");
   return true;
  }

//+------------------------------------------------------------------+
bool AddSymbol(const string symbol)
  {
   if(g_symbol_count >= MM_MAX_SYMBOLS)
     {
      PrintFormat("[INIT] Symbol limit reached, skipped %s", symbol);
      return false;
     }
   if(!SymbolSelect(symbol, true))
     {
      PrintFormat("[INIT] Symbol not available in Market Watch: %s", symbol);
      return false;
     }
   int index = g_symbol_count;
   ResetSlot(index);
   g_symbols[index] = symbol;
   if(!g_traders[index].Init(symbol, InpMagic, (ulong)InpDeviationPts))
      return false;

   g_ema_fast[index] = iMA(symbol, g_active_timeframe, InpEmaFast, 0, MODE_EMA, PRICE_CLOSE);
   g_ema_slow[index] = iMA(symbol, g_active_timeframe, InpEmaSlow, 0, MODE_EMA, PRICE_CLOSE);
   g_atr[index]      = iATR(symbol, g_active_timeframe, InpAtrPeriod);
   g_adx[index]      = iADX(symbol, g_active_timeframe, InpAdxPeriod);
   g_rsi[index]      = iRSI(symbol, g_active_timeframe, InpRsiPeriod, PRICE_CLOSE);
   g_bands[index]    = iBands(symbol, g_active_timeframe, InpBandsPeriod, 0, InpBandsDeviation, PRICE_CLOSE);

   if(g_ema_fast[index] == INVALID_HANDLE || g_ema_slow[index] == INVALID_HANDLE ||
      g_atr[index] == INVALID_HANDLE || g_adx[index] == INVALID_HANDLE ||
      g_rsi[index] == INVALID_HANDLE || g_bands[index] == INVALID_HANDLE)
     {
      PrintFormat("[INIT] Indicator handle creation failed for %s, error %d", symbol, GetLastError());
      ReleaseSlot(index);
      return false;
     }
   g_bars[index].Init(symbol, g_active_timeframe);
   g_symbol_count++;
   PrintFormat("[INIT] Added %s on %s", symbol, EnumToString(g_active_timeframe));
   return true;
  }

//+------------------------------------------------------------------+
bool TimeframeFromString(const string value, ENUM_TIMEFRAMES &timeframe)
  {
   if(value == "M1")  { timeframe = PERIOD_M1;  return true; }
   if(value == "M5")  { timeframe = PERIOD_M5;  return true; }
   if(value == "M15") { timeframe = PERIOD_M15; return true; }
   if(value == "M30") { timeframe = PERIOD_M30; return true; }
   if(value == "H1")  { timeframe = PERIOD_H1;  return true; }
   if(value == "H2")  { timeframe = PERIOD_H2;  return true; }
   if(value == "H4")  { timeframe = PERIOD_H4;  return true; }
   if(value == "H6")  { timeframe = PERIOD_H6;  return true; }
   if(value == "H12") { timeframe = PERIOD_H12; return true; }
   if(value == "D1")  { timeframe = PERIOD_D1;  return true; }
   if(value == "W1")  { timeframe = PERIOD_W1;  return true; }
   if(value == "MN1") { timeframe = PERIOD_MN1; return true; }
   return false;
  }

//+------------------------------------------------------------------+
ENUM_TIMEFRAMES EffectiveTimeframe(const MMControl &control)
  {
   ENUM_TIMEFRAMES timeframe = InpTimeframe;
   if(control.timeframe != "" && TimeframeFromString(control.timeframe, timeframe))
      return timeframe;
   return InpTimeframe;
  }

//+------------------------------------------------------------------+
bool ValidStrategyMode(const string mode)
  {
   return mode == "adaptive" || mode == "scalp" || mode == "swing" || mode == "micro-scalp";
  }

//+------------------------------------------------------------------+
string EffectiveStrategyMode(const MMControl &control)
  {
   if(ValidStrategyMode(control.strategy_mode))
      return control.strategy_mode;
   return InpStrategyMode;
  }

//+------------------------------------------------------------------+
void ConfigureSymbols(const string rawList, const ENUM_TIMEFRAMES timeframe)
  {
   string normalized = rawList;
   StringReplace(normalized, "|", ",");
   if(normalized == g_symbols_key && timeframe == g_active_timeframe)
      return;
   ReleaseAllSymbols();
   g_active_timeframe = timeframe;
   string parts[];
   int count = StringSplit(normalized, ',', parts);
   for(int i = 0; i < count && g_symbol_count < MM_MAX_SYMBOLS; i++)
     {
      string symbol = parts[i];
      StringTrimLeft(symbol);
      StringTrimRight(symbol);
      if(symbol != "")
         AddSymbol(symbol);
     }
   g_symbols_key = normalized;
   if(g_symbol_count == 0)
      Print("[INIT] No configured symbols are available; EA will supervise but cannot trade");
  }

//+------------------------------------------------------------------+
void ApplyControlPair(MMControl &control, const string key, const string value)
  {
   if(key == "enabled")
      control.enabled = (value == "1" || value == "true");
   else if(key == "kill_switch")
      control.kill_switch = (value == "1" || value == "true");
   else if(key == "risk_multiplier")
      control.risk_multiplier = MathMax(0.0, MathMin(1.0, StringToDouble(value)));
   else if(key == "news_block")
      control.news_block = (value == "1" || value == "true");
   else if(key == "max_positions")
      control.max_positions = (int)MathMax(0, StringToInteger(value));
   else if(key == "ai_bias")
      control.ai_bias = value;
   else if(key == "symbols" && value != "")
      control.symbols = value;
   else if(key == "timeframe")
      control.timeframe = value;
   else if(key == "strategy_mode")
      control.strategy_mode = value;
   else if(key == "risk_percent")
      control.risk_percent = MathMax(0.0, MathMin(30.0, StringToDouble(value)));
   else if(key == "atr_stop_mult")
      control.atr_stop_mult = MathMax(0.05, MathMin(5.0, StringToDouble(value)));
   else if(key == "atr_target_mult")
      control.atr_target_mult = MathMax(0.05, MathMin(5.0, StringToDouble(value)));
   else if(key == "autonomy_level")
      control.autonomy_level = value;
   else if(key == "analysis_epoch")
      control.analysis_epoch = StringToInteger(value);
   else if(key == "analysis_bar_epoch")
      control.analysis_bar_epoch = StringToInteger(value);
   else if(key == "analysis_valid_until_epoch")
      control.analysis_valid_until_epoch = StringToInteger(value);
   else if(key == "analysis_signal")
      control.analysis_signal = value;
   else if(key == "analysis_confidence")
      control.analysis_confidence = MathMax(0.0, MathMin(1.0, StringToDouble(value)));
   else if(key == "daily_loss_percent")
      control.daily_loss_percent = MathMax(0.0, MathMin(100.0, StringToDouble(value)));
   else if(key == "drawdown_percent")
      control.drawdown_percent = MathMax(0.0, MathMin(100.0, StringToDouble(value)));
   else if(key == "float_shield_percent")
      control.float_shield_percent = MathMax(0.0, MathMin(100.0, StringToDouble(value)));
   else if(key == "max_spread_points")
      control.max_spread_points = (int)MathMax(0, StringToInteger(value));
   else if(key == "max_position_hold_hours")
      control.max_position_hold_hours = (int)MathMax(1, MathMin(4320, StringToInteger(value)));
   else if(key == "catastrophic_override")
      control.catastrophic_override = (value == "1" || value == "true");
   else if(key == "catastrophic_override_expiry_utc")
      control.catastrophic_override_expiry_utc = StringToInteger(value);
   else if(key == "control_version")
      control.control_version = StringToInteger(value);
   else if(key == "event_mode")
      control.event_mode = value;
   else if(key == "event_key")
      control.event_key = value;
   else if(key == "event_title")
      control.event_title = value;
   else if(key == "event_type")
      control.event_type = value;
   else if(key == "event_pre_start_utc")
      control.event_pre_start_utc = StringToInteger(value);
   else if(key == "event_release_utc")
      control.event_release_utc = StringToInteger(value);
   else if(key == "event_active_start_utc")
      control.event_active_start_utc = StringToInteger(value);
   else if(key == "event_end_utc")
      control.event_end_utc = StringToInteger(value);
   else if(key == "event_usd_bias")
      control.event_usd_bias = value;
   else if(key == "event_risk_percent")
      control.event_risk_percent = MathMax(0.0, MathMin(2.0, StringToDouble(value)));
   else if(key == "event_max_spread_points")
      control.event_max_spread_points = (int)MathMax(0, StringToInteger(value));
   else if(key == "event_max_positions")
      control.event_max_positions = (int)MathMax(0, StringToInteger(value));
   else if(key == "event_symbols")
      control.event_symbols = value;
   else if(key == "event_source")
      control.event_source = value;
  }

//+------------------------------------------------------------------+
string MMCanonicalSymbol(const string symbol)
  {
   string text = "";
   for(int i = 0; i < StringLen(symbol); i++)
     {
      ushort ch = StringGetCharacter(symbol, i);
      if(ch >= 'a' && ch <= 'z')
         ch = (ushort)(ch - 'a' + 'A');
      if(ch >= 'A' && ch <= 'Z')
         text += CharToString((uchar)ch);
     }
   if(StringFind(text, "GOLD", 0) == 0)
      return "XAUUSD";
   string prefixes[] = {"XAUUSD", "XAGUSD", "EURUSD", "GBPUSD", "AUDUSD", "NZDUSD", "USDJPY", "USDCAD", "USDCHF"};
   for(int i = 0; i < ArraySize(prefixes); i++)
      if(StringFind(text, prefixes[i], 0) == 0)
         return prefixes[i];
   return StringSubstr(text, 0, 6);
  }

//+------------------------------------------------------------------+
int EventPhase(const MMControl &control)
  {
   if(control.event_mode != "armed" && control.event_mode != "watch")
      return 0;
   if(control.event_pre_start_utc <= 0 || control.event_active_start_utc <= 0 || control.event_end_utc <= 0)
      return 0;
   long now_utc = (long)g_clock.UtcNow();
   if(now_utc < control.event_pre_start_utc)
      return 0;
   if(now_utc < control.event_active_start_utc)
      return 1;
   if(now_utc <= control.event_end_utc)
      return 2;
   return 3;
  }

//+------------------------------------------------------------------+
string EventPhaseName(const MMControl &control)
  {
   switch(EventPhase(control))
     {
      case 1: return "pre-release-blackout";
      case 2: return "post-release-window";
      case 3: return "expired";
      default: return control.event_mode == "armed" ? "scheduled" : "off";
     }
  }

//+------------------------------------------------------------------+
int EventDirectionForSymbol(const string symbol, const string usd_bias)
  {
   if(usd_bias != "strong" && usd_bias != "weak")
      return MM_SIGNAL_NONE;
   string canonical = MMCanonicalSymbol(symbol);
   if(canonical == "USDJPY" || canonical == "USDCAD" || canonical == "USDCHF")
      return usd_bias == "strong" ? MM_SIGNAL_BUY : MM_SIGNAL_SELL;
   if(canonical == "XAUUSD" || canonical == "XAGUSD" || canonical == "EURUSD" ||
      canonical == "GBPUSD" || canonical == "AUDUSD" || canonical == "NZDUSD")
      return usd_bias == "strong" ? MM_SIGNAL_SELL : MM_SIGNAL_BUY;
   return MM_SIGNAL_NONE;
  }

//+------------------------------------------------------------------+
bool EventSymbolAllowed(const MMControl &control, const string symbol)
  {
   if(control.event_symbols == "")
      return true;
   string canonical = MMCanonicalSymbol(symbol);
   string parts[];
   int count = StringSplit(control.event_symbols, '|', parts);
   for(int i = 0; i < count; i++)
     {
      string item = parts[i];
      StringTrimLeft(item);
      StringTrimRight(item);
      if(item == symbol || MMCanonicalSymbol(item) == canonical)
         return true;
     }
   return false;
  }

//+------------------------------------------------------------------+
double EffectiveDailyLossPercent(const MMControl &control)
  {
   return control.daily_loss_percent >= 0.0 ? control.daily_loss_percent : InpMaxDailyLossPercent;
  }

double EffectiveDrawdownPercent(const MMControl &control)
  {
   return control.drawdown_percent >= 0.0 ? control.drawdown_percent : InpMaxDrawdownPercent;
  }

double EffectiveFloatShieldPercent(const MMControl &control)
  {
   return control.float_shield_percent >= 0.0 ? control.float_shield_percent : InpFloatShieldPercent;
  }

double g_guard_daily_applied   = -1.0;
double g_guard_dd_applied      = -1.0;
double g_guard_shield_applied  = -1.0;

void ApplyGuardCalibration(const MMControl &control)
  {
   double daily   = EffectiveDailyLossPercent(control);
   double dd      = EffectiveDrawdownPercent(control);
   double shield  = EffectiveFloatShieldPercent(control);
   if(daily == g_guard_daily_applied && dd == g_guard_dd_applied && shield == g_guard_shield_applied)
      return;
   double base = g_start_balance > 0.0 ? g_start_balance : AccountInfoDouble(ACCOUNT_BALANCE);
   double dailyLimit  = base * daily / 100.0;
   double maxLoss     = base * dd / 100.0;
   double floatShield = base * shield / 100.0;
   //--- Init re-reads the persisted start balance and daily base, so loss memory is
   //--- preserved; only the money limits rescale to the bot-configured percentages
   if(!g_guard.Init(GetPointer(g_clock), InpMagic, 0.0, dailyLimit, SK_DAY_BASIS_EQUITY,
                    SK_ZONE_UTC, 0, 0, maxLoss, floatShield, 0.0))
     {
      Print("[RISK] guard recalibration failed; keeping previous limits");
      return;
     }
   g_guard_daily_applied  = daily;
   g_guard_dd_applied     = dd;
   g_guard_shield_applied = shield;
   PrintFormat("[RISK] guard calibrated from control | daily %.2f%% ($%.2f) | drawdown %.2f%% ($%.2f) | shield %.2f%% ($%.2f)",
               daily, dailyLimit, dd, maxLoss, shield, floatShield);
  }

double EffectiveRiskPercent(const MMControl &control)
  {
   double risk = control.risk_percent >= 0.0 ? control.risk_percent : InpRiskPercent;
   //--- risk above 5% is only ever applied in explicit micro-scalp mode; every other
   //--- mode keeps the conservative ceiling even if the control file carries more
   double ceiling = EffectiveStrategyMode(control) == "micro-scalp" ? 30.0 : 5.0;
   risk = MathMin(risk, ceiling);
   if(EventPhase(control) == 2 && control.event_risk_percent > 0.0)
      risk = MathMin(risk, control.event_risk_percent);
   return risk;
  }

//+------------------------------------------------------------------+
double EffectiveAtrStopMult(const MMControl &control)
  {
   bool micro_scalp = EffectiveStrategyMode(control) == "micro-scalp";
   double fallback = micro_scalp ? InpMicroScalpStopAtr : InpAtrStopMult;
   return control.atr_stop_mult > 0.0 ? control.atr_stop_mult : fallback;
  }

//+------------------------------------------------------------------+
double EffectiveAtrTargetMult(const MMControl &control)
  {
   bool micro_scalp = EffectiveStrategyMode(control) == "micro-scalp";
   double fallback = micro_scalp ? InpMicroScalpTargetAtr : InpAtrTargetMult;
   return control.atr_target_mult > 0.0 ? control.atr_target_mult : fallback;
  }

//+------------------------------------------------------------------+
int EffectiveMaxSpreadPoints(const MMControl &control)
  {
   int max_spread = control.max_spread_points >= 0 ? control.max_spread_points : InpMaxSpreadPoints;
   if(EventPhase(control) == 2 && control.event_max_spread_points > 0)
      max_spread = max_spread > 0 ? MathMin(max_spread, control.event_max_spread_points) : control.event_max_spread_points;
   return max_spread;
  }

//+------------------------------------------------------------------+
int EffectiveMaxPositions(const MMControl &control)
  {
   int max_positions = control.max_positions;
   if(EventPhase(control) == 2 && control.event_max_positions > 0)
      max_positions = MathMin(max_positions, control.event_max_positions);
   return max_positions;
  }

//+------------------------------------------------------------------+
int EffectiveMaxPositionHoldHours(const MMControl &control)
  {
   int hours = control.max_position_hold_hours >= 0 ? control.max_position_hold_hours : InpMaxPositionHoldHours;
   return MathMax(1, MathMin(hours, 4320));
  }

//+------------------------------------------------------------------+
MMControl ReadControl()
  {
   MMControl control;
   ResetControl(control);
   if(!InpUseControlFile)
      return control;
   ResetLastError();
   int handle = FileOpen(InpControlFile, FILE_READ | FILE_CSV | FILE_ANSI | FILE_SHARE_READ, ',');
   if(handle == INVALID_HANDLE)
      handle = FileOpen(InpControlFile, FILE_READ | FILE_CSV | FILE_ANSI | FILE_SHARE_READ | FILE_COMMON, ',');
   if(handle == INVALID_HANDLE)
      return control;
   control.loaded = true;
   while(!FileIsEnding(handle))
     {
      string key = FileReadString(handle);
      string value = FileReadString(handle);
      StringTrimLeft(key);
      StringTrimRight(key);
      StringTrimLeft(value);
      StringTrimRight(value);
      if(key != "")
         ApplyControlPair(control, key, value);
     }
   FileClose(handle);
   return control;
  }

//+------------------------------------------------------------------+
int TotalPositions()
  {
   int total = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket != 0 && (ulong)PositionGetInteger(POSITION_MAGIC) == InpMagic)
         total++;
     }
   return total;
  }

//+------------------------------------------------------------------+
double TotalFloatingProfit()
  {
   double profit = 0.0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket != 0 && (ulong)PositionGetInteger(POSITION_MAGIC) == InpMagic)
         profit += PositionGetDouble(POSITION_PROFIT);
     }
   return profit;
  }

//+------------------------------------------------------------------+
bool SpreadAcceptable(const string symbol, const double atr, const MMControl &control)
  {
   long spread = SymbolInfoInteger(symbol, SYMBOL_SPREAD);
   int maxSpread = EffectiveMaxSpreadPoints(control);
   if(maxSpread > 0 && spread > maxSpread)
     {
      PrintFormat("[SKIP] %s spread %I64d exceeds maximum %d", symbol, spread, maxSpread);
      return false;
     }
   if(InpMaxSpreadAtrFraction > 0.0 && atr > 0.0)
     {
      double point = SymbolInfoDouble(symbol, SYMBOL_POINT);
      double spread_price = spread * point;
      if(spread_price > atr * InpMaxSpreadAtrFraction)
        {
         PrintFormat("[SKIP] %s spread %.5f exceeds %.2f of ATR %.5f", symbol, spread_price, InpMaxSpreadAtrFraction, atr);
         return false;
        }
     }
   return true;
  }

//+------------------------------------------------------------------+
bool EvaluateStructureBreakout(const int index, const MMSnapshot &snapshot, MMSignal &signal)
  {
   SkSwing swings[];
   if(SkRecentSwings(g_symbols[index], g_active_timeframe, InpSwingK, InpSwingLookback, swings, 3) < 3)
      return false;
   SkSwing newest = swings[0];
   SkSwing middle = swings[1];
   SkSwing oldest = swings[2];
   double point = SymbolInfoDouble(g_symbols[index], SYMBOL_POINT);
   double buffer = InpEntryBufferPoints * point;

   if(oldest.type == -1 && middle.type == 1 && newest.type == -1 &&
      newest.price > oldest.price && newest.price < middle.price)
     {
      double level = middle.price + buffer;
      if(snapshot.close1 > level && snapshot.close2 <= level)
        {
         signal.direction          = MM_SIGNAL_BUY;
         signal.structure_breakout = true;
         signal.structure_stop     = newest.price - InpStopBufferPoints * point;
         signal.reason             = "confirmed higher-low structure breakout";
         return true;
        }
     }
   if(oldest.type == 1 && middle.type == -1 && newest.type == 1 &&
      newest.price < oldest.price && newest.price > middle.price)
     {
      double level = middle.price - buffer;
      if(snapshot.close1 < level && snapshot.close2 >= level)
        {
         signal.direction          = MM_SIGNAL_SELL;
         signal.structure_breakout = true;
         signal.structure_stop     = newest.price + InpStopBufferPoints * point;
         signal.reason             = "confirmed lower-high structure breakout";
         return true;
        }
     }
   return false;
  }

//+------------------------------------------------------------------+
MMSignal EvaluateSignal(const int index, const MMSnapshot &snapshot)
  {
   MMSignal signal;
   signal.direction          = MM_SIGNAL_NONE;
   signal.mean_reversion     = false;
   signal.structure_breakout = false;
   signal.structure_stop     = 0.0;
   signal.regime_multiplier  = 1.0;
   signal.reason             = "no setup";

   if(snapshot.atr_ratio >= InpBlockAtAtrRatio)
     {
      signal.regime_multiplier = 0.0;
      signal.reason = "extreme volatility block";
      return signal;
     }
   if(snapshot.atr_ratio >= InpReduceAtAtrRatio)
      signal.regime_multiplier = InpReducedRiskFactor;
   else if(snapshot.atr_ratio < 0.75)
      signal.regime_multiplier = InpCalmRiskFactor;

   if((InpEntryMode == MM_ENTRY_STRUCTURE || InpEntryMode == MM_ENTRY_HYBRID) &&
      EvaluateStructureBreakout(index, snapshot, signal))
      return signal;
   if(InpEntryMode == MM_ENTRY_STRUCTURE)
      return signal;

   bool trend_up   = snapshot.ema_fast1 > snapshot.ema_slow1 && snapshot.close1 > snapshot.ema_fast1;
   bool trend_down = snapshot.ema_fast1 < snapshot.ema_slow1 && snapshot.close1 < snapshot.ema_fast1;
   bool adx_trend  = snapshot.adx >= InpAdxTrendMin;
   bool adx_range  = snapshot.adx <= InpAdxRangeMax;

   if(InpAllowTrend && adx_trend)
     {
      bool buy_reclaim  = trend_up && snapshot.close2 <= snapshot.ema_fast2 && snapshot.close1 > snapshot.ema_fast1;
      bool sell_reclaim = trend_down && snapshot.close2 >= snapshot.ema_fast2 && snapshot.close1 < snapshot.ema_fast1;
      if(buy_reclaim)
        {
         signal.direction = MM_SIGNAL_BUY;
         signal.reason = "trend pullback buy reclaim";
         return signal;
        }
      if(sell_reclaim)
        {
         signal.direction = MM_SIGNAL_SELL;
         signal.reason = "trend pullback sell reclaim";
         return signal;
        }
     }

   if(InpAllowMeanReversion && adx_range)
     {
      if(snapshot.close1 < snapshot.band_lower && snapshot.rsi <= 32.0)
        {
         signal.direction      = MM_SIGNAL_BUY;
         signal.mean_reversion = true;
         signal.reason         = "range lower-band buy reversion";
         return signal;
        }
      if(snapshot.close1 > snapshot.band_upper && snapshot.rsi >= 68.0)
        {
         signal.direction      = MM_SIGNAL_SELL;
         signal.mean_reversion = true;
         signal.reason         = "range upper-band sell reversion";
         return signal;
        }
     }
   return signal;
  }

//+------------------------------------------------------------------+
bool CandlestickConfirms(const MMSnapshot &snapshot, const MMSignal &signal)
  {
   if(!InpUseCandlestickFilter)
      return true;
   double range1 = snapshot.high1 - snapshot.low1;
   if(range1 <= 0.0 || snapshot.atr <= 0.0)
      return false;
   double body1 = MathAbs(snapshot.close1 - snapshot.open1);
   double body2 = MathAbs(snapshot.close2 - snapshot.open2);
   double upper_wick1 = snapshot.high1 - MathMax(snapshot.open1, snapshot.close1);
   double lower_wick1 = MathMin(snapshot.open1, snapshot.close1) - snapshot.low1;
   double close_location = (snapshot.close1 - snapshot.low1) / range1;

   bool indecision = range1 >= snapshot.atr * 0.25 && body1 / range1 <= 0.12 &&
                     upper_wick1 / range1 >= 0.25 && lower_wick1 / range1 >= 0.25;
   if(InpBlockIndecisionCandles && indecision)
      return false;

   bool bullish_body = snapshot.close1 > snapshot.open1 && body1 >= snapshot.atr * InpMinBodyAtrFraction && close_location >= 0.55;
   bool bearish_body = snapshot.close1 < snapshot.open1 && body1 >= snapshot.atr * InpMinBodyAtrFraction && close_location <= 0.45;
   bool bullish_rejection = lower_wick1 / range1 >= InpRejectionWickFraction && close_location >= 0.55;
   bool bearish_rejection = upper_wick1 / range1 >= InpRejectionWickFraction && close_location <= 0.45;
   bool bullish_engulfing = snapshot.close1 > snapshot.open1 && snapshot.close2 < snapshot.open2 &&
                            snapshot.close1 >= snapshot.open2 && snapshot.open1 <= snapshot.close2 && body1 >= body2 * 0.80;
   bool bearish_engulfing = snapshot.close1 < snapshot.open1 && snapshot.close2 > snapshot.open2 &&
                            snapshot.close1 <= snapshot.open2 && snapshot.open1 >= snapshot.close2 && body1 >= body2 * 0.80;

   if(signal.direction == MM_SIGNAL_BUY)
     {
      if(signal.mean_reversion)
         return bullish_rejection || bullish_engulfing;
      return bullish_body || bullish_rejection || bullish_engulfing;
     }
   if(signal.direction == MM_SIGNAL_SELL)
     {
      if(signal.mean_reversion)
         return bearish_rejection || bearish_engulfing;
      return bearish_body || bearish_rejection || bearish_engulfing;
     }
   return false;
  }

//+------------------------------------------------------------------+
string CsvEscape(const string value)
  {
   string result = value;
   StringReplace(result, "\"", "\"\"");
   if(StringFind(result, ",") >= 0 || StringFind(result, "\n") >= 0 || StringFind(result, "\"") >= 0)
      return "\"" + result + "\"";
   return result;
  }

//+------------------------------------------------------------------+
string CsvCell(const string value)
  {
   return "," + CsvEscape(value);
  }

//+------------------------------------------------------------------+
bool ExecutionTelemetryEnabled()
  {
   if(!InpWriteExecutionTelemetry)
      return false;
   if((bool)MQLInfoInteger(MQL_TESTER) && !InpWriteTesterExecutionTelemetry)
      return false;
   return true;
  }

//+------------------------------------------------------------------+
void AppendExecutionRow(const string row_type, const string event, const string symbol,
                        const string order, const string deal, const string position_id,
                        const string order_type, const string volume, const string intended_price,
                        const string executed_price, const string slippage_points, const string spread_points,
                        const string stop, const string tp, const string retcode,
                        const string retcode_description, const string comment, const string extra)
  {
   if(!ExecutionTelemetryEnabled())
      return;
   int handle = FileOpen(InpExecutionFile, FILE_READ | FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_SHARE_READ);
   if(handle == INVALID_HANDLE)
      return;
   FileSeek(handle, 0, SEEK_END);
   if(FileTell(handle) == 0)
      FileWriteString(handle, "time,row_type,event,symbol,magic,order,deal,position_id,order_type,volume,intended_price,executed_price,slippage_points,spread_points,stop,tp,retcode,retcode_description,comment,extra\n");
   string line = TimeToString(TimeCurrent(), TIME_DATE | TIME_SECONDS)
                 + CsvCell(row_type) + CsvCell(event) + CsvCell(symbol) + CsvCell(IntegerToString((long)InpMagic))
                 + CsvCell(order) + CsvCell(deal) + CsvCell(position_id) + CsvCell(order_type) + CsvCell(volume)
                 + CsvCell(intended_price) + CsvCell(executed_price) + CsvCell(slippage_points) + CsvCell(spread_points)
                 + CsvCell(stop) + CsvCell(tp) + CsvCell(retcode) + CsvCell(retcode_description)
                 + CsvCell(comment) + CsvCell(extra);
   FileWriteString(handle, line + "\n");
   FileClose(handle);
  }

//+------------------------------------------------------------------+
string TransactionSideName(const MqlTradeTransaction &trans)
  {
   if(trans.deal_type == DEAL_TYPE_BUY)
      return "deal_buy";
   if(trans.deal_type == DEAL_TYPE_SELL)
      return "deal_sell";
   if(trans.order_type == ORDER_TYPE_BUY)
      return "buy";
   if(trans.order_type == ORDER_TYPE_SELL)
      return "sell";
   return "";
  }

//+------------------------------------------------------------------+
bool IsOurTransaction(const MqlTradeTransaction &trans)
  {
   if(trans.deal > 0 && HistoryDealSelect(trans.deal) && (ulong)HistoryDealGetInteger(trans.deal, DEAL_MAGIC) == InpMagic)
      return true;
   if(trans.order > 0 && HistoryOrderSelect(trans.order) && (ulong)HistoryOrderGetInteger(trans.order, ORDER_MAGIC) == InpMagic)
      return true;
   if(trans.position > 0 && PositionSelectByTicket(trans.position) && (ulong)PositionGetInteger(POSITION_MAGIC) == InpMagic)
      return true;
   return false;
  }

//+------------------------------------------------------------------+
void WriteExecutionAttempt(const int index, const ENUM_ORDER_TYPE type, const double lots,
                           const double intended_price, const double stop, const double target,
                           const bool opened, const string setup_reason, const string order_comment,
                           const MMControl &control)
  {
   if(!ExecutionTelemetryEnabled())
      return;
   string symbol = g_symbols[index];
   double point = SymbolInfoDouble(symbol, SYMBOL_POINT);
   MqlTick tick;
   bool have_tick = SymbolInfoTick(symbol, tick);
   double spread_points = have_tick && point > 0.0 ? (tick.ask - tick.bid) / point : 0.0;
   double executed = g_traders[index].LastPrice();
   double slippage_points = 0.0;
   bool has_slippage = executed > 0.0 && intended_price > 0.0 && point > 0.0;
   if(has_slippage)
      slippage_points = type == ORDER_TYPE_BUY ? (executed - intended_price) / point
                                               : (intended_price - executed) / point;
   uint retcode = g_traders[index].LastRetcode();
   string retcode_description = g_traders[index].LastRetcodeDescription();
   if(retcode == 0 && retcode_description == "" && !opened)
      retcode_description = "local validation rejected before order submission";
   int minutes_to_session_end = SkMinutesToSessionEnd(symbol, TimeCurrent());
   string extra = "opened=" + (opened ? "true" : "false")
                  + ";mode=" + EffectiveStrategyMode(control)
                  + ";event_phase=" + IntegerToString(EventPhase(control))
                  + ";control_version=" + IntegerToString((long)control.control_version)
                  + ";timeframe=" + EnumToString(g_active_timeframe)
                  + ";minutes_to_session_end=" + IntegerToString(minutes_to_session_end);
   AppendExecutionRow("attempt", setup_reason, symbol,
                      g_traders[index].LastOrder() > 0 ? IntegerToString((long)g_traders[index].LastOrder()) : "",
                      g_traders[index].LastDeal() > 0 ? IntegerToString((long)g_traders[index].LastDeal()) : "",
                      "",
                      type == ORDER_TYPE_BUY ? "buy" : "sell",
                      DoubleToString(lots, 2),
                      intended_price > 0.0 ? DoubleToString(intended_price, 8) : "",
                      executed > 0.0 ? DoubleToString(executed, 8) : "",
                      has_slippage ? DoubleToString(slippage_points, 2) : "",
                      have_tick ? DoubleToString(spread_points, 2) : "",
                      stop > 0.0 ? DoubleToString(stop, 8) : "",
                      target > 0.0 ? DoubleToString(target, 8) : "",
                      retcode > 0 ? IntegerToString((int)retcode) : "",
                      retcode_description,
                      order_comment,
                      extra);
  }

//+------------------------------------------------------------------+
void WriteExitIntents(const int index, const string reason, const MMControl &control)
  {
   if(!ExecutionTelemetryEnabled())
      return;
   string symbol = g_symbols[index];
   double point = SymbolInfoDouble(symbol, SYMBOL_POINT);
   MqlTick tick;
   bool have_tick = SymbolInfoTick(symbol, tick);
   double spread_points = have_tick && point > 0.0 ? (tick.ask - tick.bid) / point : 0.0;
   int minutes_to_session_end = SkMinutesToSessionEnd(symbol, TimeCurrent());
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0)
         continue;
      if((ulong)PositionGetInteger(POSITION_MAGIC) != InpMagic || PositionGetString(POSITION_SYMBOL) != symbol)
         continue;
      bool buy = (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
      string extra = "mode=" + EffectiveStrategyMode(control)
                     + ";event_phase=" + IntegerToString(EventPhase(control))
                     + ";control_version=" + IntegerToString((long)control.control_version)
                     + ";timeframe=" + EnumToString(g_active_timeframe)
                     + ";minutes_to_session_end=" + IntegerToString(minutes_to_session_end);
      AppendExecutionRow("exit-intent", reason, symbol,
                         "", "", IntegerToString(PositionGetInteger(POSITION_IDENTIFIER)),
                         buy ? "buy" : "sell",
                         DoubleToString(PositionGetDouble(POSITION_VOLUME), 2),
                         DoubleToString(PositionGetDouble(POSITION_PRICE_OPEN), 8),
                         DoubleToString(PositionGetDouble(POSITION_PRICE_CURRENT), 8),
                         "",
                         have_tick ? DoubleToString(spread_points, 2) : "",
                         PositionGetDouble(POSITION_SL) > 0.0 ? DoubleToString(PositionGetDouble(POSITION_SL), 8) : "",
                         PositionGetDouble(POSITION_TP) > 0.0 ? DoubleToString(PositionGetDouble(POSITION_TP), 8) : "",
                         "",
                         "EA requested protective close",
                         PositionGetString(POSITION_COMMENT),
                         extra);
     }
  }

//+------------------------------------------------------------------+
void WriteStopModification(const int index, const ulong ticket, const string reason,
                           const double previous_stop, const double new_stop,
                           const double trigger_price, const MMControl &control)
  {
   if(!ExecutionTelemetryEnabled())
      return;
   if(!PositionSelectByTicket(ticket))
      return;
   string symbol = g_symbols[index];
   double point = SymbolInfoDouble(symbol, SYMBOL_POINT);
   MqlTick tick;
   bool have_tick = SymbolInfoTick(symbol, tick);
   double spread_points = have_tick && point > 0.0 ? (tick.ask - tick.bid) / point : 0.0;
   bool buy = (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
   uint retcode = g_traders[index].LastRetcode();
   string extra = "mode=" + EffectiveStrategyMode(control)
                  + ";event_phase=" + IntegerToString(EventPhase(control))
                  + ";control_version=" + IntegerToString((long)control.control_version)
                  + ";timeframe=" + EnumToString(g_active_timeframe)
                  + ";minutes_to_session_end=" + IntegerToString(SkMinutesToSessionEnd(symbol, TimeCurrent()))
                  + ";previous_stop=" + DoubleToString(previous_stop, 8)
                  + ";new_stop=" + DoubleToString(new_stop, 8)
                  + ";trigger_price=" + DoubleToString(trigger_price, 8);
   AppendExecutionRow("stop-modification", reason, symbol,
                      "", "", IntegerToString(PositionGetInteger(POSITION_IDENTIFIER)),
                      buy ? "buy" : "sell",
                      DoubleToString(PositionGetDouble(POSITION_VOLUME), 2),
                      previous_stop > 0.0 ? DoubleToString(previous_stop, 8) : "",
                      DoubleToString(new_stop, 8),
                      "",
                      have_tick ? DoubleToString(spread_points, 2) : "",
                      DoubleToString(new_stop, 8),
                      PositionGetDouble(POSITION_TP) > 0.0 ? DoubleToString(PositionGetDouble(POSITION_TP), 8) : "",
                      retcode > 0 ? IntegerToString((int)retcode) : "",
                      g_traders[index].LastRetcodeDescription(),
                      PositionGetString(POSITION_COMMENT),
                      extra);
  }

//+------------------------------------------------------------------+
void CloseAllWithTelemetry(const int index, const string reason, const MMControl &control)
  {
   WriteExitIntents(index, reason, control);
   g_traders[index].CloseAll(reason);
  }

//+------------------------------------------------------------------+
bool BiasAllows(const MMControl &control, const int direction)
  {
   if(control.ai_bias == "blocked")
      return false;
   if(control.ai_bias == "long_only" && direction != MM_SIGNAL_BUY)
      return false;
   if(control.ai_bias == "short_only" && direction != MM_SIGNAL_SELL)
      return false;
   return true;
  }

//+------------------------------------------------------------------+
bool AutonomyAllowsEntry(const MMControl &control)
  {
   //--- blocked tiers: never enter (legacy manual-guarded maps to analysis-only)
   if(control.autonomy_level == "manual-guarded" || control.autonomy_level == "analysis-only")
      return false;
   //--- gated tiers: entries require a fresh validated supervisor analysis
   //--- (legacy ml-gated-autonomous maps to guided-autonomous); analysis-signal
   //--- is advisory and full/guarded-autonomous needs no gate
   if(control.autonomy_level != "ml-gated-autonomous" &&
      control.autonomy_level != "guided-autonomous" &&
      control.autonomy_level != "semi-autonomous")
      return true;
   long utc_now = (long)g_clock.UtcNow();
   if(control.analysis_valid_until_epoch <= 0 || utc_now > control.analysis_valid_until_epoch)
      return false;
   if(control.analysis_signal != "long_only" && control.analysis_signal != "short_only")
      return false;
   if(control.analysis_signal != control.ai_bias)
      return false;
   return control.analysis_confidence > 0.0;
  }

//+------------------------------------------------------------------+
bool TryEnter(const int index, const MMSnapshot &snapshot, const MMSignal &signal, const MMControl &control)
  {
   if(signal.direction == MM_SIGNAL_NONE || signal.regime_multiplier <= 0.0)
     {
      SetGateStatus(index, signal.reason, signal.reason);
      return false;
     }
   if(!AutonomyAllowsEntry(control))
     {
      PrintFormat("[SKIP] %s autonomy level %s has no fresh validated pre-trade analysis", g_symbols[index], control.autonomy_level);
      SetGateStatus(index, "no fresh autonomous pre-trade analysis", signal.reason);
      return false;
     }
   if(!BiasAllows(control, signal.direction))
     {
      PrintFormat("[SKIP] %s AI bias %s blocks %s", g_symbols[index], control.ai_bias,
                  signal.direction == MM_SIGNAL_BUY ? "buy" : "sell");
      SetGateStatus(index, "AI/model bias blocks direction", signal.reason);
      return false;
     }
   int event_phase = EventPhase(control);
   if(event_phase == 1)
     {
      PrintFormat("[SKIP] %s volatile-event pre-release blackout", g_symbols[index]);
      SetGateStatus(index, "volatile-event pre-release blackout", signal.reason);
      return false;
     }
   if(event_phase == 2)
     {
      int event_direction = EventDirectionForSymbol(g_symbols[index], control.event_usd_bias);
      if(!EventSymbolAllowed(control, g_symbols[index]))
        {
         PrintFormat("[SKIP] %s is outside the approved volatile-event symbol list", g_symbols[index]);
         SetGateStatus(index, "symbol outside approved event list", signal.reason);
         return false;
        }
      if(event_direction == MM_SIGNAL_NONE || signal.direction != event_direction)
        {
         PrintFormat("[SKIP] %s volatile-event gate blocks %s; USD bias %s requires direction %d",
                     g_symbols[index], signal.direction == MM_SIGNAL_BUY ? "buy" : "sell", control.event_usd_bias, event_direction);
         SetGateStatus(index, "event direction gate blocks setup", signal.reason);
         return false;
        }
     }
   if(g_traders[index].Count() > 0 || TotalPositions() >= EffectiveMaxPositions(control))
     {
      SetGateStatus(index, "position already open or maximum positions reached", signal.reason);
      return false;
     }
   if(TimeCurrent() < g_next_entry_allowed[index])
     {
      SetGateStatus(index, "entry cooldown active", signal.reason);
      return false;
     }
   if(!SpreadAcceptable(g_symbols[index], snapshot.atr, control))
     {
      SetGateStatus(index, "spread/ATR cost gate rejected", signal.reason);
      return false;
     }
   if(!CandlestickConfirms(snapshot, signal))
     {
      PrintFormat("[SKIP] %s candlestick confirmation rejected %s", g_symbols[index], signal.reason);
      SetGateStatus(index, "candlestick confirmation rejected", signal.reason);
      return false;
     }
   if(InpUseSessionFilter && !SkInWindow(SkMinuteOfDay(g_clock.UtcNow()), InpSessionStartUtc * 60, InpSessionEndUtc * 60))
     {
      SetGateStatus(index, "outside configured session window", signal.reason);
      return false;
     }

   int left = SkMinutesToSessionEnd(g_symbols[index], TimeCurrent());
   if(left < 0)
     {
      PrintFormat("[SKIP] %s market is closed", g_symbols[index]);
      g_next_entry_allowed[index] = TimeCurrent() + InpEntryCooldownMinutes * 60;
      SetGateStatus(index, "market closed", signal.reason);
      return false;
     }
   if(InpNoEntryBeforeEnd >= 0 && left <= InpNoEntryBeforeEnd)
     {
      PrintFormat("[SKIP] %s too close to session end", g_symbols[index]);
      SetGateStatus(index, "too close to session end", signal.reason);
      return false;
     }

   MqlTick tick;
   if(!SymbolInfoTick(g_symbols[index], tick))
     {
      SetGateStatus(index, "current tick unavailable", signal.reason);
      return false;
     }
   ENUM_ORDER_TYPE type = signal.direction == MM_SIGNAL_BUY ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   double entry = type == ORDER_TYPE_BUY ? tick.ask : tick.bid;
   bool micro_scalp = EffectiveStrategyMode(control) == "micro-scalp";
   double stopDistance  = snapshot.atr * EffectiveAtrStopMult(control);
   double trendTargetDistance = snapshot.atr * EffectiveAtrTargetMult(control);
   double stop = 0.0;
   double target = 0.0;

   if(micro_scalp)
     {
      //--- cost-aware gate: when the spread consumes too much of the stop distance,
      //--- transaction costs dominate the expectancy before the market even moves
      double spread = tick.ask - tick.bid;
      if(stopDistance <= 0.0)
        {
         SetGateStatus(index, "invalid micro-scalp stop distance", signal.reason);
         return false;
        }
      if(InpMicroScalpSpreadMaxFrac > 0.0 && spread > stopDistance * InpMicroScalpSpreadMaxFrac)
        {
         PrintFormat("[SKIP] %s micro-scalp spread %.5f exceeds %.0f%% of stop distance %.5f",
                     g_symbols[index], spread, InpMicroScalpSpreadMaxFrac * 100.0, stopDistance);
         SetGateStatus(index, "micro-scalp spread consumes too much of stop", signal.reason);
         return false;
        }
      if(type == ORDER_TYPE_BUY)
        {
         stop   = entry - stopDistance;
         target = entry + trendTargetDistance;
        }
      else
        {
         stop   = entry + stopDistance;
         target = entry - trendTargetDistance;
        }
     }
   else if(signal.structure_breakout)
     {
      stop = signal.structure_stop;
      double structuralDistance = type == ORDER_TYPE_BUY ? entry - stop : stop - entry;
      double point = SymbolInfoDouble(g_symbols[index], SYMBOL_POINT);
      if(structuralDistance <= 2.0 * point)
        {
         SetGateStatus(index, "structure stop too close to entry", signal.reason);
         return false;
        }
      if(InpMaxStructureStopAtr > 0.0 && structuralDistance > snapshot.atr * InpMaxStructureStopAtr)
        {
         PrintFormat("[SKIP] %s structure stop %.5f exceeds %.2f ATR", g_symbols[index], structuralDistance, InpMaxStructureStopAtr);
         SetGateStatus(index, "structure stop exceeds ATR cap", signal.reason);
         return false;
        }
      target = type == ORDER_TYPE_BUY ? entry + structuralDistance * InpBreakoutRewardRisk
                                      : entry - structuralDistance * InpBreakoutRewardRisk;
     }
   else if(type == ORDER_TYPE_BUY)
     {
      stop = entry - stopDistance;
      target = signal.mean_reversion ? snapshot.band_middle : entry + trendTargetDistance;
     }
   else
     {
      stop = entry + stopDistance;
      target = signal.mean_reversion ? snapshot.band_middle : entry - trendTargetDistance;
     }
   stop   = SkNormalizePrice(g_symbols[index], stop);
   target = SkNormalizePrice(g_symbols[index], target);

   double balance = AccountInfoDouble(ACCOUNT_BALANCE);
   double wantedRisk = balance * EffectiveRiskPercent(control) / 100.0;
   wantedRisk *= control.risk_multiplier * signal.regime_multiplier;
   double budget = g_guard.RiskBudget(wantedRisk, InpMagic);
   if(budget <= 0.0)
     {
      PrintFormat("[RISK] %s no remaining risk budget", g_symbols[index]);
      SetGateStatus(index, "daily/drawdown risk budget exhausted", signal.reason);
      return false;
     }

   double lots = SkLotsForRisk(g_symbols[index], type, entry, stop, budget, InpCommissionPerLot);
   if(lots <= 0.0)
     {
      SetGateStatus(index, "risk-sized volume below broker minimum", signal.reason);
      return false;
     }
   if(!SkMarginOk(g_symbols[index], type, lots, entry, InpMarginUse))
     {
      PrintFormat("[RISK] %s margin check failed", g_symbols[index]);
      SetGateStatus(index, "margin check failed", signal.reason);
      return false;
     }

   PrintFormat("[ENTRY] %s %s lots %.2f | %s | risk %.2f | ATRx %.2f | regime x%.2f",
               g_symbols[index], type == ORDER_TYPE_BUY ? "BUY" : "SELL", lots, signal.reason,
               budget, snapshot.atr_ratio, control.risk_multiplier * signal.regime_multiplier);
   string order_comment = InpOrderComment;
   if(EventPhase(control) == 2)
     {
      string event_tag = "|EV" + StringSubstr(control.event_key, 0, 6);
      int prefix_len = 31 - StringLen(event_tag);
      if(prefix_len < 0)
         prefix_len = 0;
      order_comment = StringSubstr(InpOrderComment, 0, prefix_len) + event_tag;
     }
   bool opened = g_traders[index].Market(type, lots, stop, target, order_comment);
   WriteExecutionAttempt(index, type, lots, entry, stop, target, opened, signal.reason, order_comment, control);
   if(opened)
      SetGateStatus(index, "entry order accepted", signal.reason);
   else
     {
      string failure = g_traders[index].LastRetcodeDescription();
      SetGateStatus(index, failure != "" ? "order rejected: " + failure : "order rejected by local validation", signal.reason);
      g_next_entry_allowed[index] = TimeCurrent() + MathMax(1, InpEntryCooldownMinutes) * 60;
     }
   return opened;
  }

//+------------------------------------------------------------------+
void ManageBreakEven(const int index, const MMSnapshot &snapshot, const MMControl &control)
  {
   if(!InpUseBreakEvenLock || InpBreakEvenTriggerAtr <= 0.0 || snapshot.atr <= 0.0)
      return;
   string symbol = g_symbols[index];
   double point = SymbolInfoDouble(symbol, SYMBOL_POINT);
   double buffer = MathMax(0, InpBreakEvenBufferPoints) * point;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0)
         continue;
      if((ulong)PositionGetInteger(POSITION_MAGIC) != InpMagic || PositionGetString(POSITION_SYMBOL) != symbol)
         continue;
      bool buy = PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
      double open = PositionGetDouble(POSITION_PRICE_OPEN);
      double current = PositionGetDouble(POSITION_PRICE_CURRENT);
      double favorable = buy ? current - open : open - current;
      if(favorable < snapshot.atr * InpBreakEvenTriggerAtr)
         continue;
      double lock_price = buy ? open + buffer : open - buffer;
      double previous_stop = PositionGetDouble(POSITION_SL);
      if(g_traders[index].ImproveStop(ticket, lock_price))
        {
         PrintFormat("[RISK] %s break-even lock improved #%I64u after %.2f ATR favorable move", symbol, ticket, favorable / snapshot.atr);
         WriteStopModification(index, ticket, "break-even lock", previous_stop, lock_price, current, control);
        }
     }
  }

//+------------------------------------------------------------------+
void ManageSessionRisk(const int index, const MMControl &control)
  {
   string mode = EffectiveStrategyMode(control);
   bool intraday = g_active_timeframe == PERIOD_M1 || g_active_timeframe == PERIOD_M5 ||
                   g_active_timeframe == PERIOD_M15 || g_active_timeframe == PERIOD_M30;
   bool flatten = mode == "scalp" || mode == "micro-scalp" || (mode == "adaptive" && intraday);
   if(!flatten || InpScalpFlattenBeforeEndMinutes <= 0)
      return;
   if(g_traders[index].Count() == 0)
      return;
   int left = SkMinutesToSessionEnd(g_symbols[index], TimeCurrent());
   if(left >= 0 && left <= InpScalpFlattenBeforeEndMinutes)
      CloseAllWithTelemetry(index, "scalp session-end flatten", control);
  }

//+------------------------------------------------------------------+
void ManageTimeExits(const int index, const MMControl &control)
  {
   int max_hours = EffectiveMaxPositionHoldHours(control);
   bool micro_scalp = EffectiveStrategyMode(control) == "micro-scalp";
   if(max_hours <= 0 && !(micro_scalp && InpMicroScalpMaxHoldMinutes > 0))
      return;
   string symbol = g_symbols[index];
   datetime cutoff = max_hours > 0 ? TimeCurrent() - max_hours * 3600 : 0;
   datetime scalp_cutoff = (micro_scalp && InpMicroScalpMaxHoldMinutes > 0)
                           ? TimeCurrent() - InpMicroScalpMaxHoldMinutes * 60 : 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0)
         continue;
      if((ulong)PositionGetInteger(POSITION_MAGIC) != InpMagic || PositionGetString(POSITION_SYMBOL) != symbol)
         continue;
      datetime opened = (datetime)PositionGetInteger(POSITION_TIME);
      bool max_hours_hit = cutoff > 0 && opened <= cutoff;
      bool scalp_hit = scalp_cutoff > 0 && opened <= scalp_cutoff;
      if(max_hours_hit || scalp_hit)
        {
         PrintFormat("[EXIT] %s %s for #%I64u", symbol,
                     scalp_hit ? "micro-scalp maximum holding minutes reached" : "maximum holding period reached",
                     ticket);
         CloseAllWithTelemetry(index, scalp_hit ? "micro-scalp time exit" : "maximum holding period", control);
         break;
        }
     }
  }

//+------------------------------------------------------------------+
void ManageTrailing(const int index, const MMSnapshot &snapshot, const MMControl &control)
  {
   if(InpTrailTriggerAtr <= 0.0 || InpTrailDistanceAtr <= 0.0)
      return;
   string symbol = g_symbols[index];
   if(SkMinutesToSessionEnd(symbol, TimeCurrent()) < 0)
      return;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0)
         continue;
      if((ulong)PositionGetInteger(POSITION_MAGIC) != InpMagic || PositionGetString(POSITION_SYMBOL) != symbol)
         continue;
      bool buy = PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
      double open = PositionGetDouble(POSITION_PRICE_OPEN);
      double current = PositionGetDouble(POSITION_PRICE_CURRENT);
      double previous_stop = PositionGetDouble(POSITION_SL);
      if(buy && current >= open + snapshot.atr * InpTrailTriggerAtr)
        {
         double candidate = current - snapshot.atr * InpTrailDistanceAtr;
         if(g_traders[index].ImproveStop(ticket, candidate))
            WriteStopModification(index, ticket, "trailing stop", previous_stop, candidate, current, control);
        }
      if(!buy && current <= open - snapshot.atr * InpTrailTriggerAtr)
        {
         double candidate = current + snapshot.atr * InpTrailDistanceAtr;
         if(g_traders[index].ImproveStop(ticket, candidate))
            WriteStopModification(index, ticket, "trailing stop", previous_stop, candidate, current, control);
        }
     }
  }

//+------------------------------------------------------------------+
bool CatastrophicOverrideActive(const MMControl &control)
  {
   return control.catastrophic_override && control.catastrophic_override_expiry_utc > (long)g_clock.UtcNow();
  }

//+------------------------------------------------------------------+
bool EnforceGuards(const MMControl &control)
  {
   ApplyGuardCalibration(control);
   g_guard.Update();
   if(InpCatastrophicEquityFloorPercent > 0.0 && !g_catastrophic_halted)
     {
      double floor_equity = g_start_balance * InpCatastrophicEquityFloorPercent / 100.0;
      double equity = AccountInfoDouble(ACCOUNT_EQUITY);
      bool floor_hit = g_start_balance > 0.0 && equity <= floor_equity;
      if(floor_hit && CatastrophicOverrideActive(control))
        {
         if(!g_catastrophic_override_logged)
           {
            g_catastrophic_override_logged = true;
            PrintFormat("[RISK] catastrophic equity floor overridden manually until %s: equity %.2f <= %.2f",
                        TimeToString((datetime)control.catastrophic_override_expiry_utc, TIME_DATE | TIME_SECONDS),
                        equity, floor_equity);
           }
        }
      else if(floor_hit)
        {
         g_catastrophic_halted = true;
         PrintFormat("[RISK] catastrophic equity floor hit: equity %.2f <= %.2f (%.1f%% of start balance)",
                     equity, floor_equity, InpCatastrophicEquityFloorPercent);
        }
      else
         g_catastrophic_override_logged = false;
     }
   if(g_catastrophic_halted)
     {
      for(int i = 0; i < g_symbol_count; i++)
         if(g_symbols[i] != "")
            CloseAllWithTelemetry(i, "catastrophic equity floor", control);
      return false;
     }
   if(control.kill_switch || control.news_block)
     {
      for(int i = 0; i < g_symbol_count; i++)
         if(g_symbols[i] != "")
            CloseAllWithTelemetry(i, control.kill_switch ? "dashboard kill switch" : "AI news block", control);
      return false;
     }
   bool drawdown_override = CatastrophicOverrideActive(control);
   if(!drawdown_override && g_guard.ShieldHit())
      for(int i = 0; i < g_symbol_count; i++)
         if(g_symbols[i] != "")
            CloseAllWithTelemetry(i, "floating-loss shield", control);
   if(!drawdown_override && g_guard.Halted())
     {
      for(int i = 0; i < g_symbol_count; i++)
         if(g_symbols[i] != "")
            CloseAllWithTelemetry(i, "account loss limit", control);
      return false;
     }
   return true;
  }

//+------------------------------------------------------------------+
void EvaluateAll(const MMControl &control)
  {
   for(int i = 0; i < g_symbol_count; i++)
     {
      if(g_symbols[i] == "")
         continue;
      ManageSessionRisk(i, control);
      ManageTimeExits(i, control);
      MMSnapshot snapshot;
      if(!ReadSnapshot(i, snapshot))
        {
         SetGateStatus(i, "market snapshot unavailable");
         continue;
        }
      ManageBreakEven(i, snapshot, control);
      ManageTrailing(i, snapshot, control);
      if(!control.enabled)
        {
         SetGateStatus(i, "trading disabled by control plane");
         continue;
        }
      if(control.kill_switch)
        {
         SetGateStatus(i, "global kill switch engaged");
         continue;
        }
      if(control.news_block)
        {
         SetGateStatus(i, "news blackout active");
         continue;
        }
      if(!g_bars[i].IsNew())
        {
         SetGateStatus(i, "waiting for new closed bar");
         continue;
        }
      UpdateGateMetrics(i, snapshot);
      MMSignal signal = EvaluateSignal(i, snapshot);
      if(signal.direction == MM_SIGNAL_NONE)
         SetGateStatus(i, signal.reason, "no setup");
      else
         TryEnter(i, snapshot, signal, control);
     }
  }

//+------------------------------------------------------------------+
string JsonEscape(const string value)
  {
   string result = value;
   StringReplace(result, "\\", "\\\\");
   StringReplace(result, "\"", "\\\"");
   return result;
  }

//+------------------------------------------------------------------+
string DealTypeName(const long type)
  {
   if(type == DEAL_TYPE_BUY) return "buy";
   if(type == DEAL_TYPE_SELL) return "sell";
   if(type == DEAL_TYPE_BALANCE) return "balance";
   if(type == DEAL_TYPE_CREDIT) return "credit";
   if(type == DEAL_TYPE_CHARGE) return "charge";
   if(type == DEAL_TYPE_CORRECTION) return "correction";
   if(type == DEAL_TYPE_BONUS) return "bonus";
   if(type == DEAL_TYPE_COMMISSION) return "commission";
   if(type == DEAL_TYPE_COMMISSION_DAILY) return "commission-daily";
   if(type == DEAL_TYPE_COMMISSION_MONTHLY) return "commission-monthly";
   if(type == DEAL_TYPE_INTEREST) return "interest";
   if(type == DEAL_TYPE_BUY_CANCELED) return "buy-canceled";
   if(type == DEAL_TYPE_SELL_CANCELED) return "sell-canceled";
   return "other";
  }

//+------------------------------------------------------------------+
string DealEntryName(const long entry)
  {
   switch((int)entry)
     {
      case DEAL_ENTRY_IN: return "in";
      case DEAL_ENTRY_OUT: return "out";
      case DEAL_ENTRY_INOUT: return "inout";
      case DEAL_ENTRY_OUT_BY: return "outby";
      default: return "";
     }
  }

//+------------------------------------------------------------------+
void WriteTrades()
  {
   if((bool)MQLInfoInteger(MQL_TESTER))
      return;
   int handle = FileOpen(InpTradesFile, FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_SHARE_READ);
   if(handle == INVALID_HANDLE)
      return;

   string json = "{\"timestamp\":\"" + TimeToString(TimeCurrent(), TIME_DATE | TIME_SECONDS) + "\"";
   json += ",\"account\":" + IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN));
   json += ",\"server\":\"" + JsonEscape(AccountInfoString(ACCOUNT_SERVER)) + "\"";
   json += ",\"currency\":\"" + JsonEscape(AccountInfoString(ACCOUNT_CURRENCY)) + "\"";
   json += StringFormat(",\"equity\":%.2f,\"balance\":%.2f,\"floating_profit\":%.2f,\"margin\":%.2f,\"free_margin\":%.2f,\"margin_level\":%.2f",
                        AccountInfoDouble(ACCOUNT_EQUITY), AccountInfoDouble(ACCOUNT_BALANCE),
                        AccountInfoDouble(ACCOUNT_PROFIT), AccountInfoDouble(ACCOUNT_MARGIN),
                        AccountInfoDouble(ACCOUNT_MARGIN_FREE), AccountInfoDouble(ACCOUNT_MARGIN_LEVEL));

   json += ",\"positions\":[";
   int position_total = PositionsTotal();
   int positions_written = 0;
   for(int i = 0; i < position_total; i++)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0)
         continue;
      string symbol = PositionGetString(POSITION_SYMBOL);
      int digits = (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS);
      if(positions_written > 0)
         json += ",";
      json += "{\"ticket\":" + IntegerToString((long)ticket);
      json += ",\"symbol\":\"" + JsonEscape(symbol) + "\"";
      json += ",\"type\":\"" + ((ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY ? "buy" : "sell") + "\"";
      json += StringFormat(",\"volume\":%.2f", PositionGetDouble(POSITION_VOLUME));
      json += ",\"open_time\":\"" + TimeToString((datetime)PositionGetInteger(POSITION_TIME), TIME_DATE | TIME_SECONDS) + "\"";
      json += ",\"open_price\":" + DoubleToString(PositionGetDouble(POSITION_PRICE_OPEN), digits);
      json += ",\"current_price\":" + DoubleToString(PositionGetDouble(POSITION_PRICE_CURRENT), digits);
      json += ",\"sl\":" + DoubleToString(PositionGetDouble(POSITION_SL), digits);
      json += ",\"tp\":" + DoubleToString(PositionGetDouble(POSITION_TP), digits);
      json += StringFormat(",\"profit\":%.2f,\"swap\":%.2f", PositionGetDouble(POSITION_PROFIT), PositionGetDouble(POSITION_SWAP));
      json += StringFormat(",\"contract_size\":%.2f,\"tick_size\":%s,\"tick_value\":%.5f",
                           SymbolInfoDouble(symbol, SYMBOL_TRADE_CONTRACT_SIZE),
                           DoubleToString(SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_SIZE), digits),
                           SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_VALUE));
      json += ",\"magic\":" + IntegerToString(PositionGetInteger(POSITION_MAGIC));
      json += ",\"comment\":\"" + JsonEscape(PositionGetString(POSITION_COMMENT)) + "\"";
      json += "}";
      positions_written++;
     }
   json += "]";

   json += ",\"deals\":[";
   datetime from = TimeCurrent() - (datetime)MathMax(1, InpTradesHistoryDays) * 86400;
   int written = 0;
   if(HistorySelect(from, TimeCurrent()))
     {
      int total = HistoryDealsTotal();
      int first = MathMax(0, total - MathMax(1, InpMaxDealsReported));
      for(int i = first; i < total; i++)
        {
         ulong ticket = HistoryDealGetTicket(i);
         if(ticket == 0)
            continue;
         string symbol = HistoryDealGetString(ticket, DEAL_SYMBOL);
         int digits = symbol != "" ? (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS) : 2;
         if(written > 0)
            json += ",";
         json += "{\"ticket\":" + IntegerToString((long)ticket);
         json += ",\"order\":" + IntegerToString(HistoryDealGetInteger(ticket, DEAL_ORDER));
         json += ",\"position_id\":" + IntegerToString(HistoryDealGetInteger(ticket, DEAL_POSITION_ID));
         json += ",\"time\":\"" + TimeToString((datetime)HistoryDealGetInteger(ticket, DEAL_TIME), TIME_DATE | TIME_SECONDS) + "\"";
         json += ",\"symbol\":\"" + JsonEscape(symbol) + "\"";
         json += ",\"type\":\"" + DealTypeName(HistoryDealGetInteger(ticket, DEAL_TYPE)) + "\"";
         json += ",\"entry\":\"" + DealEntryName(HistoryDealGetInteger(ticket, DEAL_ENTRY)) + "\"";
         json += StringFormat(",\"volume\":%.2f", HistoryDealGetDouble(ticket, DEAL_VOLUME));
         json += ",\"price\":" + DoubleToString(HistoryDealGetDouble(ticket, DEAL_PRICE), digits);
         json += StringFormat(",\"commission\":%.2f,\"swap\":%.2f,\"profit\":%.2f",
                              HistoryDealGetDouble(ticket, DEAL_COMMISSION),
                              HistoryDealGetDouble(ticket, DEAL_SWAP),
                              HistoryDealGetDouble(ticket, DEAL_PROFIT));
         json += ",\"magic\":" + IntegerToString(HistoryDealGetInteger(ticket, DEAL_MAGIC));
         json += ",\"comment\":\"" + JsonEscape(HistoryDealGetString(ticket, DEAL_COMMENT)) + "\"";
         json += "}";
         written++;
        }
     }
   json += "]}";
   FileWriteString(handle, json);
   FileClose(handle);
  }

//+------------------------------------------------------------------+
void WriteStatus(const MMControl &control)
  {
   if(!InpWriteStatusFile)
      return;
   datetime now = TimeCurrent();
   if(g_last_status_write != 0 && now - g_last_status_write < MathMax(1, InpStatusSeconds))
      return;
   int handle = FileOpen(InpStatusFile, FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_SHARE_READ);
   if(handle == INVALID_HANDLE)
      return;
   g_last_status_write = now;
   string json = StringFormat(
      "{\"timestamp\":\"%s\",\"account\":%I64d,\"magic\":%I64u,\"enabled\":%s,\"kill_switch\":%s,\"halted\":%s,\"control_loaded\":%s,\"equity\":%.2f,\"balance\":%.2f,\"floating_profit\":%.2f,\"positions\":%d,\"symbols\":\"%s\",\"timeframe\":\"%s\",\"strategy_mode\":\"%s\",\"risk_multiplier\":%.2f,\"ai_bias\":\"%s\",\"control_version\":%I64d,\"risk_percent\":%.2f,\"max_spread_points\":%d,\"catastrophic_halted\":%s,\"catastrophic_override_active\":%s,\"catastrophic_override_expiry_utc\":%I64d,\"max_position_hold_hours\":%d,\"event_mode\":\"%s\",\"event_key\":\"%s\",\"event_phase\":\"%s\",\"event_usd_bias\":\"%s\",\"event_type\":\"%s\",\"event_symbols\":\"%s\",\"event_source\":\"%s\"}",
      TimeToString(TimeCurrent(), TIME_DATE | TIME_SECONDS),
      AccountInfoInteger(ACCOUNT_LOGIN), InpMagic,
      control.enabled ? "true" : "false",
      control.kill_switch ? "true" : "false",
      g_guard.Halted() ? "true" : "false",
      control.loaded ? "true" : "false",
      AccountInfoDouble(ACCOUNT_EQUITY), AccountInfoDouble(ACCOUNT_BALANCE),
      TotalFloatingProfit(), TotalPositions(), g_symbols_key, EnumToString(g_active_timeframe), EffectiveStrategyMode(control),
      control.risk_multiplier, control.ai_bias, control.control_version,
      EffectiveRiskPercent(control), EffectiveMaxSpreadPoints(control),
      g_catastrophic_halted ? "true" : "false", CatastrophicOverrideActive(control) ? "true" : "false", control.catastrophic_override_expiry_utc, EffectiveMaxPositionHoldHours(control),
      control.event_mode, control.event_key, EventPhaseName(control), control.event_usd_bias,
      control.event_type, control.event_symbols, control.event_source);
   if(StringLen(json) > 0 && StringGetCharacter(json, StringLen(json) - 1) == '}')
      json = StringSubstr(json, 0, StringLen(json) - 1);
   json += ",\"gate_status\":[";
   bool first_gate = true;
   for(int gate_index = 0; gate_index < g_symbol_count; gate_index++)
     {
      if(g_symbols[gate_index] == "")
         continue;
      if(!first_gate)
         json += ",";
      first_gate = false;
      string spread_json = g_gate_spread_points[gate_index] >= 0.0 ? DoubleToString(g_gate_spread_points[gate_index], 2) : "null";
      string gate_updated = g_gate_updated[gate_index] > 0 ? TimeToString(g_gate_updated[gate_index], TIME_DATE | TIME_SECONDS) : "";
      json += StringFormat("{\"symbol\":\"%s\",\"reason\":\"%s\",\"setup\":\"%s\",\"spread_points\":%s,\"atr_ratio\":%.2f,\"updated\":\"%s\"}",
                           JsonEscape(g_symbols[gate_index]), JsonEscape(g_gate_reason[gate_index]), JsonEscape(g_gate_setup[gate_index]),
                           spread_json, g_gate_atr_ratio[gate_index], gate_updated);
     }
   json += "]}";
   FileWriteString(handle, json);
   FileClose(handle);
   WriteTrades();
  }

//+------------------------------------------------------------------+
int OnInit()
  {
   if(InpRiskPercent <= 0.0 || InpRiskPercent > 5.0)
     {
      Print("[INIT] InpRiskPercent must be in (0, 5]");
      return INIT_PARAMETERS_INCORRECT;
     }
   if(InpEmaFast < 2 || InpEmaSlow <= InpEmaFast || InpAtrPeriod < 2 || InpAdxPeriod < 2 || InpRsiPeriod < 2)
     {
      Print("[INIT] Invalid indicator periods");
      return INIT_PARAMETERS_INCORRECT;
     }
   if(InpMarginUse <= 0.0 || InpMarginUse > 1.0 || InpMaxPositions < 1 || InpMaxPositions > MM_MAX_SYMBOLS)
     {
      Print("[INIT] Invalid margin or position inputs");
      return INIT_PARAMETERS_INCORRECT;
     }
   if(InpSwingK < 1 || InpSwingLookback < 2 * InpSwingK + 2 || InpBreakoutRewardRisk <= 0.0)
     {
      Print("[INIT] Invalid structure breakout inputs");
      return INIT_PARAMETERS_INCORRECT;
     }
   if(InpRejectionWickFraction < 0.10 || InpRejectionWickFraction > 0.90 ||
      InpMinBodyAtrFraction < 0.0 || InpMinBodyAtrFraction > 1.0)
     {
      Print("[INIT] Invalid candlestick confirmation inputs");
      return INIT_PARAMETERS_INCORRECT;
     }
   if(InpBreakEvenTriggerAtr < 0.0 || InpBreakEvenTriggerAtr > 10.0 || InpBreakEvenBufferPoints < 0)
     {
      Print("[INIT] Invalid break-even lock inputs");
      return INIT_PARAMETERS_INCORRECT;
     }
   if(InpCatastrophicEquityFloorPercent < 1.0 || InpCatastrophicEquityFloorPercent > 90.0)
     {
      Print("[INIT] InpCatastrophicEquityFloorPercent must be between 1 and 90");
      return INIT_PARAMETERS_INCORRECT;
     }
   if(InpMaxPositionHoldHours < 1 || InpMaxPositionHoldHours > 4320)
     {
      Print("[INIT] InpMaxPositionHoldHours must be between 1 and 4320 (6 months)");
      return INIT_PARAMETERS_INCORRECT;
     }
   if(InpMicroScalpStopAtr <= 0.0 || InpMicroScalpTargetAtr <= 0.0 || InpMicroScalpMaxHoldMinutes < 0
      || InpMicroScalpSpreadMaxFrac < 0.0 || InpMicroScalpSpreadMaxFrac > 1.0)
      return INIT_PARAMETERS_INCORRECT;
   if(!ValidStrategyMode(InpStrategyMode) || InpScalpFlattenBeforeEndMinutes < 0 || InpScalpFlattenBeforeEndMinutes > 120)
     {
      Print("[INIT] Strategy mode must be adaptive, scalp, swing, or micro-scalp; scalp flatten must be 0..120 minutes");
      return INIT_PARAMETERS_INCORRECT;
     }

   for(int i = 0; i < MM_MAX_SYMBOLS; i++)
      ResetSlot(i);
   ResetControl(g_control);
   g_clock.Init(InpServerTz, InpFixedGmtOffset);

   double balance = AccountInfoDouble(ACCOUNT_BALANCE);
   g_start_balance = balance;
   g_catastrophic_halted = false;
   g_catastrophic_override_logged = false;
   double dailyLimit = balance * InpMaxDailyLossPercent / 100.0;
   double maxLoss = balance * InpMaxDrawdownPercent / 100.0;
   float floatShield = (float)(balance * InpFloatShieldPercent / 100.0);
   if(!g_guard.Init(GetPointer(g_clock), InpMagic, 0.0, dailyLimit, SK_DAY_BASIS_EQUITY,
                    SK_ZONE_UTC, 0, 0, maxLoss, floatShield, 0.0))
      return INIT_FAILED;

   g_active_timeframe = InpTimeframe;
   ConfigureSymbols(InpSymbols, InpTimeframe);
   //--- small-account suitability ground truth: what the minimum volume alone would
   //--- risk across the configured stop distance, as a share of the account balance
   for(int s = 0; s < g_symbol_count; s++)
     {
      string sym = g_symbols[s];
      double vmin = SymbolInfoDouble(sym, SYMBOL_VOLUME_MIN);
      double step = SymbolInfoDouble(sym, SYMBOL_VOLUME_STEP);
      double contract = SymbolInfoDouble(sym, SYMBOL_TRADE_CONTRACT_SIZE);
      double tick_value = SymbolInfoDouble(sym, SYMBOL_TRADE_TICK_VALUE);
      double tick_size = SymbolInfoDouble(sym, SYMBOL_TRADE_TICK_SIZE);
      MqlTick t;
      if(vmin <= 0.0 || !SymbolInfoTick(sym, t) || t.ask <= 0.0)
         continue;
      double atr_value = 0.0;
      int atr_handle = g_atr[s];
      if(atr_handle != INVALID_HANDLE)
        {
         double buf[];
         if(CopyBuffer(atr_handle, 0, 1, 1, buf) == 1)
            atr_value = buf[0];
        }
      double stop_dist = atr_value > 0.0 ? atr_value * InpAtrStopMult : 0.0;
      double scalp_dist = atr_value > 0.0 ? atr_value * InpMicroScalpStopAtr : 0.0;
      double profit_std = 0.0, profit_scalp = 0.0;
      bool ok_std = stop_dist > 0.0 && OrderCalcProfit(ORDER_TYPE_BUY, sym, vmin, t.ask, t.ask - stop_dist, profit_std);
      bool ok_scalp = scalp_dist > 0.0 && OrderCalcProfit(ORDER_TYPE_BUY, sym, vmin, t.ask, t.ask - scalp_dist, profit_scalp);
      if(ok_std)
         PrintFormat("[INIT] %s suitability | contract %.0f | tick value %.4f / tick %.5f | min vol %.2f step %.2f | min-volume risk: standard stop $%.2f (%.1f%% of balance) | micro-scalp stop $%.2f (%.1f%%)",
                     sym, contract, tick_value, tick_size, vmin, step,
                     -profit_std, balance > 0.0 ? -profit_std / balance * 100.0 : 0.0,
                     ok_scalp ? -profit_scalp : 0.0, balance > 0.0 && ok_scalp ? -profit_scalp / balance * 100.0 : 0.0);
     }
   if(!EventSetTimer(MathMax(1, InpTimerSeconds)))
      Print("[INIT] Timer unavailable; control and multi-symbol evaluation depend on chart ticks");
   PrintFormat("[INIT] Money More EA initialized | symbols %d | timeframe %s | trading fallback %s | daily guard %.2f | max guard %.2f",
               g_symbol_count, EnumToString(g_active_timeframe), InpEnableTrading ? "on" : "off", dailyLimit, maxLoss);
   return INIT_SUCCEEDED;
  }

//+------------------------------------------------------------------+
void OnDeinit(const int reason)
  {
   EventKillTimer();
   ReleaseAllSymbols();
  }

//+------------------------------------------------------------------+
void OnTimer()
  {
   g_control = ReadControl();
   ConfigureSymbols(g_control.symbols, EffectiveTimeframe(g_control));
   if(!EnforceGuards(g_control))
     {
      WriteStatus(g_control);
      return;
     }
   EvaluateAll(g_control);
   WriteStatus(g_control);
  }

//+------------------------------------------------------------------+
void OnTick()
  {
   if(!EnforceGuards(g_control))
     {
      WriteStatus(g_control);
      return;
     }
   EvaluateAll(g_control);
   WriteStatus(g_control);
  }

//+------------------------------------------------------------------+
void OnTradeTransaction(const MqlTradeTransaction &trans, const MqlTradeRequest &request, const MqlTradeResult &result)
  {
   if(!ExecutionTelemetryEnabled())
      return;
   if(!IsOurTransaction(trans))
      return;
   double spread_points = 0.0;
   bool have_tick = false;
   if(trans.symbol != "")
     {
      MqlTick tick;
      double point = SymbolInfoDouble(trans.symbol, SYMBOL_POINT);
      have_tick = SymbolInfoTick(trans.symbol, tick);
      if(have_tick && point > 0.0)
         spread_points = (tick.ask - tick.bid) / point;
     }
   string extra = "transaction_type=" + EnumToString(trans.type)
                  + ";order_state=" + EnumToString(trans.order_state)
                  + ";deal_type=" + IntegerToString((int)trans.deal_type)
                  + ";result_request_id=" + IntegerToString((long)result.request_id);
   if(trans.price_trigger > 0.0)
      extra += ";price_trigger=" + DoubleToString(trans.price_trigger, 8);
   AppendExecutionRow("transaction", EnumToString(trans.type), trans.symbol,
                      trans.order > 0 ? IntegerToString((long)trans.order) : "",
                      trans.deal > 0 ? IntegerToString((long)trans.deal) : "",
                      trans.position > 0 ? IntegerToString((long)trans.position) : "",
                      TransactionSideName(trans),
                      trans.volume > 0.0 ? DoubleToString(trans.volume, 2) : "",
                      "",
                      trans.price > 0.0 ? DoubleToString(trans.price, 8) : "",
                      "",
                      have_tick ? DoubleToString(spread_points, 2) : "",
                      trans.price_sl > 0.0 ? DoubleToString(trans.price_sl, 8) : "",
                      trans.price_tp > 0.0 ? DoubleToString(trans.price_tp, 8) : "",
                      result.retcode > 0 ? IntegerToString((int)result.retcode) : "",
                      result.comment,
                      "",
                      extra);
  }
//+------------------------------------------------------------------+
