import io

p = "mql5/Experts/MoneyMore/MoneyMoreAutonomousEA.mq5"
src = io.open(p, encoding="utf-8").read()

def sub(old, new, count=1):
    global src
    assert src.count(old) == count, f"pattern not unique/found ({src.count(old)}): {old[:90]!r}"
    src = src.replace(old, new, count)

# 12. Apply guard calibration at the top of EnforceGuards (covers OnTick and OnTimer paths)
sub(
"""bool EnforceGuards(const MMControl &control)
  {
   g_guard.Update();""",
"""bool EnforceGuards(const MMControl &control)
  {
   ApplyGuardCalibration(control);
   g_guard.Update();""")

# 13. Per-symbol small-account suitability logging at init: money risk at minimum volume
#     across the effective stop distance, so the journal shows ground truth per symbol
sub(
"""   g_active_timeframe = InpTimeframe;
   ConfigureSymbols(InpSymbols, InpTimeframe);""",
"""   g_active_timeframe = InpTimeframe;
   ConfigureSymbols(InpSymbols, InpTimeframe);
   //--- small-account suitability ground truth: what the minimum volume alone would
   //--- risk across the configured stop distance, as a share of the account balance
   for(int s = 0; s < g_symbol_count; s++)
     {
      string sym = g_symbols[s];
      double vmin = SymbolInfoDouble(sym, SYMBOL_VOLUME_MIN);
      double step = SymbolInfoDouble(sym, SYMBOL_VOLUME_STEP);
      double contract = SymbolInfoDouble(sym, SYMBOL_TRADE_CONTRACT_SIZE);
      double point = SymbolInfoDouble(sym, SYMBOL_POINT);
      double tick_value = SymbolInfoDouble(sym, SYMBOL_TRADE_TICK_VALUE);
      double tick_size = SymbolInfoDouble(sym, SYMBOL_TRADE_TICK_SIZE);
      MqlTick t;
      if(vmin <= 0.0 || !SymbolInfoTick(sym, t) || t.ask <= 0.0)
         continue;
      double atr_value = 0.0;
      int atr_handle = iATR(sym, InpTimeframe, 14);
      if(atr_handle != INVALID_HANDLE)
        {
         double buf[];
         if(CopyBuffer(atr_handle, 0, 1, 1, buf) == 1)
            atr_value = buf[0];
         IndicatorRelease(atr_handle);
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
     }""")

io.open(p, "w", encoding="utf-8").write(src)
print("part 3 applied: guard wiring + suitability logging")
