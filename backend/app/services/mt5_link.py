"""MT5 Link — the terminal companion service.

One module owns the app<->MetaTrader 5 relationship instead of letting it stay
scattered across routers and tools:

- ``local_fingerprint`` / ``account_fingerprint`` describe the local install
  and the live terminal behind an account's MCP endpoint.
- ``build_checklist`` turns that fingerprint into an ordered setup checklist
  the user can work through to familiarise a terminal with the app.
- ``reconcile`` regularizes state: it compares dashboard bot rows, control
  files, EA heartbeats and live positions and reports every drift it finds.
- Normalization rules live here once: canonical symbol names, the supported
  native timeframes plus the non-native horizon profiles, the per-install
  server-clock model, the MoneyMore magic-number pool, and the cached symbol
  contract table that risk sizing and the EA must agree on.

Nothing in this module places or modifies orders. Where the terminal is
unreachable the functions report state instead of raising, except the
explicit refresh action which surfaces the connection error.
"""

import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from ..config import DATA_DIR, DEFAULT_MT5_MQL5_ROOT, PROJECT_ROOT
from ..db import execute, get_setting, row, rows, set_setting
from ..security import unprotect_text
from .control_plane import bot_runtime, common_files_root, files_root, normalize_autonomy_level
from .mt5_mcp import Mt5McpClient, Mt5McpError
from .synthetic_instruments import classify_symbol, symbols_profile

METAEDITOR_PATH = Path(r"C:\Program Files\MetaTrader 5\MetaEditor64.exe")
TERMINAL_PATH = Path(r"C:\Program Files\MetaTrader 5\terminal64.exe")
FRP_DIR = PROJECT_ROOT / "tools" / "remote"
TUNNEL_TOKEN_FILE = DATA_DIR / "tunnel_api_token.txt"
DEFAULT_MCP_URL = "http://127.0.0.1:22346/mcp"

NATIVE_TIMEFRAMES = ["M1", "M5", "M15", "M30", "H1", "H2", "H4", "H6", "H12", "D1", "W1", "MN1"]
# Non-native requests are executed on a native timeframe with a hard holding
# horizon, per AGENTS.md. The absolute cap is ~six months; one-year trades are
# never designed.
EXECUTION_HORIZONS = {
    "3D": {"timeframe": "H1", "max_hold_hours": 72},
    "7D": {"timeframe": "H2", "max_hold_hours": 168},
    "14D": {"timeframe": "H6", "max_hold_hours": 336},
    "30D": {"timeframe": "H12", "max_hold_hours": 720},
    "3M": {"timeframe": "D1", "max_hold_hours": 2160},
    "6M": {"timeframe": "D1", "max_hold_hours": 4320},
}
MAX_POSITION_HOLD_HOURS = 4320

# Magic numbers handed out to bots. Keep them inside one contiguous
# MoneyMore-owned band so reconciliation can tell dashboard positions from
# anything else on the account.
MAGIC_BASE = 90241000
MAGIC_SPAN = 2000

SERVER_TZ_MODELS = ("eu-dst", "us-dst", "fixed")
DEFAULT_SERVER_TZ_MODEL = "eu-dst"

LIST_KEYS = ("items", "symbols", "positions", "orders", "history", "data", "result", "rows")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


#--- tolerant MCP envelope helpers (schemas are discovered per terminal build)


def _list_items(payload, *preferred_keys) -> list:
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for key in (*preferred_keys, *LIST_KEYS):
        value = payload.get(key)
        if isinstance(value, list):
            return value
        if isinstance(value, dict):
            found = _list_items(value, *preferred_keys)
            if found:
                return found
    return []


def _first_present(item, *keys):
    if not isinstance(item, dict):
        return None
    for key in keys:
        if item.get(key) is not None:
            return item[key]
    return None


def _first_number(item, *keys):
    value = _first_present(item, *keys)
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _dig(payload, *keys):
    """Best-effort field lookup inside nested MCP response envelopes."""
    if isinstance(payload, dict):
        value = _first_present(payload, *keys)
        if value is not None:
            return value
        for nested in payload.values():
            if isinstance(nested, dict):
                found = _dig(nested, *keys)
                if found is not None:
                    return found
    return None


