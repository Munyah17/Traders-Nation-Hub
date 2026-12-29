"""Direct trading intervention endpoints.

These endpoints proxy the MetaTrader 5 terminal MCP server for manual trade
operations: reading account/position/order state, quotes and chart history,
and placing, modifying, closing, or deleting orders.

Every write here is a user-initiated action from the Trading page — the
frontend requires an explicit confirmation step before calling them, which is
what makes the operation an explicit user request for that exact operation.

The exact MCP tool argument shapes are only knowable at runtime (the terminal
publishes them through tools/list), so calls are made with conventional
argument names and any mismatch is surfaced to the UI verbatim rather than
silently swallowed.
"""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..db import row
from ..services.chat_tools import account_for_mcp, mcp_client
from ..services.mt5_mcp import Mt5McpError

router = APIRouter(prefix="/api/trading", tags=["trading"])

ORDER_TYPES = {"buy", "sell", "buy_limit", "sell_limit", "buy_stop", "sell_stop"}

CHART_PERIOD_SECONDS = {
    "M1": 60,
    "M5": 300,
    "M15": 900,
    "M30": 1800,
    "H1": 3600,
    "H2": 7200,
    "H4": 14400,
    "H6": 21600,
    "H12": 43200,
    "D1": 86400,
    "W1": 604800,
    "MN1": 2592000,
}

LIST_KEYS = ("items", "symbols", "positions", "orders", "history", "candles", "bars", "rates", "data", "result", "rows")


def list_items(payload, *preferred_keys) -> list:
    """Find the first list inside the tolerant MCP response envelopes."""
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for key in (*preferred_keys, *LIST_KEYS):
        value = payload.get(key)
        if isinstance(value, list):
            return value
        if isinstance(value, dict):
            found = list_items(value, *preferred_keys)
            if found:
                return found
    return []


def first_present(item: dict, *keys):
    for key in keys:
        value = item.get(key)
        if value is not None:
            return value
    return None


def first_number(item: dict, *keys) -> float | None:
    value = first_present(item, *keys)
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def terminal_time(value: datetime) -> str:
    return value.replace(tzinfo=None).isoformat(timespec="seconds")


def tool_specs(client) -> dict:
    result = client.rpc("tools/list", {})
    return {
        tool.get("name", ""): tool
        for tool in result.get("result", {}).get("tools", [])
        if tool.get("name")
    }


def pick_tool_with_schema(client, candidates: list[str]) -> tuple[str | None, dict]:
    specs = tool_specs(client)
    for name in candidates:
        tool = specs.get(name)
        if tool:
            return name, tool.get("inputSchema") or tool.get("input_schema") or {}
    return None, {}


def arguments_for_schema(schema: dict, arguments: dict) -> dict | None:
    if not isinstance(schema, dict) or not schema:
        return dict(arguments)
    properties = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    required = set(schema.get("required") or [])
    if any(name not in arguments for name in required):
        return None
    if not properties:
        return dict(arguments)
    selected = {key: value for key, value in arguments.items() if key in properties}
    if any(name not in selected for name in required):
        return None
    if arguments and not selected:
        return None
    return selected


def call_with_variants(client, tool: str, schema: dict, variants: list[dict]) -> tuple[dict, dict]:
    """Call a runtime-discovered MCP read tool using the argument names it advertises."""
    errors = []
    attempted = False
    for variant in variants:
        arguments = arguments_for_schema(schema, variant)
        if arguments is None:
            continue
        attempted = True
        try:
            return call(client, tool, **arguments), arguments
        except HTTPException as exc:
            if exc.status_code != 502:
                raise
            errors.append(str(exc.detail))
    if not attempted:
        return call(client, tool, **variants[0]), variants[0]
    raise HTTPException(status_code=502, detail="; ".join(errors) or f"terminal rejected {tool}")


def normalize_symbol_row(item) -> dict:
    if isinstance(item, str):
        return {"symbol": item}
    if not isinstance(item, dict):
        return {}
    symbol = first_present(item, "symbol", "name", "ticker")
    bid = first_number(item, "bid", "bid_price", "current_bid")
    ask = first_number(item, "ask", "ask_price", "current_ask")
    last = first_number(item, "last", "price", "close")
    spread = first_number(item, "spread", "spread_price", "spread_points")
    if spread is None and bid is not None and ask is not None:
        spread = ask - bid
    return {
        "symbol": symbol,
        "description": first_present(item, "description", "desc", "path") or "",
        "category": first_present(item, "category", "group") or "",
        "bid": bid,
        "ask": ask,
        "last": last,
        "spread": spread,
        "digits": first_number(item, "digits", "price_digits"),
        "point": first_number(item, "point"),
        "update_time": first_present(item, "update_time", "time", "time_ms", "time_msc", "updated_at"),
    }


