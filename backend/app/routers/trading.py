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

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..db import row
from ..services.chat_tools import account_for_mcp, mcp_client
from ..services.mt5_mcp import Mt5McpError

router = APIRouter(prefix="/api/trading", tags=["trading"])

ORDER_TYPES = {"buy", "sell", "buy_limit", "sell_limit", "buy_stop", "sell_stop"}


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
        return client.tools()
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
        result["account_info"] = call(client, account_tool)

    positions_tool = pick_tool(client, ["get_trading_open_positions"])
    if positions_tool:
        result["positions"] = call(client, positions_tool)

    orders_tool = pick_tool(client, ["get_trading_open_orders", "get_trading_open_pending_orders", "get_trading_pending_orders"])
    if orders_tool:
        result["orders"] = call(client, orders_tool)
        result["orders_tool"] = orders_tool
    else:
        result["orders"] = None
        result["orders_tool"] = None

    result["positions_tool"] = positions_tool
    return result


@router.get("/quotes")
def trading_quotes(account_id: int | None = None) -> dict:
    account, client = connect(account_id)
    tool = pick_tool(client, ["get_marketwatch_symbols"])
    if not tool:
        raise HTTPException(status_code=502, detail="terminal does not expose a marketwatch symbols tool")
    return {"symbols": call(client, tool)}


@router.get("/chart")
def trading_chart(symbol: str, timeframe: str = "H1", count: int = 120, account_id: int | None = None) -> dict:
    account, client = connect(account_id)
    tool = pick_tool(client, ["get_chart_history"])
    if not tool:
        raise HTTPException(status_code=502, detail="terminal does not expose a chart history tool")
    count = max(10, min(count, 500))
    return {"candles": call(client, tool, symbol=symbol, timeframe=timeframe, count=count), "symbol": symbol, "timeframe": timeframe}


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
