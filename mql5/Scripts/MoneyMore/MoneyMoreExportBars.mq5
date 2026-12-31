//+------------------------------------------------------------------+
//| MoneyMoreExportBars.mq5                                          |
//| Read-only export of closed broker bars for local ML training.    |
//| Writes MoneyMore_bars_<symbol>_<timeframe>.csv files plus a      |
//| manifest in MQL5\Files. Places no orders.                        |
//+------------------------------------------------------------------+
#property script_show_inputs
#property description "Read-only broker bar export for broker-specific ML training"

#include "..\..\Include\SkillKit\SkillKit_Time.mqh"

input string InpSymbols       = "XAUUSD,EURUSD"; // Comma-separated exact broker symbols
input string InpTimeframes    = "M5,M15,H1";     // Comma-separated: M1,M5,M15,M30,H1,H2,H4,H6,H12,D1,W1,MN1
input int    InpMaxBars       = 250000;          // Maximum recent closed bars per series
input int    InpBarYears      = 21;              // Load at most this many years before trimming
input string InpOutputPrefix  = "MoneyMore_bars";
input ENUM_SK_SERVER_TZ InpServerTz = SK_TZ_GMT2_US_DST; // Broker server DST model
input int    InpFixedGmtOffset = 2;                      // Fixed offset when InpServerTz=SK_TZ_FIXED

int g_manifest = INVALID_HANDLE;
int g_sessions = INVALID_HANDLE;
CSkClock g_clock;

void Manifest(const string file, const string symbol, const string timeframe, const int rows,
              const string first_bar, const string last_bar, const string error)
  {
   if(g_manifest == INVALID_HANDLE)
      return;
   string kv = "file=" + file;
   kv += ";symbol=" + symbol;
   kv += ";timeframe=" + timeframe;
   kv += ";rows=" + IntegerToString(rows);
   kv += ";first_bar=" + first_bar;
   kv += ";last_bar=" + last_bar;
   kv += ";server_time=" + TimeToString(TimeTradeServer(), TIME_DATE | TIME_SECONDS);
   kv += ";server_gmt_offset_seconds=" + IntegerToString((long)TimeGMTOffset());
   kv += ";server_tz_model=" + ServerTzName();
   kv += ";broker_server=" + CsvText(AccountInfoString(ACCOUNT_SERVER));
   kv += ";broker_company=" + CsvText(AccountInfoString(ACCOUNT_COMPANY));
   kv += ";account_login=" + IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN));
   kv += ";error=" + error;
   FileWriteString(g_manifest, "EXPORT|" + kv + "\r\n");
   FileFlush(g_manifest);
  }