def _tool_names(client: Mt5McpClient) -> set[str]:
    return {tool.get("name", "") for tool in client.rpc("tools/list", {}).get("result", {}).get("tools", []) if tool.get("name")}


def _pick_tool(names: set[str], *candidates: str) -> str | None:
    for name in candidates:
        if name in names:
            return name
    return None


def _mcp_client_for(account: dict) -> Mt5McpClient:
    if not account.get("mcp_api_key_encrypted"):
        raise Mt5McpError(f"account '{account['label']}' has no MCP API key saved")
    key = unprotect_text(account["mcp_api_key_encrypted"])
    return Mt5McpClient(account.get("mcp_url") or DEFAULT_MCP_URL, key, timeout=12)


#--- normalization -----------------------------------------------------------


def canonical_symbol(raw: str) -> str:
    """Normalize a user-typed symbol to the app's canonical form.

    Synthetic names are case- and space-sensitive (``Volatility 75 Index``);
    only whitespace is collapsed. Alphanumeric tickers uppercase safely.
    """
    text = re.sub(r"\s+", " ", str(raw or "").strip())
    if not text:
        return ""
    if classify_symbol(text):
        return text
    if re.fullmatch(r"[A-Za-z0-9._\-+]+", text):
        return text.upper()
    return text


def execution_profile(requested: str) -> dict | None:
    """Resolve a requested timeframe/horizon to its execution contract."""
    key = str(requested or "").strip().upper()
    if key in NATIVE_TIMEFRAMES:
        return {"requested": key, "native": True, "timeframe": key, "max_position_hold_hours": None}
    profile = EXECUTION_HORIZONS.get(key)
    if profile:
        return {
            "requested": key,
            "native": False,
            "timeframe": profile["timeframe"],
            "max_position_hold_hours": min(profile["max_hold_hours"], MAX_POSITION_HOLD_HOURS),
        }
    return None


def execution_timeframes() -> dict:
    return {
        "native": NATIVE_TIMEFRAMES,
        "horizons": {key: {"timeframe": value["timeframe"], "max_position_hold_hours": value["max_hold_hours"]} for key, value in EXECUTION_HORIZONS.items()},
        "max_position_hold_hours": MAX_POSITION_HOLD_HOURS,
    }


def next_magic() -> dict:
    used = sorted({int(item["magic"]) for item in rows("SELECT magic FROM bots") if item.get("magic")})
    taken = set(used)
    for candidate in range(MAGIC_BASE + 1, MAGIC_BASE + MAGIC_SPAN):
        if candidate not in taken:
            return {"magic": candidate, "pool": [MAGIC_BASE + 1, MAGIC_BASE + MAGIC_SPAN - 1], "in_use": used}
    return {"magic": None, "pool": [MAGIC_BASE + 1, MAGIC_BASE + MAGIC_SPAN - 1], "in_use": used, "error": "MoneyMore magic pool exhausted"}


def server_timezone_model() -> dict:
    model = get_setting("mt5_server_tz_model", DEFAULT_SERVER_TZ_MODEL) or DEFAULT_SERVER_TZ_MODEL
    if model not in SERVER_TZ_MODELS:
        model = DEFAULT_SERVER_TZ_MODEL
    try:
        fixed_hours = int(float(get_setting("mt5_server_tz_fixed_hours", "2") or "2"))
    except ValueError:
        fixed_hours = 2
    return {
        "model": model,
        "fixed_gmt_offset_hours": fixed_hours,
        "supported": list(SERVER_TZ_MODELS),
        "note": "eu-dst matches MetaQuotes-Demo GMT+2/+3 switching; use fixed with a GMT offset for brokers that never shift.",
    }


def describe_symbols(raw_symbols: list[str]) -> dict:
    """Canonicalize a symbol list and attach synthetic-instrument metadata."""
    canonical = []
    for raw in raw_symbols or []:
        symbol = canonical_symbol(raw)
        if symbol and symbol not in canonical:
            canonical.append(symbol)
    profile = symbols_profile(canonical)
    return {"canonical": canonical, **profile}


