"""Tools available to the dashboard chat assistant.

Two families of tools exist:

1. Built-in control-plane tools, always available. They read the dashboard
   database and EA bridge files, or mutate bot/runtime state through the same
   code paths the dashboard buttons use.
2. MetaTrader 5 terminal MCP pass-through tools, available only when the
   selected account has a reachable MCP endpoint. Their schemas are discovered
   live from the terminal so argument shapes always match the server build.

Tools marked ``write=True`` are never executed directly by the model loop.
They become pending actions that the user must explicitly approve in the chat
UI first; only then does the exact approved operation run.
"""

import json
import time

from ..db import get_setting, row, rows
from ..security import unprotect_text
from .ai_engine import analyze
from .control_plane import (
    AUTONOMY_LEVEL_ALIASES,
    CANONICAL_AUTONOMY_LEVELS,
    bot_runtime,
    normalize_autonomy_level,
    read_status_file,
    write_bot_control,
    write_bot_control_preserving,
)
from .mt5_mcp import Mt5McpClient, Mt5McpError
from .portfolio_risk import portfolio_overview
from .trade_analytics import trades_overview

MAX_RESULT_CHARS = 6000

#--- MetaTrader terminal MCP pass-through whitelists. Names are the terminal's
#--- own tool names; the chat exposes them prefixed with ``mt5_``.
MCP_READ_TOOLS = {
    "terminal_get_info",
    "get_trading_account_info",
    "get_trading_open_positions",
    "get_trading_history_positions",
    "get_trading_history_orders",
    "trade_check_market_order",
    "trade_order_calc_margin",
    "trade_order_calc_profit",
    "get_chart_history",
    "get_marketwatch_symbols",
    "get_time_information",
}
MCP_WRITE_TOOLS = {
    "trade_send_market_order",
    "trade_send_pending_order",
    "trade_close_single_position",
    "trade_close_by_position",
    "trade_modify_sl_tp",
    "trade_delete_order",
}

_mcp_schema_cache: dict[tuple, tuple[float, list[dict]]] = {}
MCP_CACHE_SECONDS = 300


def _clip(value, limit: int = MAX_RESULT_CHARS) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str, indent=1)
    if len(text) > limit:
        return text[:limit] + "\n… (truncated)"
    return text


def public_account_summary(account: dict) -> dict:
    return {
        "id": account["id"],
        "label": account["label"],
        "login": account["login"],
        "server": account["server"],
        "environment": account["environment"],
        "status": account["status"],
        "mcp_configured": bool(account.get("mcp_api_key_encrypted")),
        "mcp_url": account.get("mcp_url", ""),
    }


def bot_summary(bot: dict, *, with_runtime: bool = True) -> dict:
    try:
        symbols = json.loads(bot.get("symbols") or "[]")
    except ValueError:
        symbols = []
    result = {
        "id": bot["id"],
        "name": bot["name"],
        "account_id": bot.get("account_id"),
        "status": bot["status"],
        "symbols": symbols,
        "timeframe": bot.get("timeframe"),
        "strategy_mode": bot.get("strategy_mode"),
        "max_risk_percent": bot.get("max_risk_percent"),
        "max_positions": bot.get("max_positions"),
    }
    if with_runtime:
        runtime = bot_runtime(bot)
        result["ea_connected"] = runtime.get("ea_connected")
        result["ea_positions"] = runtime.get("ea_positions")
        result["ea_equity"] = runtime.get("ea_equity")
    return result


#--- built-in tool implementations -------------------------------------------


def tool_get_dashboard_status() -> dict:
    accounts = rows("SELECT * FROM accounts ORDER BY id")
    bots = rows("SELECT * FROM bots ORDER BY id")
    ea = read_status_file()
    return {
        "global_kill_switch": get_setting("global_kill_switch", "0") == "1",
        "accounts": [public_account_summary(account) for account in accounts],
        "bots": [bot_summary(bot) for bot in bots],
        "ea_bridge": {
            "available": ea.get("available", False),
            "equity": ea.get("equity"),
            "balance": ea.get("balance"),
            "positions": ea.get("positions"),
            "halted": ea.get("halted"),
        },
    }


def tool_list_bots() -> list:
    return [bot_summary(bot) for bot in rows("SELECT * FROM bots ORDER BY id")]


def tool_list_accounts() -> list:
    return [public_account_summary(account) for account in rows("SELECT * FROM accounts ORDER BY id")]


