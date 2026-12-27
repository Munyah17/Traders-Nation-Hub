//+------------------------------------------------------------------+
//| MoneyMoreDataAudit.mq5                                           |
//| Read-only audit of broker history depth, tick depth, spread      |
//| coverage, gaps, server-time behaviour and contract specs.        |
//| Writes MQL5\Files\MoneyMore_data_audit.txt. Places no orders.    |
//+------------------------------------------------------------------+
#property script_show_inputs
#property description "Read-only MT5 historical-data availability audit"

input string InpSymbols        = "";     // Comma-separated symbols (empty = Market Watch)
input int    InpBarYears       = 21;     // Years of bar history to request
input int    InpBarDays        = 0;      // Days of bar history instead of years (0 = use years)
input int    InpMaxTickYears   = 21;     // Years back to probe for real ticks
input int    InpRecentTickDays = 5;      // Days of recent ticks for spread statistics
input bool   InpEarliestTick   = true;   // Probe the earliest tick (downloads the full tick history)
input bool   InpCatalog        = false;  // List every symbol the server offers
input string InpOutputFile     = "MoneyMore_data_audit.txt";

int g_file = INVALID_HANDLE;

void Emit(const string section, const string symbol, const string a, const string b, const string kv)
  {
   FileWriteString(g_file, section + "|" + symbol + "|" + a + "|" + b + "|" + kv + "\r\n");
   FileFlush(g_file);
  }

string TfName(const ENUM_TIMEFRAMES tf)
  {
   string s = EnumToString(tf);
   StringReplace(s, "PERIOD_", "");
   return s;
  }

int YearOf(const datetime t)
  {
   MqlDateTime d;
   TimeToStruct(t, d);
   return d.year;
  }

int LoadRates(const string symbol, const ENUM_TIMEFRAMES tf, MqlRates &rates[])
  {
   int copied = -1;
   for(int attempt = 0; attempt < 40 && !IsStopped(); attempt++)
     {
      ResetLastError();
      copied = CopyRates(symbol, tf, TimeTradeServer() - (datetime)(InpBarDays > 0 ? InpBarDays : InpBarYears * 366) * 86400, TimeTradeServer() + 86400, rates);
      if(copied > 0 && (bool)SeriesInfoInteger(symbol, tf, SERIES_SYNCHRONIZED))
         break;
      Sleep(500);
     }
   return copied;
  }

void AuditSpecs(const string symbol)
  {
   string kv = "";
   kv += "description=" + SymbolInfoString(symbol, SYMBOL_DESCRIPTION);
   kv += ";path=" + SymbolInfoString(symbol, SYMBOL_PATH);
   kv += ";digits=" + IntegerToString(SymbolInfoInteger(symbol, SYMBOL_DIGITS));
   kv += ";point=" + DoubleToString(SymbolInfoDouble(symbol, SYMBOL_POINT), 8);
   kv += ";contract_size=" + DoubleToString(SymbolInfoDouble(symbol, SYMBOL_TRADE_CONTRACT_SIZE), 4);
   kv += ";tick_size=" + DoubleToString(SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_SIZE), 8);
   kv += ";tick_value=" + DoubleToString(SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_VALUE), 6);
   kv += ";tick_value_profit=" + DoubleToString(SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_VALUE_PROFIT), 6);
   kv += ";tick_value_loss=" + DoubleToString(SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_VALUE_LOSS), 6);
   kv += ";volume_min=" + DoubleToString(SymbolInfoDouble(symbol, SYMBOL_VOLUME_MIN), 4);
   kv += ";volume_step=" + DoubleToString(SymbolInfoDouble(symbol, SYMBOL_VOLUME_STEP), 4);
   kv += ";volume_max=" + DoubleToString(SymbolInfoDouble(symbol, SYMBOL_VOLUME_MAX), 2);
   kv += ";stops_level=" + IntegerToString(SymbolInfoInteger(symbol, SYMBOL_TRADE_STOPS_LEVEL));
   kv += ";freeze_level=" + IntegerToString(SymbolInfoInteger(symbol, SYMBOL_TRADE_FREEZE_LEVEL));
   kv += ";spread_now=" + IntegerToString(SymbolInfoInteger(symbol, SYMBOL_SPREAD));
   kv += ";spread_float=" + IntegerToString(SymbolInfoInteger(symbol, SYMBOL_SPREAD_FLOAT));
   kv += ";currency_base=" + SymbolInfoString(symbol, SYMBOL_CURRENCY_BASE);
   kv += ";currency_profit=" + SymbolInfoString(symbol, SYMBOL_CURRENCY_PROFIT);
   kv += ";currency_margin=" + SymbolInfoString(symbol, SYMBOL_CURRENCY_MARGIN);
   kv += ";calc_mode=" + EnumToString((ENUM_SYMBOL_CALC_MODE)SymbolInfoInteger(symbol, SYMBOL_TRADE_CALC_MODE));
   kv += ";trade_mode=" + EnumToString((ENUM_SYMBOL_TRADE_MODE)SymbolInfoInteger(symbol, SYMBOL_TRADE_MODE));
   kv += ";exec_mode=" + EnumToString((ENUM_SYMBOL_TRADE_EXECUTION)SymbolInfoInteger(symbol, SYMBOL_TRADE_EXEMODE));
   kv += ";filling_mode=" + IntegerToString(SymbolInfoInteger(symbol, SYMBOL_FILLING_MODE));
   kv += ";swap_mode=" + EnumToString((ENUM_SYMBOL_SWAP_MODE)SymbolInfoInteger(symbol, SYMBOL_SWAP_MODE));
   kv += ";swap_long=" + DoubleToString(SymbolInfoDouble(symbol, SYMBOL_SWAP_LONG), 4);
   kv += ";swap_short=" + DoubleToString(SymbolInfoDouble(symbol, SYMBOL_SWAP_SHORT), 4);
   kv += ";custom=" + IntegerToString(SymbolInfoInteger(symbol, SYMBOL_CUSTOM));
   Emit("SPEC", symbol, "", "", kv);

   string days[7] = {"SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"};
   for(int d = 0; d < 7; d++)
     {
      string sessions = "";
      datetime from = 0, to = 0;
      for(uint s = 0; s < 8; s++)
        {
         if(!SymbolInfoSessionTrade(symbol, (ENUM_DAY_OF_WEEK)d, s, from, to))
            break;
         if(sessions != "")
            sessions += ",";
         sessions += TimeToString(from, TIME_MINUTES) + "-" + TimeToString(to, TIME_MINUTES);
        }
      Emit("SESSION", symbol, days[d], "", "trade=" + sessions);
     }
  }