string SafeName(const string value)
  {
   string result = "";
   for(int i = 0; i < StringLen(value); i++)
     {
      ushort ch = StringGetCharacter(value, i);
      if((ch >= '0' && ch <= '9') || (ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z') || ch == '_' || ch == '-')
         result += CharToString((uchar)ch);
      else
         result += "_";
     }
   return result;
  }

string CsvText(const string value)
  {
   string result = value;
   StringReplace(result, ",", " ");
   StringReplace(result, "\r", " ");
   StringReplace(result, "\n", " ");
   StringReplace(result, ";", " ");
   return result;
  }

string ServerTzName()
  {
   if(InpServerTz == SK_TZ_GMT2_US_DST)
      return "us-dst";
   if(InpServerTz == SK_TZ_GMT2_EU_DST)
      return "eu-dst";
   if(InpServerTz == SK_TZ_FIXED)
      return "fixed";
   if(InpServerTz == SK_TZ_AUTO_LIVE)
      return "auto-live";
   return "unknown";
  }

void WriteSymbolSessions(const string symbol)
  {
   if(g_sessions == INVALID_HANDLE)
      return;
   string broker_server = CsvText(AccountInfoString(ACCOUNT_SERVER));
   string broker_company = CsvText(AccountInfoString(ACCOUNT_COMPANY));
   long account_login = AccountInfoInteger(ACCOUNT_LOGIN);
   string exported_at = TimeToString(TimeTradeServer(), TIME_DATE | TIME_SECONDS);
   int written = 0;
   for(int session_type = 0; session_type <= 1; session_type++)
     {
      for(int day = 0; day < 7; day++)
        {
         for(uint session_index = 0; session_index < 32; session_index++)
           {
            datetime from = 0, to = 0;
            bool ok = session_type == 0
                      ? SymbolInfoSessionTrade(symbol, (ENUM_DAY_OF_WEEK)day, session_index, from, to)
                      : SymbolInfoSessionQuote(symbol, (ENUM_DAY_OF_WEEK)day, session_index, from, to);
            if(!ok)
               break;
            FileWriteString(g_sessions,
                            CsvText(symbol) + ","
                            + IntegerToString(day) + ","
                            + IntegerToString((int)session_index) + ","
                            + (session_type == 0 ? "trade" : "quote") + ","
                            + IntegerToString((int)from) + ","
                            + IntegerToString((int)to) + ","
                            + TimeToString(from, TIME_MINUTES) + ","
                            + TimeToString(to, TIME_MINUTES) + ","
                            + broker_server + ","
                            + broker_company + ","
                            + IntegerToString(account_login) + ","
                            + ServerTzName() + ","
                            + exported_at + "\n");
            written++;
           }
        }
     }
   FileFlush(g_sessions);
   PrintFormat("[EXPORT] %s wrote %d symbol session rows", symbol, written);
  }

ENUM_TIMEFRAMES TimeframeFromName(const string name, bool &ok)
  {
   ok = true;
   if(name == "M1") return PERIOD_M1;
   if(name == "M5") return PERIOD_M5;
   if(name == "M15") return PERIOD_M15;
   if(name == "M30") return PERIOD_M30;
   if(name == "H1") return PERIOD_H1;
   if(name == "H2") return PERIOD_H2;
   if(name == "H4") return PERIOD_H4;
   if(name == "H6") return PERIOD_H6;
   if(name == "H12") return PERIOD_H12;
   if(name == "D1") return PERIOD_D1;
   if(name == "W1") return PERIOD_W1;
   if(name == "MN1") return PERIOD_MN1;
   ok = false;
   return PERIOD_M15;
  }

int LoadRecentRates(const string symbol, const ENUM_TIMEFRAMES tf, MqlRates &rates[])
  {
   int copied = -1;
   int count = MathMax(100, InpMaxBars) + 2;
   for(int attempt = 0; attempt < 30 && !IsStopped(); attempt++)
     {
      ResetLastError();
      copied = CopyRates(symbol, tf, 0, count, rates);
      if(copied > 0 && (bool)SeriesInfoInteger(symbol, tf, SERIES_SYNCHRONIZED))
         break;
      Sleep(500);
     }
   return copied;
  }

void ExportSeries(const string symbol, const string timeframe_name)
  {
   bool tf_ok = false;
   ENUM_TIMEFRAMES tf = TimeframeFromName(timeframe_name, tf_ok);
   string filename = InpOutputPrefix + "_" + SafeName(symbol) + "_" + timeframe_name + ".csv";
   if(!tf_ok)
     {
      Manifest(filename, symbol, timeframe_name, 0, "", "", "unsupported_timeframe");
      return;
     }
   MqlRates rates[];
   int copied = LoadRecentRates(symbol, tf, rates);
   if(copied <= 0)
     {
      Manifest(filename, symbol, timeframe_name, 0, "", "", IntegerToString(GetLastError()));
      return;
     }
   int handle = FileOpen(filename, FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_SHARE_READ);
   if(handle == INVALID_HANDLE)
     {
      Manifest(filename, symbol, timeframe_name, 0, "", "", "file_open_" + IntegerToString(GetLastError()));
      return;
     }
   FileWriteString(handle, "symbol,timeframe,time_server,time_utc_estimate,open,high,low,close,volume,tick_volume,spread,point,digits,server_gmt_offset_seconds,broker_server,broker_company,account_login,server_timezone_model\n");
   datetime current_open = iTime(symbol, tf, 0);
   datetime oldest_allowed = TimeTradeServer() - (datetime)MathMax(1, InpBarYears) * 365 * 86400;
   int digits = (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS);
   double point = SymbolInfoDouble(symbol, SYMBOL_POINT);
   string broker_server = CsvText(AccountInfoString(ACCOUNT_SERVER));
   string broker_company = CsvText(AccountInfoString(ACCOUNT_COMPANY));
   long account_login = AccountInfoInteger(ACCOUNT_LOGIN);
   string server_tz_name = ServerTzName();
   int written = 0;
   string first_bar = "";
   string last_bar = "";
   for(int i = 0; i < copied && !IsStopped(); i++)
     {
      if(rates[i].time >= current_open || rates[i].time < oldest_allowed)
         continue;
      string stamp = TimeToString(rates[i].time, TIME_DATE | TIME_MINUTES);
      long offset = (long)g_clock.ServerOffsetSec(rates[i].time);
      string utc_stamp = TimeToString(rates[i].time - (datetime)offset, TIME_DATE | TIME_MINUTES);
      FileWriteString(handle,
                      symbol + "," + timeframe_name + "," + stamp + "," + utc_stamp + ","
                      + DoubleToString(rates[i].open, digits) + ","
                      + DoubleToString(rates[i].high, digits) + ","
                      + DoubleToString(rates[i].low, digits) + ","
                      + DoubleToString(rates[i].close, digits) + ","
                      + DoubleToString((double)rates[i].real_volume, 0) + ","
                      + IntegerToString(rates[i].tick_volume) + ","
                      + IntegerToString(rates[i].spread) + ","
                      + DoubleToString(point, 10) + ","
                      + IntegerToString(digits) + ","
                      + IntegerToString(offset) + ","
                      + broker_server + ","
                      + broker_company + ","
                      + IntegerToString(account_login) + ","
                      + server_tz_name + "\n");
      if(first_bar == "" || stamp < first_bar)
         first_bar = stamp;
      if(last_bar == "" || stamp > last_bar)
         last_bar = stamp;
      written++;
     }
   FileClose(handle);
   Manifest(filename, symbol, timeframe_name, written, first_bar, last_bar, written > 0 ? "0" : "no_closed_bars");
   PrintFormat("[EXPORT] %s %s wrote %d bars to %s", symbol, timeframe_name, written, filename);
  }

void OnStart()
  {
   if(InpMaxBars < 100 || InpMaxBars > 1000000)
     {
      Print("[INIT] InpMaxBars must be between 100 and 1000000");
      return;
     }
   g_clock.Init(InpServerTz, InpFixedGmtOffset);
   for(int wait = 0; wait < 120 && !TerminalInfoInteger(TERMINAL_CONNECTED) && !IsStopped(); wait++)
      Sleep(1000);
   g_manifest = FileOpen(InpOutputPrefix + "_manifest.txt", FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_SHARE_READ);
   if(g_manifest == INVALID_HANDLE)
     {
      Print("[INIT] cannot open manifest error ", GetLastError());
      return;
     }
   g_sessions = FileOpen("MoneyMore_symbol_sessions.csv", FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_SHARE_READ);
   if(g_sessions == INVALID_HANDLE)
      Print("[INIT] cannot open MoneyMore_symbol_sessions.csv error ", GetLastError());
   else
      FileWriteString(g_sessions, "symbol,day_of_week,session_index,session_type,start_seconds,end_seconds,start_time,end_time,broker_server,broker_company,account_login,server_timezone_model,server_time\n");
   string symbols[];
   string timeframes[];
   StringSplit(InpSymbols, ',', symbols);
   StringSplit(InpTimeframes, ',', timeframes);
   for(int s = 0; s < ArraySize(symbols) && !IsStopped(); s++)
     {
      string symbol = symbols[s];
      StringTrimLeft(symbol);
      StringTrimRight(symbol);
      if(symbol == "" || !SymbolSelect(symbol, true))
        {
         Manifest("", symbol, "", 0, "", "", "symbol_unavailable");
         continue;
        }
      WriteSymbolSessions(symbol);
      for(int t = 0; t < ArraySize(timeframes) && !IsStopped(); t++)
        {
         string timeframe = timeframes[t];
         StringTrimLeft(timeframe);
         StringTrimRight(timeframe);
         if(timeframe != "")
            ExportSeries(symbol, timeframe);
        }
     }
   FileWriteString(g_manifest, (IsStopped() ? "STOPPED" : "DONE") + "|finished=" + TimeToString(TimeLocal(), TIME_DATE | TIME_SECONDS) + "\r\n");
   FileClose(g_manifest);
   if(g_sessions != INVALID_HANDLE)
      FileClose(g_sessions);
   Print("[EXPORT] finished");
  }
//+------------------------------------------------------------------+