def tool_analyze_market(arguments: dict) -> dict:
    symbol = str(arguments.get("symbol") or "").strip().upper()
    timeframe = str(arguments.get("timeframe") or "M15").strip().upper()
    if not symbol:
        return {"error": "symbol is required"}
    context = str(arguments.get("context") or "")
    decision = analyze(symbol, timeframe, context)
    return {"symbol": symbol, "timeframe": timeframe, "decision": decision}


def tool_get_trade_performance() -> dict:
    overview = trades_overview()
    if not overview.get("available"):
        return {"available": False, "message": overview.get("message", "No trades reported yet.")}
    analytics = overview.get("analytics") or {}
    positions = overview.get("positions") or []
    return {
        "available": True,
        "fresh": overview.get("fresh"),
        "analytics": analytics,
        "open_positions": [
            {
                "ticket": position.get("ticket"),
                "symbol": position.get("symbol"),
                "type": position.get("type"),
                "volume": position.get("volume"),
                "price_open": position.get("price_open"),
                "profit": position.get("profit"),
                "stop_loss": position.get("sl") or position.get("stop_loss"),
                "take_profit": position.get("tp") or position.get("take_profit"),
            }
            for position in positions[:25]
        ],
    }


def tool_get_recent_events(arguments: dict) -> list:
    try:
        limit = int(arguments.get("limit") or 20)
    except (TypeError, ValueError):
        limit = 20
    limit = max(1, min(100, limit))
    return [
        {
            "id": event["id"],
            "severity": event["severity"],
            "event_type": event["event_type"],
            "message": event["message"],
            "created_at": event["created_at"],
        }
        for event in rows("SELECT * FROM risk_events ORDER BY id DESC LIMIT ?", (limit,))
    ]


def tool_get_portfolio_risk() -> dict:
    return portfolio_overview()


def _get_bot_or_error(bot_id) -> tuple[dict | None, dict | None]:
    try:
        bot_id = int(bot_id)
    except (TypeError, ValueError):
        return None, {"error": "bot_id must be an integer"}
    bot = row("SELECT * FROM bots WHERE id=?", (bot_id,))
    if not bot:
        return None, {"error": f"bot {bot_id} not found"}
    return bot, None


def tool_start_bot(arguments: dict) -> dict:
    bot, error = _get_bot_or_error(arguments.get("bot_id"))
    if error:
        return error
    if get_setting("global_kill_switch", "0") == "1":
        return {"error": "global kill switch is enabled; clear it before starting bots"}
    path = write_bot_control(bot, enabled=True)
    from ..db import execute
    execute("UPDATE bots SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", ("running", bot["id"]))
    execute(
        "INSERT INTO risk_events(bot_id,account_id,event_type,severity,message,payload) VALUES(?,?,?,?,?,?)",
        (bot["id"], bot.get("account_id"), "bot-start", "info", "Bot started through chat assistant confirmation", json.dumps({"path": str(path), "source": "chat"})),
    )
    return {"started": True, "bot_id": bot["id"], "name": bot["name"]}


def tool_stop_bot(arguments: dict) -> dict:
    bot, error = _get_bot_or_error(arguments.get("bot_id"))
    if error:
        return error
    path = write_bot_control(bot, enabled=False)
    from ..db import execute
    execute("UPDATE bots SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", ("stopped", bot["id"]))
    execute(
        "INSERT INTO risk_events(bot_id,account_id,event_type,severity,message,payload) VALUES(?,?,?,?,?,?)",
        (bot["id"], bot.get("account_id"), "bot-stop", "info", "Bot stopped through chat assistant confirmation", json.dumps({"path": str(path), "source": "chat"})),
    )
    return {"stopped": True, "bot_id": bot["id"], "name": bot["name"]}


def tool_halt_bot(arguments: dict) -> dict:
    bot, error = _get_bot_or_error(arguments.get("bot_id"))
    if error:
        return error
    path = write_bot_control(bot, enabled=False, kill_switch=True)
    from ..db import execute
    execute("UPDATE bots SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", ("halted", bot["id"]))
    execute(
        "INSERT INTO risk_events(bot_id,account_id,event_type,severity,message,payload) VALUES(?,?,?,?,?,?)",
        (bot["id"], bot.get("account_id"), "bot-halt", "critical", "Bot halted through chat assistant confirmation", json.dumps({"path": str(path), "source": "chat"})),
    )
    return {"halted": True, "bot_id": bot["id"], "name": bot["name"]}