void AuditBars(const string symbol, const ENUM_TIMEFRAMES tf, const bool detailed)
  {
   datetime server_first = (datetime)SeriesInfoInteger(symbol, tf, SERIES_SERVER_FIRSTDATE);
   MqlRates rates[];
   int copied = LoadRates(symbol, tf, rates);
   int err = GetLastError();
   datetime terminal_first = (datetime)SeriesInfoInteger(symbol, tf, SERIES_TERMINAL_FIRSTDATE);
   if(server_first == 0)
      server_first = (datetime)SeriesInfoInteger(symbol, tf, SERIES_SERVER_FIRSTDATE);
   string kv = "server_first=" + TimeToString(server_first, TIME_DATE | TIME_MINUTES);
   kv += ";terminal_first=" + TimeToString(terminal_first, TIME_DATE | TIME_MINUTES);
   kv += ";copied=" + IntegerToString(copied);
   kv += ";error=" + IntegerToString(copied > 0 ? 0 : err);
   if(copied > 0)
     {
      kv += ";first_bar=" + TimeToString(rates[0].time, TIME_DATE | TIME_MINUTES);
      kv += ";last_bar=" + TimeToString(rates[copied - 1].time, TIME_DATE | TIME_MINUTES);
     }
   Emit("BARS", symbol, TfName(tf), "", kv);
   if(copied <= 0)
      return;

   int year = YearOf(rates[0].time);
   long bars = 0, zero_spread = 0, zero_volume = 0;
   double spread_sum = 0.0;
   int spread_max = 0;
   long gap_5m_1h = 0, gap_1h_12h = 0, gap_12h_3d = 0, gap_gt_3d = 0;
   long max_gap = 0;
   datetime max_gap_at = 0;
   for(int i = 0; i <= copied; i++)
     {
      int y = (i < copied) ? YearOf(rates[i].time) : -1;
      if(y != year)
        {
         string row = "bars=" + IntegerToString(bars);
         row += ";zero_spread_bars=" + IntegerToString(zero_spread);
         row += ";zero_tick_volume_bars=" + IntegerToString(zero_volume);
         row += ";spread_mean_pts=" + DoubleToString(bars > 0 ? spread_sum / (double)bars : 0.0, 2);
         row += ";spread_max_pts=" + IntegerToString(spread_max);
         if(detailed)
           {
            row += ";gap_5m_1h=" + IntegerToString(gap_5m_1h);
            row += ";gap_1h_12h=" + IntegerToString(gap_1h_12h);
            row += ";gap_12h_3d=" + IntegerToString(gap_12h_3d);
            row += ";gap_gt_3d=" + IntegerToString(gap_gt_3d);
            row += ";max_gap_hours=" + DoubleToString((double)max_gap / 3600.0, 1);
            row += ";max_gap_at=" + TimeToString(max_gap_at, TIME_DATE | TIME_MINUTES);
           }
         Emit("BARS_YEAR", symbol, TfName(tf), IntegerToString(year), row);
         if(i == copied)
            break;
         year = y;
         bars = 0;
         zero_spread = 0;
         zero_volume = 0;
         spread_sum = 0.0;
         spread_max = 0;
         gap_5m_1h = 0;
         gap_1h_12h = 0;
         gap_12h_3d = 0;
         gap_gt_3d = 0;
         max_gap = 0;
         max_gap_at = 0;
        }
      bars++;
      if(rates[i].spread <= 0)
         zero_spread++;
      if(rates[i].tick_volume <= 0)
         zero_volume++;
      spread_sum += (double)rates[i].spread;
      if(rates[i].spread > spread_max)
         spread_max = rates[i].spread;
      if(detailed && i > 0)
        {
         long delta = (long)rates[i].time - (long)rates[i - 1].time;
         if(delta > 3 * 86400)
            gap_gt_3d++;
         else if(delta > 12 * 3600)
            gap_12h_3d++;
         else if(delta > 3600)
            gap_1h_12h++;
         else if(delta > 300)
            gap_5m_1h++;
         if(delta > max_gap)
           {
            max_gap = delta;
            max_gap_at = rates[i - 1].time;
           }
        }
     }
  }