#--- fingerprints ------------------------------------------------------------


def _mtime_iso(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds")
    except OSError:
        return ""


def local_fingerprint() -> dict:
    """Describe this machine's MetaTrader install and the project's EA builds."""
    experts_dir = PROJECT_ROOT / "mql5" / "Experts" / "MoneyMore"
    experts = []
    for source in sorted(experts_dir.glob("*.mq5")):
        deployed = DEFAULT_MT5_MQL5_ROOT / "Experts" / "MoneyMore" / f"{source.stem}.ex5"
        source_mtime = source.stat().st_mtime if source.is_file() else 0
        deployed_mtime = deployed.stat().st_mtime if deployed.is_file() else 0
        experts.append(
            {
                "name": source.name,
                "deployed": deployed.is_file(),
                "deployed_path": str(deployed),
                "source_mtime": _mtime_iso(source),
                "deployed_mtime": _mtime_iso(deployed) if deployed.is_file() else "",
                "deployed_newer_than_source": bool(deployed_mtime and deployed_mtime >= source_mtime),
            }
        )
    frpc_config = FRP_DIR / "frpc.toml"
    vps_server = ""
    if frpc_config.is_file():
        match = re.search(r'(?m)^serverAddr\s*=\s*"([^"]+)"', frpc_config.read_text(encoding="utf-8", errors="ignore"))
        vps_server = match.group(1) if match else ""
    return {
        "mql5_root": str(DEFAULT_MT5_MQL5_ROOT),
        "mql5_root_exists": DEFAULT_MT5_MQL5_ROOT.is_dir(),
        "metaeditor_exists": METAEDITOR_PATH.is_file(),
        "terminal_exists": TERMINAL_PATH.is_file(),
        "files_root": str(files_root()),
        "common_files_root": str(common_files_root()),
        "experts": experts,
        "remote": {
            "tunnel_config_exists": frpc_config.is_file(),
            "api_token_file_exists": TUNNEL_TOKEN_FILE.is_file(),
            "vps_server": vps_server,
            "public_url": f"https://{vps_server}.nip.io:8443" if vps_server else "",
        },
    }


def account_fingerprint(account: dict) -> dict:
    """Probe the terminal behind an account's MCP endpoint.

    Reports connectivity, the live login/server (guarding the shared-port trap
    where the first terminal started silently wins :22346), available tools
    and the terminal clock. Never raises for an unreachable terminal.
    """
    result = {
        "account": {
            "id": account["id"],
            "label": account["label"],
            "login": account["login"],
            "server": account["server"],
            "environment": account.get("environment"),
            "broker_type": account.get("broker_type"),
            "mcp_url": account.get("mcp_url") or DEFAULT_MCP_URL,
            "status": account.get("status"),
        },
        "mcp_configured": bool(account.get("mcp_api_key_encrypted")),
        "connected": False,
    }
    if not result["mcp_configured"]:
        result["error"] = "No MCP API key saved on this account"
        return result
    try:
        client = _mcp_client_for(account)
        names = _tool_names(client)
    except (Mt5McpError, RuntimeError) as exc:
        result["error"] = str(exc)
        return result

    from .chat_tools import MCP_READ_TOOLS, MCP_WRITE_TOOLS

    result["connected"] = True
    result["tool_count"] = len(names)
    result["read_tools"] = sorted(name for name in names if name in MCP_READ_TOOLS)
    result["order_tools"] = sorted(name for name in names if name in MCP_WRITE_TOOLS)

    if "get_workspace_info" in names:
        result["workspace"] = client.call("get_workspace_info")

    account_tool = _pick_tool(names, "get_trading_account_info", "terminal_get_account_info")
    if account_tool:
        payload = client.call(account_tool)
        live_login = _dig(payload, "login", "account", "account_login")
        live_server = _dig(payload, "server", "trade_server")
        result["live_account"] = {
            "login": live_login,
            "server": live_server,
            "company": _dig(payload, "company", "company_name", "broker"),
            "name": _dig(payload, "name", "account_name"),
            "currency": _dig(payload, "currency", "account_currency"),
            "balance": _first_number(payload, "balance"),
            "equity": _first_number(payload, "equity"),
            "leverage": _first_number(payload, "leverage"),
            "trade_mode": _dig(payload, "trade_mode", "account_trade_mode"),
        }
        result["login_match"] = None if live_login in (None, "") else str(live_login) == str(account["login"])
        stored_server = str(account.get("server") or "").strip().lower()
        result["server_match"] = None if not live_server or not stored_server else str(live_server).strip().lower() == stored_server

    if "terminal_get_info" in names:
        payload = client.call("terminal_get_info")
        result["terminal"] = {
            "build": _dig(payload, "build", "terminal_build", "version"),
            "mcp_trade_allowed": _dig(payload, "mcp_trade_allowed", "trade_allowed"),
            "connected": _dig(payload, "connected", "terminal_connected"),
            "raw": payload if isinstance(payload, dict) else {},
        }

    if "get_time_information" in names:
        result["terminal_time"] = client.call("get_time_information")

    return result


#--- guided checklist --------------------------------------------------------


def build_checklist(account: dict | None) -> dict:
    """Ordered familiarization checklist: each item reports ok/warn/fail/info
    plus the fix the user should apply when it is not green."""
    items = []
    env = local_fingerprint()

    def add(check_id, title, status, detail, fix=""):
        items.append({"id": check_id, "title": title, "status": status, "detail": detail, "fix": fix})

    if env["terminal_exists"] and env["metaeditor_exists"]:
        add("terminal-installed", "MetaTrader 5 installed", "ok", "terminal64.exe and MetaEditor64.exe found under C:\\Program Files\\MetaTrader 5.")
    elif env["terminal_exists"]:
        add("terminal-installed", "MetaTrader 5 installed", "warn", "terminal64.exe found but MetaEditor64.exe is missing; compiling EAs needs MetaEditor.")
    else:
        add("terminal-installed", "MetaTrader 5 installed", "fail", "terminal64.exe not found at the expected path.", "Install MetaTrader 5 or update the configured terminal path on the account.")

    if env["mql5_root_exists"]:
        add("mql5-root", "MQL5 data root reachable", "ok", f"{env['mql5_root']} — Files bridge at {env['files_root']}.")
    else:
        add("mql5-root", "MQL5 data root reachable", "fail", f"{env['mql5_root']} does not exist.", "Verify the active data layout in MetaTrader via File > Open Data Folder, then set the account's data path.")

    if not account:
        add("account-configured", "Account configured", "fail", "No account row exists yet.", "Add a demo account in Accounts with the terminal login and server.")
        return {"items": items, "ok": _count(items, "ok"), "warn": _count(items, "warn"), "fail": _count(items, "fail"), "info": _count(items, "info"), "ready": False}
    add("account-configured", "Account configured", "ok", f"'{account['label']}' → login {account['login']} on {account['server']} ({account.get('environment')}).")

    has_key = bool(account.get("mcp_api_key_encrypted"))
    if has_key:
        add("mcp-key", "MCP API key saved", "ok", "A terminal MCP key is stored (DPAPI-encrypted) on this account.")
    else:
        add("mcp-key", "MCP API key saved", "fail", "No MCP key on this account.", "In MetaTrader: Tools > Options > MCP > Enable internal server, generate a key, then save it on the account.")

    fingerprint = account_fingerprint(account) if has_key else {"connected": False}
    if fingerprint.get("connected"):
        add("mcp-reachable", "Terminal MCP reachable", "ok", f"{fingerprint.get('tool_count', 0)} tools advertised on {account.get('mcp_url') or DEFAULT_MCP_URL}.")
    elif has_key:
        add(
            "mcp-reachable", "Terminal MCP reachable", "fail",
            fingerprint.get("error") or "endpoint unreachable",
            "Start the terminal and check Tools > Options > MCP. The server listens on 127.0.0.1 only; when two terminals share a PC the first one started wins the port.",
        )
    else:
        add("mcp-reachable", "Terminal MCP reachable", "info", "Skipped until an MCP key is saved.")

    if fingerprint.get("connected"):
        login_match = fingerprint.get("login_match")
        server_match = fingerprint.get("server_match")
        if login_match is True and server_match in (True, None):
            live = fingerprint.get("live_account") or {}
            add("account-match", "Live account matches", "ok", f"Terminal is on login {live.get('login')} @ {live.get('server') or 'unknown server'}.")
        elif login_match is False:
            live = fingerprint.get("live_account") or {}
            add("account-match", "Live account matches", "fail", f"Terminal is on login {live.get('login')} but this account expects {account['login']}.", "Another terminal may have claimed the MCP port first, or the account row is stale. Confirm get_trading_account_info on the intended terminal.")
        else:
            add("account-match", "Live account matches", "warn", "Could not read the live login/server from the terminal.", "Check the account server field and that the terminal is logged in.")

    compiled = [expert for expert in env["experts"] if expert["deployed"]]
    stale = [expert for expert in compiled if not expert["deployed_newer_than_source"]]
    if compiled and not stale:
        add("ea-compiled", "EA compiled & deployed", "ok", f"{len(compiled)} expert(s) under {env['mql5_root']}\\Experts\\MoneyMore are newer than their sources.")
    elif compiled:
        add("ea-compiled", "EA compiled & deployed", "warn", f"{len(stale)} deployed .ex5 file(s) are older than the project source.", "Re-run python tools/compile_mql5_local.py so the terminal trades the current code.")
    else:
        add("ea-compiled", "EA compiled & deployed", "fail", "No compiled MoneyMore .ex5 under the active MQL5 root.", "Run python tools/compile_mql5_local.py — it requires 0 errors and 0 warnings before deploying.")

    bots = rows("SELECT * FROM bots ORDER BY id")
    heartbeats = [bot_runtime(bot) for bot in bots]
    fresh = [rt for rt in heartbeats if rt.get("ea_connected")]
    aged = [rt for rt in heartbeats if rt.get("status_age_seconds") is not None and not rt.get("ea_connected")]
    if not bots:
        add("ea-heartbeat", "EA heartbeat", "info", "No bots configured yet, so nothing is expected to write a status file.")
    elif fresh:
        add("ea-heartbeat", "EA heartbeat", "ok", f"{len(fresh)} of {len(bots)} bot(s) have a fresh EA status file (≤90s).")
    elif aged:
        add("ea-heartbeat", "EA heartbeat", "warn", "Status files exist but are all stale — the EA is not currently attached or the market/terminal is closed.", "Attach MoneyMoreAutonomousEA to a chart with Algo Trading enabled.")
    else:
        add("ea-heartbeat", "EA heartbeat", "warn", "No EA status file found for any bot.", "Attach MoneyMoreAutonomousEA to a chart; it writes MoneyMore_status.json every tick/timer.")

    from .control_plane import control_path, read_control_file

    control = read_control_file()
    if control.get("control_version"):
        add("control-channel", "Control channel", "ok", f"{control_path().name} version {control['control_version']} is on disk for the EA to read.")
    elif control_path().is_file():
        add("control-channel", "Control channel", "warn", f"{control_path().name} exists but has no control_version.")
    else:
        add("control-channel", "Control channel", "warn", f"{control_path().name} has not been written yet.", "Start or configure a bot; the control plane writes the file automatically.")

    if fingerprint.get("connected"):
        allowed = (fingerprint.get("terminal") or {}).get("mcp_trade_allowed")
        add(
            "trading-permission", "MCP trading permission", "info",
            f"Terminal reports mcp_trade_allowed={allowed!r} — this flag is true regardless of the Tools > Options > AI Assistant > Trading setting.",
            "Verify on the tab itself: 'Manual confirmation' blocks all outside order tools entirely; 'Enabled' lets any key holder trade immediately.",
        )
    else:
        add("trading-permission", "MCP trading permission", "info", "Requires a reachable terminal; verify Tools > Options > AI Assistant > Trading on the terminal itself.")

    remote = env["remote"]
    if remote["tunnel_config_exists"] and remote["api_token_file_exists"]:
        add("remote-access", "Remote access (phone)", "ok", f"frp tunnel config + API token present; public URL {remote['public_url'] or 'unresolved'}. The VPS relays to this machine — the laptop must stay on.")
    elif remote["tunnel_config_exists"]:
        add("remote-access", "Remote access (phone)", "warn", "Tunnel config exists but the API token file is missing; remote requests would be unauthenticated or refused.", "Create backend/data/tunnel_api_token.txt and start the backend via tools/remote/start_backend.ps1.")
    else:
        add("remote-access", "Remote access (phone)", "info", "No frp tunnel configured — dashboard is local-only.", "Run tools/remote/provision_vps.py and tools/remote/install_autostart.ps1 to expose the app through the VPS.")

    tz = server_timezone_model()
    add("server-clock", "Server clock model", "info", f"Bar timestamps are normalized with the '{tz['model']}' model (fixed offset {tz['fixed_gmt_offset_hours']}h when applicable).", "If the broker does not follow the MetaQuotes GMT+2/+3 schedule, set mt5_server_tz_model/mt5_server_tz_fixed_hours before importing bars.")

    return {
        "items": items,
        "ok": _count(items, "ok"),
        "warn": _count(items, "warn"),
        "fail": _count(items, "fail"),
        "info": _count(items, "info"),
        "ready": _count(items, "fail") == 0,
        "account_id": account["id"],
        "generated_at": utc_now_iso(),
    }


def _count(items: list[dict], status: str) -> int:
    return sum(1 for item in items if item["status"] == status)


#--- reconciliation ----------------------------------------------------------


def reconcile(account: dict | None = None, *, include_positions: bool = True) -> dict:
    """Compare dashboard bot state with control files, EA heartbeats and live
    terminal positions. Every mismatch becomes a finding the UI can show."""
    findings = []
    bot_rows = []
    magic_owner: dict[int, dict] = {}
    claimed_symbols: set[str] = set()

    def finding(severity, kind, message, bot_id=None):
        entry = {"severity": severity, "kind": kind, "message": message}
        if bot_id is not None:
            entry["bot_id"] = bot_id
        findings.append(entry)

    for bot in rows("SELECT * FROM bots ORDER BY id"):
        runtime = bot_runtime(bot)
        try:
            symbols = json.loads(bot.get("symbols") or "[]")
        except ValueError:
            symbols = []
        canonical = [canonical_symbol(name) for name in symbols]
        claimed_symbols.update(canonical)
        profile = execution_profile(bot.get("timeframe"))

        magic = int(bot.get("magic") or 0)
        if magic in magic_owner:
            finding("error", "magic-collision", f"Magic {magic} is shared by '{magic_owner[magic]['name']}' and '{bot['name']}'; positions cannot be attributed.", bot["id"])
        else:
            magic_owner[magic] = bot

        status = bot.get("status") or "stopped"
        if status == "running" and not runtime.get("ea_connected"):
            finding("warn", "ea-offline", f"'{bot['name']}' is marked running but its EA status file is stale or missing.", bot["id"])
        if runtime.get("ea_connected") and runtime.get("acknowledged") is False:
            finding(
                "warn", "control-unacked",
                f"'{bot['name']}': control version {runtime.get('control_version_written')} written but the EA has only applied {runtime.get('control_version_applied')}.",
                bot["id"],
            )
        if status != "running" and runtime.get("ea_connected") and runtime.get("ea_enabled"):
            finding("info", "ea-still-enabled", f"'{bot['name']}' is {status} in the dashboard but the EA still reports enabled.", bot["id"])
        if profile is None:
            finding("warn", "timeframe-unsupported", f"'{bot['name']}' uses timeframe '{bot.get('timeframe')}' which is not a supported execution timeframe or horizon.", bot["id"])
        elif not profile["native"]:
            finding("info", "horizon-enforced", f"'{bot['name']}' requested {profile['requested']} → executes on {profile['timeframe']} with a {profile['max_position_hold_hours']}h holding cap.", bot["id"])

        profile_meta = symbols_profile(canonical)
        for note in profile_meta["notes"][:1]:
            if canonical:
                finding("info", "synthetic-symbols", f"'{bot['name']}': {note}", bot["id"])

        bot_rows.append(
            {
                "id": bot["id"],
                "name": bot["name"],
                "status": status,
                "autonomy_level": normalize_autonomy_level(bot.get("autonomy_level")),
                "magic": magic,
                "symbols": canonical,
                "timeframe": bot.get("timeframe"),
                "execution_profile": profile,
                "ea_connected": runtime.get("ea_connected"),
                "status_age_seconds": runtime.get("status_age_seconds"),
                "control_version_written": runtime.get("control_version_written"),
                "control_version_applied": runtime.get("control_version_applied"),
                "acknowledged": runtime.get("acknowledged"),
                "ea_enabled": runtime.get("ea_enabled"),
                "ea_positions": runtime.get("ea_positions"),
                "ea_halted": runtime.get("ea_halted"),
                "ea_catastrophic_halted": runtime.get("ea_catastrophic_halted"),
            }
        )

    positions = []
    position_error = ""
    if include_positions and account and account.get("mcp_api_key_encrypted"):
        try:
            client = _mcp_client_for(account)
            names = _tool_names(client)
            tool = _pick_tool(names, "get_trading_open_positions")
            if tool:
                positions = _list_items(client.call(tool), "positions")
        except (Mt5McpError, RuntimeError) as exc:
            position_error = str(exc)

    position_rows = []
    for position in positions:
        if not isinstance(position, dict):
            continue
        magic = _first_number(position, "magic", "magic_number", "position_magic")
        symbol = _first_present(position, "symbol", "name")
        ticket = _first_present(position, "ticket", "position", "id", "position_id")
        magic_int = int(magic) if magic is not None else None
        owner = magic_owner.get(magic_int) if magic_int is not None else None
        canonical = canonical_symbol(symbol or "")
        row_out = {
            "ticket": ticket,
            "symbol": symbol,
            "magic": magic_int,
            "owner": owner["name"] if owner else None,
            "volume": _first_number(position, "volume", "lots"),
            "profit": _first_number(position, "profit", "floating_profit"),
        }
        position_rows.append(row_out)
        if magic_int is None or magic_int == 0:
            finding("info", "manual-position", f"Position {ticket} on {symbol} has no magic — it is outside bot management.", None)
        elif owner is None:
            finding("warn", "orphan-position", f"Position {ticket} on {symbol} carries magic {magic_int}, which no configured bot owns.", None)
        elif canonical and canonical not in {canonical_symbol(s) for s in json.loads(owner.get("symbols") or "[]")}:
            finding("warn", "symbol-mismatch", f"Position {ticket} on {symbol} is owned by '{owner['name']}' but that symbol is not in the bot's list.", owner["id"])

    severities = {"error": 0, "warn": 0, "info": 0}
    for entry in findings:
        severities[entry["severity"]] = severities.get(entry["severity"], 0) + 1
    return {
        "findings": findings,
        "summary": severities,
        "bots": bot_rows,
        "positions": position_rows,
        "positions_error": position_error,
        "generated_at": utc_now_iso(),
    }


#--- symbol contract cache ---------------------------------------------------


def refresh_contracts(account: dict, limit: int = 500) -> dict:
    """Snapshot the terminal's market-watch contract specs into
    ``mt5_symbol_contracts`` so sizing/guard code reads one canonical table
    instead of rediscovering MCP schemas per call."""
    client = _mcp_client_for(account)
    names = _tool_names(client)
    tool = _pick_tool(names, "get_marketwatch_symbols")
    if not tool:
        raise Mt5McpError("terminal does not expose a marketwatch symbols tool")
    payload = {}
    last_error = ""
    for arguments in ({"include_hidden": False, "limit": limit, "visible_only": True}, {"include_hidden": False, "limit": limit}, {"limit": limit}, {}):
        result = client.call(tool, **arguments)
        if isinstance(result, dict) and result.get("isError"):
            last_error = str(result.get("error") or result.get("text") or result)
            continue
        payload = result
        break
    items = _list_items(payload, "symbols")
    if not items and last_error:
        raise Mt5McpError(f"terminal rejected {tool}: {last_error}")

    upserted = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        symbol = _first_present(item, "symbol", "name", "ticker")
        if not symbol:
            continue
        execute(
            """
            INSERT INTO mt5_symbol_contracts(account_id,symbol,digits,point,tick_size,tick_value,
                                           volume_min,volume_max,volume_step,stops_level,freeze_level,
                                           spread_points,raw,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)
            ON CONFLICT(account_id,symbol) DO UPDATE SET
                digits=excluded.digits, point=excluded.point, tick_size=excluded.tick_size,
                tick_value=excluded.tick_value, volume_min=excluded.volume_min,
                volume_max=excluded.volume_max, volume_step=excluded.volume_step,
                stops_level=excluded.stops_level, freeze_level=excluded.freeze_level,
                spread_points=excluded.spread_points, raw=excluded.raw, updated_at=CURRENT_TIMESTAMP
            """,
            (
                account["id"], str(symbol),
                _first_number(item, "digits", "price_digits"),
                _first_number(item, "point", "point_size"),
                _first_number(item, "tick_size", "trade_tick_size"),
                _first_number(item, "tick_value", "trade_tick_value"),
                _first_number(item, "volume_min", "min_volume", "volume_minimal"),
                _first_number(item, "volume_max", "volume_max", "max_volume"),
                _first_number(item, "volume_step", "volume_step", "lot_step"),
                _first_number(item, "stops_level", "trade_stops_level", "stops"),
                _first_number(item, "freeze_level", "trade_freeze_level"),
                _first_number(item, "spread", "spread_points", "current_spread"),
                json.dumps(item, default=str)[:4000],
            ),
        )
        upserted += 1
    return {"refreshed": upserted, "account_id": account["id"], "tool": tool, "updated_at": utc_now_iso()}


def contracts(account_id: int) -> list[dict]:
    return rows(
        "SELECT symbol,digits,point,tick_size,tick_value,volume_min,volume_max,volume_step,"
        "stops_level,freeze_level,spread_points,updated_at FROM mt5_symbol_contracts WHERE account_id=? ORDER BY symbol",
        (account_id,),
    )


#--- periodic probe ----------------------------------------------------------


def link_probe() -> dict:
    """Cheap heartbeat used by the background loop: updates the first
    MCP-configured account's status and stores a small summary the UI badge
    can read without doing its own MCP round-trip."""
    from .chat_tools import account_for_mcp

    account, _ = account_for_mcp(None)
    if not account:
        set_setting("mt5_link_state", "no-account")
        return {"state": "no-account"}
    if not account.get("mcp_api_key_encrypted"):
        set_setting("mt5_link_state", "no-key")
        set_setting("mt5_link_summary", json.dumps({"account_id": account["id"], "connected": False, "reason": "no-key"}))
        return {"state": "no-key", "account_id": account["id"]}
    try:
        client = _mcp_client_for(account)
        names = _tool_names(client)
        summary = {"account_id": account["id"], "connected": True, "tool_count": len(names), "probed_at": utc_now_iso()}
        account_tool = _pick_tool(names, "get_trading_account_info", "terminal_get_account_info")
        if account_tool:
            payload = client.call(account_tool)
            live_login = _dig(payload, "login", "account", "account_login")
            summary["live_login"] = live_login
            summary["login_match"] = None if live_login in (None, "") else str(live_login) == str(account["login"])
            summary["equity"] = _first_number(payload, "equity")
        execute("UPDATE accounts SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", ("mcp-connected", account["id"]))
        set_setting("mt5_link_state", "connected")
    except (Mt5McpError, RuntimeError) as exc:
        summary = {"account_id": account["id"], "connected": False, "error": str(exc)[:300], "probed_at": utc_now_iso()}
        execute("UPDATE accounts SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", ("mcp-error", account["id"]))
        set_setting("mt5_link_state", "unreachable")
    set_setting("mt5_link_summary", json.dumps(summary))
    return summary