def tool_set_bot_autonomy_level(arguments: dict) -> dict:
    bot, error = _get_bot_or_error(arguments.get("bot_id"))
    if error:
        return error
    raw_level = str(arguments.get("level") or "").strip().lower()
    # normalize falls back to full-autonomous on unknown input, so validate the raw value first
    if raw_level not in CANONICAL_AUTONOMY_LEVELS and raw_level not in AUTONOMY_LEVEL_ALIASES:
        return {"error": f"level must be one of {sorted(CANONICAL_AUTONOMY_LEVELS)}"}
    level = normalize_autonomy_level(raw_level)
    previous = normalize_autonomy_level(bot.get("autonomy_level"))
    if level == previous:
        return {"bot_id": bot["id"], "autonomy_level": level, "changed": False}
    from ..db import execute
    execute("UPDATE bots SET autonomy_level=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", (level, bot["id"]))
    updated = row("SELECT * FROM bots WHERE id=?", (bot["id"],))
    path = write_bot_control_preserving(updated)
    execute(
        "INSERT INTO risk_events(bot_id,account_id,event_type,severity,message,payload) VALUES(?,?,?,?,?,?)",
        (
            bot["id"], bot.get("account_id"), "bot-autonomy-level", "warning",
            f"Autonomy level changed {previous} -> {level} through chat assistant confirmation",
            json.dumps({"path": str(path), "source": "chat", "previous": previous, "level": level}),
        ),
    )
    return {"bot_id": bot["id"], "autonomy_level": level, "changed": True, "control_file": str(path)}


def tool_set_global_kill_switch(arguments: dict) -> dict:
    enabled = bool(arguments.get("enabled"))
    from ..db import execute, set_setting
    from ..routers.risk import apply_global_kill_to_bots
    set_setting("global_kill_switch", "1" if enabled else "0")
    affected = apply_global_kill_to_bots(enabled)
    execute(
        "INSERT INTO risk_events(event_type,severity,message,payload) VALUES(?,?,?,?)",
        (
            "global-kill-switch",
            "critical" if enabled else "warning",
            "Global kill switch engaged through chat assistant confirmation" if enabled else "Global kill switch cleared through chat assistant confirmation; bots remain stopped",
            json.dumps({"enabled": enabled, "source": "chat", "bots_affected": affected}),
        ),
    )
    return {"global_kill_switch": enabled, "bots_affected": affected}


def tool_get_autonomous_status() -> dict:
    from ..routers.autonomy import autonomous_state
    state = autonomous_state()
    return {
        "configured_enabled": state["configured_enabled"],
        "active": state["active"],
        "execution_state": state["execution_state"],
        "message": state["message"],
        "bot": {"id": state["bot"]["id"], "name": state["bot"]["name"], "status": state["bot"].get("status")} if state.get("bot") else None,
        "account": state.get("account"),
        "global_kill_switch": state["global_kill_switch"],
        "ea_connected": state["ea_connected"],
        "validation": state.get("validation"),
    }


def tool_start_autonomous_trading(arguments: dict) -> dict:
    from ..routers.autonomy import AutonomousStartIn, start_autonomy
    payload = AutonomousStartIn(
        bot_id=arguments.get("bot_id"),
        clear_kill_switch=bool(arguments.get("clear_kill_switch", False)),
        reason=str(arguments.get("reason") or "chat assistant confirmed autonomous start")[:300],
    )
    result = start_autonomy(payload)
    return {
        "started": result.get("started", False),
        "execution_state": result["execution_state"],
        "message": result["message"],
        "bot_id": result.get("bot_id"),
    }


def tool_pause_autonomous_trading(arguments: dict) -> dict:
    from ..routers.autonomy import AutonomousPauseIn, pause_autonomy
    payload = AutonomousPauseIn(
        bot_id=arguments.get("bot_id"),
        reason=str(arguments.get("reason") or "chat assistant confirmed autonomous pause")[:300],
    )
    result = pause_autonomy(payload)
    return {
        "paused": result.get("paused", False),
        "execution_state": result["execution_state"],
        "message": result["message"],
    }