// Weekly open/close in server time for a January and a July week of every year.
// A shift between the two reveals how the server clock follows daylight saving time.
void AuditServerTime(const string symbol)
  {
   MqlRates rates[];
   int copied = LoadRates(symbol, PERIOD_H1, rates);
   if(copied <= 0)
      return;
   int last_key = 0;
   for(int i = 1; i < copied; i++)
     {
      long delta = (long)rates[i].time - (long)rates[i - 1].time;
      if(delta < 24 * 3600)
         continue;
      MqlDateTime d;
      TimeToStruct(rates[i].time, d);
      if((d.mon != 1 && d.mon != 7) || d.day < 10)
         continue;
      int key = d.year * 100 + d.mon;
      if(key == last_key)
         continue;
      last_key = key;
      MqlDateTime p;
      TimeToStruct(rates[i - 1].time, p);
      string kv = "week_last_bar_dow=" + IntegerToString(p.day_of_week);
      kv += ";week_last_bar_hour=" + IntegerToString(p.hour);
      kv += ";week_first_bar_dow=" + IntegerToString(d.day_of_week);
      kv += ";week_first_bar_hour=" + IntegerToString(d.hour);
      Emit("WEEK_OPEN", symbol, IntegerToString(d.year), IntegerToString(d.mon), kv);
     }
  }

int LoadTicksRange(const string symbol, MqlTick &ticks[], const datetime from, const datetime to)
  {
   int copied = -1;
   for(int attempt = 0; attempt < 90 && !IsStopped(); attempt++)
     {
      ResetLastError();
      copied = CopyTicksRange(symbol, ticks, COPY_TICKS_ALL, (ulong)from * 1000, (ulong)to * 1000);
      if(copied >= 0 && GetLastError() == 0)
         break;
      Sleep(1000);
     }
   return copied;
  }

void EmitTickStats(const string section, const string symbol, const string a, const string b, MqlTick &ticks[], const int copied)
  {
   string kv = "ticks=" + IntegerToString(copied);
   if(copied > 0)
     {
      double point = SymbolInfoDouble(symbol, SYMBOL_POINT);
      long with_quotes = 0, with_last = 0, bad_spread = 0;
      double spreads[];
      ArrayResize(spreads, copied);
      int n = 0;
      for(int i = 0; i < copied; i++)
        {
         if(ticks[i].last > 0.0)
            with_last++;
         if(ticks[i].bid <= 0.0 || ticks[i].ask <= 0.0)
            continue;
         with_quotes++;
         double spread = (ticks[i].ask - ticks[i].bid) / point;
         if(spread <= 0.0)
            bad_spread++;
         spreads[n++] = spread;
        }
      kv += ";first=" + TimeToString((datetime)(ticks[0].time_msc / 1000), TIME_DATE | TIME_MINUTES);
      kv += ";last=" + TimeToString((datetime)(ticks[copied - 1].time_msc / 1000), TIME_DATE | TIME_MINUTES);
      kv += ";with_bid_ask=" + IntegerToString(with_quotes);
      kv += ";with_last_price=" + IntegerToString(with_last);
      kv += ";zero_or_negative_spread=" + IntegerToString(bad_spread);
      if(n > 0)
        {
         ArrayResize(spreads, n);
         ArraySort(spreads);
         double sum = 0.0;
         for(int i = 0; i < n; i++)
            sum += spreads[i];
         kv += ";spread_mean_pts=" + DoubleToString(sum / (double)n, 2);
         kv += ";spread_median_pts=" + DoubleToString(spreads[n / 2], 2);
         kv += ";spread_p95_pts=" + DoubleToString(spreads[(int)MathMin(n - 1, (int)(0.95 * n))], 2);
         kv += ";spread_p99_pts=" + DoubleToString(spreads[(int)MathMin(n - 1, (int)(0.99 * n))], 2);
         kv += ";spread_max_pts=" + DoubleToString(spreads[n - 1], 2);
        }
     }
   Emit(section, symbol, a, b, kv);
  }