def normalize_candle(item) -> dict:
    if not isinstance(item, dict):
        return {}
    values = {
        "time": first_present(item, "time", "datetime", "date", "t"),
        "open": first_number(item, "open", "o"),
        "high": first_number(item, "high", "h"),
        "low": first_number(item, "low", "l"),
        "close": first_number(item, "close", "c"),
        "volume": first_number(item, "volume", "tick_volume", "tickVolume", "v"),
    }
    if values["open"] is None or values["high"] is None or values["low"] is None or values["close"] is None:
        return {}
    return values


def resolve_account(account_id: int | None) -> dict:
    account, error = account_for_mcp(account_id)
    if not account:
        raise HTTPException(status_code=404, detail=error or "account not found")
    return account


def connect(account_id: int | None):
    account = resolve_account(account_id)
    try:
        client = mcp_client(account)
    except Mt5McpError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return account, client


def call(client, tool: str, **arguments):
    try:
        result = client.call(tool, **arguments)
    except Mt5McpError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if isinstance(result, dict) and result.get("isError"):
        detail = result.get("error") or result.get("text") or result
        raise HTTPException(status_code=502, detail=f"terminal rejected {tool}: {detail}")
    return result


def discover(client) -> list[str]:
    try:
        return list(tool_specs(client).keys())
    except Mt5McpError:
        return []


def pick_tool(client, candidates: list[str]) -> str | None:
    available = set(discover(client))
    for name in candidates:
        if name in available:
            return name
    return None


class OrderIn(BaseModel):
    account_id: int | None = None
    symbol: str
    type: str
    volume: float
    price: float | None = None
    sl: float | None = None
    tp: float | None = None
    deviation: int = 20
    comment: str = "money-more manual"


class ModifyIn(BaseModel):
    account_id: int | None = None
    ticket: int
    sl: float | None = None
    tp: float | None = None


class TicketIn(BaseModel):
    account_id: int | None = None
    volume: float | None = None


class ChartOpenIn(BaseModel):
    account_id: int | None = None
    symbol: str
    timeframe: str = "H1"


@router.get("/status")
def trading_status(account_id: int | None = None) -> dict:
    """Cheap connectivity probe the page uses before rendering live data."""
    account = resolve_account(account_id)
    if not account.get("mcp_api_key_encrypted"):
        return {
            "connected": False,
            "reason": "no-key",
            "detail": "No MCP API key is saved on this account. In MetaTrader 5 open Tools > Options > MCP, enable the internal server, generate a key, and save it on the account.",
            "account": {"id": account["id"], "label": account["label"], "environment": account.get("environment")},
        }
    try:
        client = mcp_client(account)
        tools = discover(client)
    except Mt5McpError as exc:
        return {
            "connected": False,
            "reason": "unreachable",
            "detail": str(exc),
            "account": {"id": account["id"], "label": account["label"], "environment": account.get("environment")},
        }
    return {
        "connected": True,
        "tools": tools,
        "account": {"id": account["id"], "label": account["label"], "environment": account.get("environment"), "server": account.get("server"), "login": account.get("login")},
    }


@router.get("/overview")
def trading_overview(account_id: int | None = None) -> dict:
    account, client = connect(account_id)
    result = {"account_id": account["id"]}

    account_tool = pick_tool(client, ["get_trading_account_info", "terminal_get_account_info"])
    if account_tool:
        account_payload = call(client, account_tool)
        result["account_info"] = account_payload.get("account", account_payload) if isinstance(account_payload, dict) else account_payload

    positions = []
    orders = []
    positions_tool = pick_tool(client, ["get_trading_open_positions"])
    if positions_tool:
        open_payload = call(client, positions_tool)
        positions = list_items(open_payload, "positions")
        orders = list_items(open_payload, "orders")

    orders_tool = pick_tool(client, ["get_trading_open_orders", "get_trading_open_pending_orders", "get_trading_pending_orders"])
    if orders_tool:
        orders = list_items(call(client, orders_tool), "orders")

    result.update({"positions": positions, "orders": orders, "positions_tool": positions_tool, "orders_tool": orders_tool})
    return result