BUILTIN_TOOLS = {
    "get_dashboard_status": {
        "description": "Get an overview of the whole system: kill switch state, configured accounts, bots with runtime status, and the latest EA bridge heartbeat (equity, positions).",
        "parameters": {"type": "object", "properties": {}},
        "write": False,
        "handler": lambda args: tool_get_dashboard_status(),
    },
    "list_bots": {
        "description": "List all configured trading bots with their status, symbols, risk settings and EA connectivity.",
        "parameters": {"type": "object", "properties": {}},
        "write": False,
        "handler": lambda args: tool_list_bots(),
    },
    "list_accounts": {
        "description": "List configured MetaTrader 5 accounts with environment (demo/live), server, and whether a terminal MCP connection is configured.",
        "parameters": {"type": "object", "properties": {}},
        "write": False,
        "handler": lambda args: tool_list_accounts(),
    },
    "analyze_market": {
        "description": "Run the AI Governor market analysis for a symbol and timeframe. Returns a bounded guardrail decision (action, bias, risk multiplier, rationale), not a profit prediction.",
        "parameters": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "Symbol such as XAUUSD or EURUSD"},
                "timeframe": {"type": "string", "description": "Native MT5 timeframe: M1, M5, M15, M30, H1, H2, H4, H6, H12, D1, W1, MN1"},
                "context": {"type": "string", "description": "Optional extra context such as recent news headlines"},
            },
            "required": ["symbol"],
        },
        "write": False,
        "handler": tool_analyze_market,
    },
    "get_trade_performance": {
        "description": "Get trade performance analytics and currently open positions as reported by the EA bridge: win/loss counts, profit factors, costs, and per-position details.",
        "parameters": {"type": "object", "properties": {}},
        "write": False,
        "handler": lambda args: tool_get_trade_performance(),
    },
    "get_recent_events": {
        "description": "Get recent control-plane and risk events (bot starts/stops, halts, kill switch actions, risk triggers).",
        "parameters": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "description": "Maximum events to return, default 20"}},
        },
        "write": False,
        "handler": tool_get_recent_events,
    },
    "get_portfolio_risk": {
        "description": "Get portfolio-level exposure: stop-risk totals, same-direction concentration, and margin utilization warnings across account positions.",
        "parameters": {"type": "object", "properties": {}},
        "write": False,
        "handler": lambda args: tool_get_portfolio_risk(),
    },
    "start_bot": {
        "description": "Start a bot (enable execution through its control file). Requires user confirmation. Blocked while the global kill switch is engaged.",
        "parameters": {
            "type": "object",
            "properties": {"bot_id": {"type": "integer", "description": "Bot id from list_bots"}},
            "required": ["bot_id"],
        },
        "write": True,
        "handler": tool_start_bot,
    },
    "stop_bot": {
        "description": "Stop a bot (disable new execution). Open positions are not closed. Requires user confirmation.",
        "parameters": {
            "type": "object",
            "properties": {"bot_id": {"type": "integer", "description": "Bot id from list_bots"}},
            "required": ["bot_id"],
        },
        "write": True,
        "handler": tool_stop_bot,
    },
    "halt_bot": {
        "description": "Halt a bot with its kill switch (blocks all new execution until manually restarted). Open positions are not closed. Requires user confirmation.",
        "parameters": {
            "type": "object",
            "properties": {"bot_id": {"type": "integer", "description": "Bot id from list_bots"}},
            "required": ["bot_id"],
        },
        "write": True,
        "handler": tool_halt_bot,
    },
    "set_bot_autonomy_level": {
        "description": "Change a bot's position on the autonomy ladder: analysis-only (record signals, no trading), analysis-signal (advisory direction filter), semi-autonomous (ML-gated at half risk), guided-autonomous (fully ML-gated), or full-autonomous (power of attorney: the app keeps applying the latest approved decisions and validated signals while the EA executes inside hard limits). Rewrites the bot control file. Requires user confirmation.",
        "parameters": {
            "type": "object",
            "properties": {
                "bot_id": {"type": "integer", "description": "Bot id from list_bots"},
                "level": {"type": "string", "description": "One of analysis-only, analysis-signal, semi-autonomous, guided-autonomous, full-autonomous"},
            },
            "required": ["bot_id", "level"],
        },
        "write": True,
        "handler": tool_set_bot_autonomy_level,
    },
    "set_global_kill_switch": {
        "description": "Engage or clear the global kill switch that blocks execution for every bot. Requires user confirmation.",
        "parameters": {
            "type": "object",
            "properties": {"enabled": {"type": "boolean", "description": "true to engage, false to clear"}},
            "required": ["enabled"],
        },
        "write": True,
        "handler": tool_set_global_kill_switch,
    },
    "get_autonomous_status": {
        "description": "Get the autonomous trading system state: whether it is configured on, actively running, which bot and account it drives, EA connectivity, and validation eligibility.",
        "parameters": {"type": "object", "properties": {}},
        "write": False,
        "handler": lambda args: tool_get_autonomous_status(),
    },
    "start_autonomous_trading": {
        "description": "Switch the autonomous trading system ON. Once approved, the deterministic execution engine opens, manages, and closes trades on its own inside hard risk limits — no per-trade approval needed afterwards. This is the correct way to satisfy requests for hands-off or minimal-intervention trading. Requires one user confirmation to start. Blocked while the global kill switch is engaged unless clear_kill_switch is explicitly set.",
        "parameters": {
            "type": "object",
            "properties": {
                "bot_id": {"type": "integer", "description": "Optional bot id from list_bots; defaults to the configured autonomous bot"},
                "clear_kill_switch": {"type": "boolean", "description": "Set true only if the user explicitly asked to start even though the global kill switch is engaged"},
                "reason": {"type": "string", "description": "Short audit-trail reason"},
            },
        },
        "write": True,
        "handler": tool_start_autonomous_trading,
    },
    "pause_autonomous_trading": {
        "description": "Pause the autonomous trading system: new entries are blocked while protective management of existing positions continues. Requires user confirmation.",
        "parameters": {
            "type": "object",
            "properties": {
                "bot_id": {"type": "integer", "description": "Optional bot id; defaults to the configured autonomous bot"},
                "reason": {"type": "string", "description": "Short audit-trail reason"},
            },
        },
        "write": True,
        "handler": tool_pause_autonomous_trading,
    },
}