void AuditTicks(const string symbol)
  {
   MqlTick ticks[];
   int copied = -1;
   for(int attempt = 0; InpEarliestTick && attempt < 15 && !IsStopped(); attempt++)
     {
      ResetLastError();
      copied = CopyTicks(symbol, ticks, COPY_TICKS_ALL, 1, 10);
      if(copied > 0)
         break;
      Sleep(1000);
     }
   string kv = "copied=" + IntegerToString(copied) + ";error=" + IntegerToString(copied > 0 ? 0 : GetLastError());
   if(copied > 0)
      kv += ";earliest_tick=" + TimeToString((datetime)(ticks[0].time_msc / 1000), TIME_DATE | TIME_SECONDS);
   if(InpEarliestTick)
      Emit("TICK_FIRST", symbol, "", "", kv);

   datetime now = TimeTradeServer();
   int this_year = YearOf(now);
   int empty_years = 0;
   for(int year = this_year; year > this_year - InpMaxTickYears && !IsStopped(); year--)
     {
      int year_ticks = 0;
      for(int half = 0; half < 2; half++)
        {
         datetime from = StringToTime(IntegerToString(year) + (half == 0 ? ".01.15 00:00" : ".07.15 00:00"));
         if(from >= now)
            continue;
         int n = LoadTicksRange(symbol, ticks, from, from + 7 * 86400);
         EmitTickStats("TICK_SAMPLE", symbol, IntegerToString(year), half == 0 ? "JAN" : "JUL", ticks, n);
         if(n > 0)
            year_ticks += n;
        }
      if(year_ticks == 0)
         empty_years++;
      else
         empty_years = 0;
      if(empty_years >= 2)
         break;
     }

   int recent = LoadTicksRange(symbol, ticks, now - InpRecentTickDays * 86400, now + 3600);
   EmitTickStats("TICK_RECENT", symbol, IntegerToString(InpRecentTickDays) + "d", "", ticks, recent);
  }

// Commission is an account property, not a symbol property; the only observable
// evidence is commission actually charged on historical deals of this account.
void AuditCommission()
  {
   if(!HistorySelect(0, TimeTradeServer() + 86400))
     {
      Emit("COMMISSION", "", "", "", "error=history_unavailable");
      return;
     }
   int total = HistoryDealsTotal();
   string symbols[];
   double volume[], commission[];
   long deals[];
   for(int i = 0; i < total; i++)
     {
      ulong ticket = HistoryDealGetTicket(i);
      if(ticket == 0)
         continue;
      long type = HistoryDealGetInteger(ticket, DEAL_TYPE);
      if(type != DEAL_TYPE_BUY && type != DEAL_TYPE_SELL)
         continue;
      string symbol = HistoryDealGetString(ticket, DEAL_SYMBOL);
      int index = -1;
      for(int k = 0; k < ArraySize(symbols); k++)
         if(symbols[k] == symbol)
           {
            index = k;
            break;
           }
      if(index < 0)
        {
         index = ArraySize(symbols);
         ArrayResize(symbols, index + 1);
         ArrayResize(volume, index + 1);
         ArrayResize(commission, index + 1);
         ArrayResize(deals, index + 1);
         symbols[index] = symbol;
         volume[index] = 0.0;
         commission[index] = 0.0;
         deals[index] = 0;
        }
      volume[index] += HistoryDealGetDouble(ticket, DEAL_VOLUME);
      commission[index] += HistoryDealGetDouble(ticket, DEAL_COMMISSION) + HistoryDealGetDouble(ticket, DEAL_FEE);
      deals[index]++;
     }
   if(ArraySize(symbols) == 0)
      Emit("COMMISSION", "", "", "", "deals=0");
   for(int k = 0; k < ArraySize(symbols); k++)
     {
      string kv = "deals=" + IntegerToString(deals[k]);
      kv += ";volume_lots=" + DoubleToString(volume[k], 2);
      kv += ";commission_total=" + DoubleToString(commission[k], 2);
      kv += ";commission_per_lot_per_side=" + DoubleToString(volume[k] > 0.0 ? commission[k] / volume[k] : 0.0, 4);
      Emit("COMMISSION", symbols[k], "", "", kv);
     }
  }

