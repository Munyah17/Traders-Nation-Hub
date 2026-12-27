import io

p = "mql5/Experts/MoneyMore/MoneyMoreAutonomousEA.mq5"
src = io.open(p, encoding="utf-8").read()

def sub(old, new, count=1):
    global src
    assert src.count(old) == count, f"pattern not unique/found ({src.count(old)}): {old[:90]!r}"
    src = src.replace(old, new, count)

# 8. Entry logic: micro-scalp uses tight ATR stops/targets, skips wide structure stops,
#    and applies the cost-aware spread-to-stop gate
sub(
"""   MqlTick tick;
   if(!SymbolInfoTick(g_symbols[index], tick))
      return false;
   ENUM_ORDER_TYPE type = signal.direction == MM_SIGNAL_BUY ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   double entry = type == ORDER_TYPE_BUY ? tick.ask : tick.bid;
   double stopDistance  = snapshot.atr * InpAtrStopMult;
   double trendTargetDistance = snapshot.atr * InpAtrTargetMult;
   double stop = 0.0;
   double target = 0.0;

   if(signal.structure_breakout)
     {""",
"""   MqlTick tick;
   if(!SymbolInfoTick(g_symbols[index], tick))
      return false;
   ENUM_ORDER_TYPE type = signal.direction == MM_SIGNAL_BUY ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   double entry = type == ORDER_TYPE_BUY ? tick.ask : tick.bid;
   bool micro_scalp = EffectiveStrategyMode(control) == "micro-scalp";
   double stopDistance  = micro_scalp ? snapshot.atr * InpMicroScalpStopAtr   : snapshot.atr * InpAtrStopMult;
   double trendTargetDistance = micro_scalp ? snapshot.atr * InpMicroScalpTargetAtr : snapshot.atr * InpAtrTargetMult;
   double stop = 0.0;
   double target = 0.0;

   if(micro_scalp)
     {
      //--- cost-aware gate: when the spread consumes too much of the stop distance,
      //--- transaction costs dominate the expectancy before the market even moves
      double spread = (type == ORDER_TYPE_BUY ? tick.ask - tick.bid : tick.ask - tick.bid);
      if(stopDistance <= 0.0)
         return false;
      if(InpMicroScalpSpreadMaxFrac > 0.0 && spread > stopDistance * InpMicroScalpSpreadMaxFrac)
        {
         PrintFormat("[SKIP] %s micro-scalp spread %.5f exceeds %.0f%% of stop distance %.5f",
                     g_symbols[index], spread, InpMicroScalpSpreadMaxFrac * 100.0, stopDistance);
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
     {""")

# 9. Fast time exit for micro-scalp in ManageTimeExits
sub(
"""void ManageTimeExits(const int index, const MMControl &control)
  {
   int max_hours = EffectiveMaxPositionHoldHours(control);
   if(max_hours <= 0)
      return;
   string symbol = g_symbols[index];
   datetime cutoff = TimeCurrent() - max_hours * 3600;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0)
         continue;
      if((ulong)PositionGetInteger(POSITION_MAGIC) != InpMagic || PositionGetString(POSITION_SYMBOL) != symbol)
         continue;
      if((datetime)PositionGetInteger(POSITION_TIME) <= cutoff)
        {
         PrintFormat("[EXIT] %s maximum holding period reached for #%I64u", symbol, ticket);
         g_traders[index].CloseAll("maximum holding period");
         break;
        }
     }
  }""",
"""void ManageTimeExits(const int index, const MMControl &control)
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
         g_traders[index].CloseAll(scalp_hit ? "micro-scalp time exit" : "maximum holding period");
         break;
        }
     }
  }""")

# 10. Session-end flatten also applies to micro-scalp
sub(
"""   bool flatten = mode == "scalp" || (mode == "adaptive" && intraday);""",
"""   bool flatten = mode == "scalp" || mode == "micro-scalp" || (mode == "adaptive" && intraday);""")

# 11. Input validation for the new inputs
sub(
"""   if(!ValidStrategyMode(InpStrategyMode) || InpScalpFlattenBeforeEndMinutes < 0 || InpScalpFlattenBeforeEndMinutes > 120)""",
"""   if(InpMicroScalpStopAtr <= 0.0 || InpMicroScalpTargetAtr <= 0.0 || InpMicroScalpMaxHoldMinutes < 0
      || InpMicroScalpSpreadMaxFrac < 0.0 || InpMicroScalpSpreadMaxFrac > 1.0)
      return INIT_PARAMETERS_INCORRECT;
   if(!ValidStrategyMode(InpStrategyMode) || InpScalpFlattenBeforeEndMinutes < 0 || InpScalpFlattenBeforeEndMinutes > 120)""")

io.open(p, "w", encoding="utf-8").write(src)
print("part 2 applied: micro-scalp entries, spread gate, fast exits")