#--- MCP pass-through ---------------------------------------------------------


def account_for_mcp(account_id: int | None) -> tuple[dict | None, str]:
    if account_id:
        account = row("SELECT * FROM accounts WHERE id=?", (account_id,))
        if not account:
            return None, f"account {account_id} not found"
    else:
        account = row("SELECT * FROM accounts WHERE mcp_api_key_encrypted != '' ORDER BY id LIMIT 1")
        if not account:
            account = row("SELECT * FROM accounts ORDER BY id LIMIT 1")
    if not account:
        return None, "no account is configured yet"
    return account, ""


def mcp_client(account: dict) -> Mt5McpClient:
    if not account.get("mcp_api_key_encrypted"):
        raise Mt5McpError(
            f"account '{account['label']}' has no MCP API key. Add it in Accounts: in MetaTrader open "
            "Tools > Options > MCP, enable the internal server, generate a key, and save it on the account."
        )
    key = unprotect_text(account["mcp_api_key_encrypted"])
    return Mt5McpClient(account.get("mcp_url") or "http://127.0.0.1:22346/mcp", key, timeout=15)


def discover_mcp_tools(account: dict) -> list[dict]:
    """Return live tool schemas (name, description, inputSchema) from the terminal MCP."""
    cache_key = (account["id"], account.get("mcp_url", ""))
    cached = _mcp_schema_cache.get(cache_key)
    if cached and time.time() - cached[0] < MCP_CACHE_SECONDS:
        return cached[1]
    client = mcp_client(account)
    result = client.rpc("tools/list", {})
    tools = result.get("result", {}).get("tools", [])
    schemas = [
        {
            "name": tool.get("name", ""),
            "description": tool.get("description", ""),
            "inputSchema": tool.get("inputSchema", {"type": "object", "properties": {}}),
        }
        for tool in tools
        if tool.get("name")
    ]
    _mcp_schema_cache[cache_key] = (time.time(), schemas)
    return schemas


def build_mcp_toolset(account: dict) -> tuple[list[dict], dict]:
    """Build LLM tool definitions + dispatch entries for whitelisted terminal MCP tools.

    Returns (tool_definitions, dispatch) where dispatch maps the exposed name to
    {"write": bool, "mcp_name": str}. Empty when the terminal is unreachable.
    """
    try:
        schemas = discover_mcp_tools(account)
    except (Mt5McpError, RuntimeError):
        return [], {}
    definitions = []
    dispatch = {}
    for schema in schemas:
        name = schema["name"]
        if name in MCP_READ_TOOLS:
            write = False
        elif name in MCP_WRITE_TOOLS:
            write = True
        else:
            continue
        exposed = f"mt5_{name}"
        description = schema["description"] or f"MetaTrader 5 terminal tool {name}"
        if write:
            description = f"[REQUIRES USER CONFIRMATION — places/changes/closes real orders on the connected terminal account] {description}"
        else:
            description = f"[MetaTrader 5 terminal — live account data] {description}"
        definitions.append({"name": exposed, "description": description, "parameters": schema["inputSchema"]})
        dispatch[exposed] = {"write": write, "mcp_name": name}
    return definitions, dispatch


def execute_mcp_tool(account: dict, mcp_name: str, arguments: dict) -> dict:
    client = mcp_client(account)
    return client.call(mcp_name, **(arguments or {}))


def execute_builtin_tool(name: str, arguments: dict) -> dict:
    spec = BUILTIN_TOOLS.get(name)
    if not spec:
        return {"error": f"unknown tool '{name}'"}
    try:
        return {"result": spec["handler"](arguments or {})}
    except Exception as exc:  # tool errors are data for the model, not crashes
        return {"error": f"{type(exc).__name__}: {exc}"}


def clip_tool_result(result) -> str:
    return _clip(result)