@router.get("/quotes")
def trading_quotes(account_id: int | None = None, limit: int = 500) -> dict:
    account, client = connect(account_id)
    limit = max(1, min(limit, 1000))
    tool, schema = pick_tool_with_schema(client, ["get_marketwatch_symbols"])
    if not tool:
        raise HTTPException(status_code=502, detail="terminal does not expose a marketwatch symbols tool")
    payload, arguments = call_with_variants(
        client,
        tool,
        schema,
        [
            {"include_hidden": False, "limit": limit, "visible_only": True},
            {"include_hidden": False, "limit": limit},
            {"limit": limit},
            {},
        ],
    )
    symbols = [
        row
        for row in (normalize_symbol_row(item) for item in list_items(payload, "symbols"))
        if row.get("symbol") and str(row.get("category") or "").lower() != "heartbeat"
    ][:limit]

    tick_tool, tick_schema = pick_tool_with_schema(client, ["get_chart_ticks_history"])
    missing_quotes = [row for row in symbols if row.get("bid") is None and row.get("ask") is None]
    if tick_tool and missing_quotes:
        end = datetime.now(timezone.utc) + timedelta(days=1)
        start = datetime.now(timezone.utc) - timedelta(minutes=30)
        for row in missing_quotes[:80]:
            symbol = row["symbol"]
            try:
                ticks, _ = call_with_variants(
                    client,
                    tick_tool,
                    tick_schema,
                    [
                        {"symbol": symbol, "datetime_from": terminal_time(start), "datetime_to": terminal_time(end), "limit": 1},
                        {"symbol": symbol, "datetime_from": terminal_time(start), "datetime_to": terminal_time(end)},
                        {"symbol": symbol, "count": 1},
                    ],
                )
            except HTTPException:
                continue
            history = list_items(ticks, "history", "ticks")
            if not history:
                continue
            tick = history[-1] if isinstance(history[-1], dict) else {}
            row["bid"] = first_number(tick, "bid", "bid_price") or row.get("bid")
            row["ask"] = first_number(tick, "ask", "ask_price") or row.get("ask")
            row["last"] = first_number(tick, "last", "price") or row.get("last")
            row["update_time"] = first_present(tick, "time_ms", "time", "time_msc", "datetime") or row.get("update_time")
            if row["bid"] is not None and row["ask"] is not None:
                row["spread"] = row["ask"] - row["bid"]

    return {
        "symbols": symbols,
        "count": len(symbols),
        "updated_at": utc_now_iso(),
        "tool": tool,
        "arguments": arguments,
    }


@router.get("/chart")
def trading_chart(symbol: str, timeframe: str = "H1", count: int = 120, account_id: int | None = None) -> dict:
    account, client = connect(account_id)
    period = timeframe.upper()
    if period not in CHART_PERIOD_SECONDS:
        raise HTTPException(status_code=422, detail=f"timeframe must be one of {sorted(CHART_PERIOD_SECONDS)}")
    count = max(10, min(count, 500))
    tool, schema = pick_tool_with_schema(client, ["get_chart_history", "get_rates", "get_candles", "mt5_candles"])
    if not tool:
        raise HTTPException(status_code=502, detail="terminal does not expose a chart history tool")

    now = datetime.now(timezone.utc)
    span_seconds = max(CHART_PERIOD_SECONDS[period] * count * 2.5, CHART_PERIOD_SECONDS[period] * count + 4 * 86400)
    datetime_from = terminal_time(now - timedelta(seconds=span_seconds))
    datetime_to = terminal_time(now + timedelta(days=1))
    payload, arguments = call_with_variants(
        client,
        tool,
        schema,
        [
            {"symbol": symbol, "period": period, "datetime_from": datetime_from, "datetime_to": datetime_to},
            {"symbol": symbol, "timeframe": period, "datetime_from": datetime_from, "datetime_to": datetime_to, "count": count},
            {"symbol": symbol, "timeframe": period, "count": count},
            {"symbol": symbol, "period": period, "count": count},
            {"symbol": symbol, "timeframe": period, "limit": count},
        ],
    )
    candles = [row for row in (normalize_candle(item) for item in list_items(payload, "history", "candles", "bars", "rates")) if row]
    return {
        "candles": candles[-count:],
        "count": len(candles[-count:]),
        "symbol": symbol,
        "timeframe": period,
        "tool": tool,
        "arguments": arguments,
    }


