"""Trade analytics derived from the EA-reported trades file.

The EA writes MoneyMore_trades.json with the account's real positions and
deal history exactly as MetaTrader 5 records them. This module derives
round-trip trades, profit/loss aggregates, and the balance progression
from those deals. Nothing is simulated or interpolated.
"""

import json
import time
from pathlib import Path

import os

from ..config import DEFAULT_MT5_FILES

TRADES_FILE_NAME = "MoneyMore_trades.json"


def trades_file_path() -> Path:
    return Path(os.environ.get("MT5_FILES_ROOT", str(DEFAULT_MT5_FILES))) / TRADES_FILE_NAME


def read_trades_file(root: Path | None = None) -> dict:
    target = (root or trades_file_path())
    target = target / TRADES_FILE_NAME if target.is_dir() or not target.name.endswith(".json") else target
    if not target.is_file():
        return {
            "available": False,
            "path": str(target),
            "message": "No trades file yet. Attach the EA to a chart in MT5; it reports account positions and deal history within seconds.",
        }
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"available": False, "path": str(target), "message": f"trades file unreadable: {exc}"}
    age = time.time() - target.stat().st_mtime
    return {"available": True, "path": str(target), "age_seconds": round(age, 1), "fresh": age <= 120, **payload}


def deal_cashflow(deal: dict) -> float:
    return float(deal.get("profit") or 0) + float(deal.get("swap") or 0) + float(deal.get("commission") or 0)


def balance_progression(deals: list[dict], ending_balance: float | None = None) -> list[dict]:
    points = []
    cashflows = [deal_cashflow(deal) for deal in deals]
    running = float(ending_balance) - sum(cashflows) if ending_balance is not None else 0.0
    for deal, cashflow in zip(deals, cashflows):
        running += cashflow
        points.append({"time": deal.get("time", ""), "balance": round(running, 2)})
    return points


def build_round_trips(deals: list[dict]) -> list[dict]:
    trades_deals = [d for d in deals if d.get("type") in {"buy", "sell"} and d.get("position_id")]
    groups: dict[int, list[dict]] = {}
    for deal in trades_deals:
        groups.setdefault(int(deal["position_id"]), []).append(deal)
    trips = []
    for position_id, group in groups.items():
        entries = [d for d in group if d.get("entry") == "in"]
        exits = [d for d in group if d.get("entry") in {"out", "outby", "inout"}]
        if not entries:
            continue
        entry = entries[0]
        direction = entry.get("type", "")
        exit_deal = exits[-1] if exits else None
        volume_in = sum(float(d.get("volume") or 0) for d in entries)
        cashflow = sum(deal_cashflow(d) for d in group)
        trips.append({
            "position_id": position_id,
            "symbol": entry.get("symbol", ""),
            "direction": direction,
            "volume": round(volume_in, 2),
            "open_time": entry.get("time", ""),
            "open_price": entry.get("price"),
            "close_time": exit_deal.get("time", "") if exit_deal else "",
            "close_price": exit_deal.get("price") if exit_deal else None,
            "profit": round(cashflow, 2),
            "swap": round(sum(float(d.get("swap") or 0) for d in group), 2),
            "commission": round(sum(float(d.get("commission") or 0) for d in group), 2),
            "closed": exit_deal is not None,
            "magic": entry.get("magic", 0),
            "comment": entry.get("comment", ""),
        })
    trips.sort(key=lambda item: item["open_time"])
    return trips


def summarize(round_trips: list[dict]) -> dict:
    closed = [t for t in round_trips if t["closed"]]
    winners = [t for t in closed if t["profit"] > 0]
    losers = [t for t in closed if t["profit"] < 0]
    gross_profit = sum(t["profit"] for t in winners)
    gross_loss = sum(t["profit"] for t in losers)
    net = gross_profit + gross_loss
    by_symbol: dict[str, dict] = {}
    for trip in closed:
        bucket = by_symbol.setdefault(trip["symbol"] or "unknown", {"trades": 0, "profit": 0.0, "wins": 0})
        bucket["trades"] += 1
        bucket["profit"] = round(bucket["profit"] + trip["profit"], 2)
        if trip["profit"] > 0:
            bucket["wins"] += 1
    return {
        "closed_trades": len(closed),
        "open_round_trips": len(round_trips) - len(closed),
        "winners": len(winners),
        "losers": len(losers),
        "win_rate": round(len(winners) / len(closed) * 100, 1) if closed else None,
        "gross_profit": round(gross_profit, 2),
        "gross_loss": round(gross_loss, 2),
        "net_profit": round(net, 2),
        "profit_factor": round(gross_profit / abs(gross_loss), 2) if gross_loss else None,
        "best_trade": round(max((t["profit"] for t in closed), default=0.0), 2),
        "worst_trade": round(min((t["profit"] for t in closed), default=0.0), 2),
        "by_symbol": [{"symbol": symbol, **bucket} for symbol, bucket in sorted(by_symbol.items())],
    }


def trades_overview(root: Path | None = None) -> dict:
    report = read_trades_file(root)
    if not report.get("available"):
        return report
    deals = report.get("deals", [])
    round_trips = build_round_trips(deals)
    return {
        **report,
        "round_trips": round_trips,
        "balance_progression": balance_progression(deals, report.get("balance")),
        "analytics": summarize(round_trips),
    }
