import io, re

p = "mql5/Experts/MoneyMore/MoneyMoreAutonomousEA.mq5"
src = io.open(p, encoding="utf-8").read()

def sub(old, new, count=1):
    global src
    assert src.count(old) == count, f"pattern not unique/found ({src.count(old)}): {old[:90]!r}"
    src = src.replace(old, new, count)

# 1. New inputs for micro-scalp mode, after the scalp flatten input
sub(
"""input int               InpScalpFlattenBeforeEndMinutes = 5;       // Scalp/adaptive-intraday mode: flatten before session end (0=off)""",
"""input int               InpScalpFlattenBeforeEndMinutes = 5;       // Scalp/adaptive-intraday mode: flatten before session end (0=off)
input double            InpMicroScalpStopAtr     = 0.7;            // Micro-scalp: stop distance in ATR
input double            InpMicroScalpTargetAtr   = 0.8;            // Micro-scalp: target distance in ATR
input int               InpMicroScalpMaxHoldMinutes = 45;          // Micro-scalp: force-exit after N minutes (0=off)
input double            InpMicroScalpSpreadMaxFrac  = 0.20;        // Micro-scalp: skip if spread exceeds this fraction of stop distance""")

# 2. MMControl: guard calibration fields
sub(
"""   int      max_position_hold_hours;
   bool     catastrophic_override;""",
"""   int      max_position_hold_hours;
   double   daily_loss_percent;
   double   drawdown_percent;
   double   float_shield_percent;
   bool     catastrophic_override;""")

# 3. Defaults where control fields are initialised
sub(
"""   control.max_position_hold_hours = -1;""",
"""   control.max_position_hold_hours = -1;
   control.daily_loss_percent   = -1.0;
   control.drawdown_percent     = -1.0;
   control.float_shield_percent = -1.0;""")

# 4. ValidStrategyMode gains micro-scalp
sub(
"""   return mode == "adaptive" || mode == "scalp" || mode == "swing";""",
"""   return mode == "adaptive" || mode == "scalp" || mode == "swing" || mode == "micro-scalp";""")

# 5. ApplyControlPair: parse guard keys; raise raw parse cap to 30 (mode-aware cap enforced in EffectiveRiskPercent)
sub(
"""   else if(key == "risk_percent")
      control.risk_percent = MathMax(0.0, MathMin(5.0, StringToDouble(value)));""",
"""   else if(key == "risk_percent")
      control.risk_percent = MathMax(0.0, MathMin(30.0, StringToDouble(value)));
   else if(key == "daily_loss_percent")
      control.daily_loss_percent = MathMax(0.0, MathMin(100.0, StringToDouble(value)));
   else if(key == "drawdown_percent")
      control.drawdown_percent = MathMax(0.0, MathMin(100.0, StringToDouble(value)));
   else if(key == "float_shield_percent")
      control.float_shield_percent = MathMax(0.0, MathMin(100.0, StringToDouble(value)));""")

# 6. EffectiveRiskPercent: enforce per-mode risk ceiling (5% normal, 30% only in micro-scalp)
sub(
"""double EffectiveRiskPercent(const MMControl &control)
  {
   double risk = control.risk_percent >= 0.0 ? control.risk_percent : InpRiskPercent;
   if(EventPhase(control) == 2 && control.event_risk_percent > 0.0)
      risk = MathMin(risk, control.event_risk_percent);
   return risk;
  }""",
"""double EffectiveRiskPercent(const MMControl &control)
  {
   double risk = control.risk_percent >= 0.0 ? control.risk_percent : InpRiskPercent;
   //--- risk above 5% is only ever applied in explicit micro-scalp mode; every other
   //--- mode keeps the conservative ceiling even if the control file carries more
   double ceiling = EffectiveStrategyMode(control) == "micro-scalp" ? 30.0 : 5.0;
   risk = MathMin(risk, ceiling);
   if(EventPhase(control) == 2 && control.event_risk_percent > 0.0)
      risk = MathMin(risk, control.event_risk_percent);
   return risk;
  }""")

# 7. Guard calibration: effective percents + reconfigure when control values arrive/change
sub(
"""double EffectiveRiskPercent(const MMControl &control)""",
"""double EffectiveDailyLossPercent(const MMControl &control)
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

double EffectiveRiskPercent(const MMControl &control)""")

io.open(p, "w", encoding="utf-8").write(src)
print("part 1 applied: inputs, control fields, guard calibration")