@router.post("/chart/open")
def open_terminal_chart(payload: ChartOpenIn) -> dict:
    account, client = connect(payload.account_id)
    period = payload.timeframe.upper()
    if period not in CHART_PERIOD_SECONDS:
        raise HTTPException(status_code=422, detail=f"timeframe must be one of {sorted(CHART_PERIOD_SECONDS)}")
    tool, schema = pick_tool_with_schema(client, ["chart_open", "open_chart"])
    if not tool:
        raise HTTPException(status_code=502, detail="terminal does not expose chart opening")
    result, arguments = call_with_variants(
        client,
        tool,
        schema,
        [
            {"symbol": payload.symbol, "period": period},
            {"symbol": payload.symbol, "timeframe": period},
        ],
    )
    return {"opened": True, "symbol": payload.symbol, "timeframe": period, "tool": tool, "arguments": arguments, "result": result}


@router.get("/history")
def trading_history(account_id: int | None = None) -> dict:
    account, client = connect(account_id)
    result = {}
    positions_tool = pick_tool(client, ["get_trading_history_positions"])
    if positions_tool:
        result["positions"] = call(client, positions_tool)
    orders_tool = pick_tool(client, ["get_trading_history_orders"])
    if orders_tool:
        result["orders"] = call(client, orders_tool)
    if not result:
        raise HTTPException(status_code=502, detail="terminal does not expose history tools")
    return result


@router.post("/order")
def place_order(payload: OrderIn) -> dict:
    if payload.type not in ORDER_TYPES:
        raise HTTPException(status_code=422, detail=f"type must be one of {sorted(ORDER_TYPES)}")
    if payload.volume <= 0:
        raise HTTPException(status_code=422, detail="volume must be positive")
    if payload.type not in ("buy", "sell") and not payload.price:
        raise HTTPException(status_code=422, detail="pending orders require a price")
    account, client = connect(payload.account_id)

    if payload.type in ("buy", "sell"):
        tool = pick_tool(client, ["trade_send_market_order"])
        if not tool:
            raise HTTPException(status_code=502, detail="terminal does not expose market order placement")
        arguments = {
            "symbol": payload.symbol,
            "direction": payload.type,
            "volume": payload.volume,
            "deviation": payload.deviation,
            "comment": payload.comment[:31],
        }
    else:
        tool = pick_tool(client, ["trade_send_pending_order"])
        if not tool:
            raise HTTPException(status_code=502, detail="terminal does not expose pending order placement")
        arguments = {
            "symbol": payload.symbol,
            "order_type": payload.type,
            "volume": payload.volume,
            "price": payload.price,
            "comment": payload.comment[:31],
        }
    if payload.sl:
        arguments["sl"] = payload.sl
    if payload.tp:
        arguments["tp"] = payload.tp
    result = call(client, tool, **arguments)
    return {"sent": True, "tool": tool, "arguments": {k: v for k, v in arguments.items()}, "result": result, "environment": account.get("environment")}


@router.post("/positions/{ticket}/close")
def close_position(ticket: int, payload: TicketIn) -> dict:
    account, client = connect(payload.account_id)
    tool = pick_tool(client, ["trade_close_single_position"])
    if not tool:
        raise HTTPException(status_code=502, detail="terminal does not expose position close")
    arguments = {"ticket": ticket}
    if payload.volume:
        arguments["volume"] = payload.volume
    result = call(client, tool, **arguments)
    return {"closed": True, "ticket": ticket, "result": result}


@router.post("/modify")
def modify_sl_tp(payload: ModifyIn) -> dict:
    if payload.sl is None and payload.tp is None:
        raise HTTPException(status_code=422, detail="provide at least one of sl or tp")
    account, client = connect(payload.account_id)
    tool = pick_tool(client, ["trade_modify_sl_tp"])
    if not tool:
        raise HTTPException(status_code=502, detail="terminal does not expose sl/tp modification")
    arguments = {"ticket": payload.ticket}
    if payload.sl is not None:
        arguments["sl"] = payload.sl
    if payload.tp is not None:
        arguments["tp"] = payload.tp
    result = call(client, tool, **arguments)
    return {"modified": True, "ticket": payload.ticket, "result": result}


@router.post("/orders/{ticket}/delete")
def delete_order(ticket: int, payload: TicketIn) -> dict:
    account, client = connect(payload.account_id)
    tool = pick_tool(client, ["trade_delete_order"])
    if not tool:
        raise HTTPException(status_code=502, detail="terminal does not expose pending order deletion")
    result = call(client, tool, ticket=ticket)
    return {"deleted": True, "ticket": ticket, "result": result}