void OnStart()
  {
   g_file = FileOpen(InpOutputFile, FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_SHARE_READ);
   if(g_file == INVALID_HANDLE)
     {
      Print("[INIT] cannot open ", InpOutputFile, " error ", GetLastError());
      return;
     }
   for(int wait = 0; wait < 120 && !TerminalInfoInteger(TERMINAL_CONNECTED) && !IsStopped(); wait++)
      Sleep(1000);

   datetime server = TimeTradeServer();
   datetime gmt = TimeGMT();
   string kv = "server=" + AccountInfoString(ACCOUNT_SERVER);
   kv += ";company=" + AccountInfoString(ACCOUNT_COMPANY);
   kv += ";account_mode=" + EnumToString((ENUM_ACCOUNT_TRADE_MODE)AccountInfoInteger(ACCOUNT_TRADE_MODE));
   kv += ";margin_mode=" + EnumToString((ENUM_ACCOUNT_MARGIN_MODE)AccountInfoInteger(ACCOUNT_MARGIN_MODE));
   kv += ";currency=" + AccountInfoString(ACCOUNT_CURRENCY);
   kv += ";leverage=" + IntegerToString(AccountInfoInteger(ACCOUNT_LEVERAGE));
   kv += ";connected=" + IntegerToString(TerminalInfoInteger(TERMINAL_CONNECTED));
   kv += ";terminal_build=" + IntegerToString(TerminalInfoInteger(TERMINAL_BUILD));
   kv += ";max_bars=" + IntegerToString(TerminalInfoInteger(TERMINAL_MAXBARS));
   kv += ";server_time=" + TimeToString(server, TIME_DATE | TIME_SECONDS);
   kv += ";gmt_time=" + TimeToString(gmt, TIME_DATE | TIME_SECONDS);
   kv += ";server_gmt_offset_hours=" + DoubleToString(MathRound((double)((long)server - (long)gmt) / 900.0) / 4.0, 2);
   Emit("ACCOUNT", "", "", "", kv);

   if(InpCatalog)
     {
      int all = SymbolsTotal(false);
      for(int i = 0; i < all && !IsStopped(); i++)
        {
         string name = SymbolName(i, false);
         Emit("CATALOG", name, "", "", "path=" + SymbolInfoString(name, SYMBOL_PATH));
        }
     }

   string symbols[];
   if(InpSymbols == "")
     {
      int total = SymbolsTotal(true);
      ArrayResize(symbols, total);
      for(int i = 0; i < total; i++)
         symbols[i] = SymbolName(i, true);
     }
   else
     {
      StringSplit(InpSymbols, ',', symbols);
     }

   ENUM_TIMEFRAMES tfs[] = {PERIOD_M1, PERIOD_M5, PERIOD_M15, PERIOD_M30, PERIOD_H1, PERIOD_H4, PERIOD_D1, PERIOD_W1, PERIOD_MN1};
   for(int s = 0; s < ArraySize(symbols) && !IsStopped(); s++)
     {
      string symbol = symbols[s];
      StringTrimLeft(symbol);
      StringTrimRight(symbol);
      if(symbol == "" || !SymbolSelect(symbol, true))
        {
         Emit("SKIP", symbol, "", "", "error=" + IntegerToString(GetLastError()));
         continue;
        }
      Print("[AUDIT] ", symbol);
      AuditSpecs(symbol);
      for(int t = 0; t < ArraySize(tfs) && !IsStopped(); t++)
         AuditBars(symbol, tfs[t], tfs[t] == PERIOD_M1);
      AuditServerTime(symbol);
      AuditTicks(symbol);
     }
   AuditCommission();
   Emit(IsStopped() ? "STOPPED" : "DONE", "", "", "", "finished=" + TimeToString(TimeLocal(), TIME_DATE | TIME_SECONDS));
   FileClose(g_file);
   Print("[AUDIT] finished: ", InpOutputFile);
  }
