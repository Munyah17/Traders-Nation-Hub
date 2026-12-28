"""Parser for MetaTrader 5 Strategy Tester HTML reports stored in tester_runs/.

Reports are UTF-16 HTML with a settings block, a label/value results grid,
a balance graph image, and a deals table. This module extracts verified
facts from the files as-produced by the terminal; nothing is interpolated
or fabricated.
"""

import re
from html.parser import HTMLParser
from pathlib import Path

from ..config import PROJECT_ROOT

TESTER_RUNS_ROOT = PROJECT_ROOT / "tester_runs"

METRIC_LABELS = {
    "History Quality": "history_quality",
    "Bars": "bars",
    "Ticks": "ticks",
    "Symbols": "symbols",
    "Total Net Profit": "net_profit",
    "Gross Profit": "gross_profit",
    "Gross Loss": "gross_loss",
    "Profit Factor": "profit_factor",
    "Expected Payoff": "expected_payoff",
    "Recovery Factor": "recovery_factor",
    "Sharpe Ratio": "sharpe_ratio",
    "Margin Level": "margin_level",
    "Z-Score": "z_score",
    "AHPR": "ahpr",
    "GHPR": "ghpr",
    "LR Correlation": "lr_correlation",
    "LR Standard Error": "lr_standard_error",
    "OnTester result": "ontester_result",
    "Balance Drawdown Absolute": "dd_absolute",
    "Balance Drawdown Maximal": "dd_maximal",
    "Balance Drawdown Relative": "dd_relative",
    "Equity Drawdown Absolute": "equity_dd_absolute",
    "Equity Drawdown Maximal": "equity_dd_maximal",
    "Equity Drawdown Relative": "equity_dd_relative",
    "Total Trades": "total_trades",
    "Total Deals": "total_deals",
    "Short Trades (won %)": "short_trades",
    "Long Trades (won %)": "long_trades",
    "Profit Trades (% of total)": "profit_trades",
    "Loss Trades (% of total)": "loss_trades",
    "Largest profit trade": "largest_profit_trade",
    "Largest loss trade": "largest_loss_trade",
    "Average profit trade": "avg_profit_trade",
    "Average loss trade": "avg_loss_trade",
    "Maximum consecutive wins ($)": "max_consecutive_wins",
    "Maximum consecutive losses ($)": "max_consecutive_losses",
    "Maximal consecutive profit (count)": "max_consecutive_profit",
    "Maximal consecutive loss (count)": "max_consecutive_loss",
    "Average consecutive wins": "avg_consecutive_wins",
    "Average consecutive losses": "avg_consecutive_losses",
    "Correlation (Profits,MFE)": "correlation_profits_mfe",
    "Correlation (Profits,MAE)": "correlation_profits_mae",
    "Correlation (MFE,MAE)": "correlation_mfe_mae",
    "Minimal position holding time": "min_holding_time",
    "Maximal position holding time": "max_holding_time",
    "Average position holding time": "avg_holding_time",
}

SETTING_LABELS = {
    "Expert": "expert",
    "Symbol": "symbol",
    "Period": "period",
    "Model": "model",
    "Company": "company",
    "Currency": "currency",
    "Initial Deposit": "initial_deposit",
    "Leverage": "leverage",
    "Quality": "modeling_quality",
    "Bars in test": "bars_in_test",
    "Ticks in test": "ticks_in_test",
}

ORDER_COLUMNS = ["open_time", "order", "symbol", "type", "volume", "price", "sl", "tp", "time", "state", "comment"]
DEAL_COLUMNS = ["time", "deal", "symbol", "type", "direction", "volume", "price", "order", "commission", "swap", "profit", "balance", "comment"]


class TableParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self._row = None
        self._cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = ""

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            self._row.append(self._cell.strip())
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell += data


def clean_number(raw: str) -> float | None:
    text = raw.replace("\xa0", "").replace(" ", "").replace("%", "")
    match = re.search(r"-?\d[\d]*\.?\d*", text)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def parse_report(path: Path) -> dict:
    text = path.read_bytes().decode("utf-16", errors="ignore")
    parser = TableParser()
    parser.feed(text)
    rows = parser.rows

    settings = {}
    metrics = {}
    inputs = {}
    orders = []
    deals = []
    in_inputs = False
    in_orders = False
    in_deals = False
    deal_columns = DEAL_COLUMNS

    for cells in rows:
        if in_inputs:
            if cells and cells[0].strip():
                in_inputs = False
            else:
                assignment = cells[1].strip() if len(cells) > 1 else ""
                if "=" in assignment:
                    key, value = assignment.split("=", 1)
                    if key.startswith("Inp"):
                        inputs[key] = value
                continue

        if len(cells) >= 2 and cells[0] == "Inputs:":
            in_inputs = True
            continue

        if cells and cells[0] == "Orders":
            in_orders = True
            continue

        if in_orders:
            if cells and cells[0] == "Deals":
                in_orders = False
                continue
            if len(cells) >= 2 and cells[0] == "Open Time" and cells[1] == "Order":
                continue
            if len(cells) >= len(ORDER_COLUMNS) and cells[1].strip().isdigit():
                order = {}
                for index, column in enumerate(ORDER_COLUMNS):
                    order[column] = cells[index] if index < len(cells) else ""
                for numeric in ("price", "sl", "tp"):
                    order[numeric] = clean_number(order[numeric]) or 0.0
                order["order"] = int(cells[1])
                orders.append(order)
            continue

        if in_deals:
            if len(cells) >= len(deal_columns) and cells[1].strip().isdigit():
                deal = {}
                for index, column in enumerate(deal_columns):
                    deal[column] = cells[index] if index < len(cells) else ""
                for numeric in ("volume", "price", "commission", "swap", "profit", "balance"):
                    deal[numeric] = clean_number(deal[numeric]) or 0.0
                deal["deal"] = int(cells[1])
                deals.append(deal)
            elif cells and cells[0] == "":
                in_deals = False
            continue
        if len(cells) >= 2 and cells[0] == "Time" and cells[1] == "Deal":
            in_deals = True
            deal_columns = [cell.lower() for cell in cells]
            continue
        index = 0
        while index < len(cells):
            if not cells[index].strip().endswith(":"):
                index += 1
                continue
            label = cells[index].rstrip(":").strip()
            value = cells[index + 1].strip() if index + 1 < len(cells) else ""
            if label in SETTING_LABELS and value:
                if SETTING_LABELS[label] not in settings:
                    settings[SETTING_LABELS[label]] = value
                index += 2
            elif label in METRIC_LABELS and value:
                if METRIC_LABELS[label] not in metrics:
                    metrics[METRIC_LABELS[label]] = value
                index += 2
            else:
                index += 1

    period_raw = settings.get("period", "")
    period_match = re.match(r"(\w+)\s*\((\d{4}\.\d{2}\.\d{2})\s*-\s*(\d{4}\.\d{2}\.\d{2})\)", period_raw)
    timeframe = period_match.group(1) if period_match else period_raw
    numeric_metrics = {key: clean_number(value) for key, value in metrics.items()}
    win_rate = None
    profit_trades_raw = metrics.get("profit_trades", "")
    pct = re.search(r"\((\d+\.?\d*)%\)", profit_trades_raw)
    if pct:
        win_rate = float(pct.group(1))

    return {
        "settings": settings,
        "inputs": inputs,
        "symbol": settings.get("symbol", ""),
        "timeframe": timeframe,
        "date_from": period_match.group(2) if period_match else "",
        "date_to": period_match.group(3) if period_match else "",
        "metrics": metrics,
        "numeric": numeric_metrics,
        "win_rate": win_rate,
        "orders": orders,
        "order_count": len(orders),
        "deals": deals,
        "deal_count": len(deals),
    }


def reports_root() -> Path:
    return TESTER_RUNS_ROOT


def resolve_report_path(rel_path: str) -> Path | None:
    root = reports_root().resolve()
    candidate = (root / rel_path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


_parse_cache: dict[str, tuple[float, dict]] = {}


def parse_report_cached(htm: Path) -> dict:
    key = str(htm)
    mtime = htm.stat().st_mtime
    cached = _parse_cache.get(key)
    if cached and cached[0] == mtime:
        return cached[1]
    parsed = parse_report(htm)
    _parse_cache[key] = (mtime, parsed)
    return parsed


def scan_reports() -> list[dict]:
    root = reports_root()
    if not root.is_dir():
        return []
    reports = []
    for htm in sorted(root.rglob("*.htm")):
        rel_dir = htm.parent.relative_to(root).as_posix()
        report_id = rel_dir if rel_dir != "." else htm.stem
        try:
            parsed = parse_report_cached(htm)
        except (OSError, ValueError):
            continue
        if not parsed["settings"].get("expert"):
            continue
        reports.append({
            "id": report_id,
            "report_file": htm.name,
            "modified_at": htm.stat().st_mtime,
            "symbol": parsed["symbol"],
            "timeframe": parsed["timeframe"],
            "date_from": parsed["date_from"],
            "date_to": parsed["date_to"],
            "net_profit": parsed["numeric"].get("net_profit"),
            "gross_profit": parsed["numeric"].get("gross_profit"),
            "gross_loss": parsed["numeric"].get("gross_loss"),
            "profit_factor": parsed["numeric"].get("profit_factor"),
            "expected_payoff": parsed["numeric"].get("expected_payoff"),
            "sharpe_ratio": parsed["numeric"].get("sharpe_ratio"),
            "recovery_factor": parsed["numeric"].get("recovery_factor"),
            "dd_maximal_raw": parsed["metrics"].get("dd_maximal", ""),
            "largest_loss_trade": parsed["numeric"].get("largest_loss_trade"),
            "avg_loss_trade": parsed["numeric"].get("avg_loss_trade"),
            "initial_deposit": clean_number(parsed["settings"].get("initial_deposit", "")),
            "risk_percent": clean_number(parsed["inputs"].get("InpRiskPercent", "")),
            "strategy_mode": parsed["inputs"].get("InpStrategyMode", ""),
            "scalp_flatten_minutes": clean_number(parsed["inputs"].get("InpScalpFlattenBeforeEndMinutes", "")),
            "total_trades": parsed["numeric"].get("total_trades"),
            "total_deals": parsed["numeric"].get("total_deals"),
            "profit_trade_count": parsed["numeric"].get("profit_trades"),
            "loss_trade_count": parsed["numeric"].get("loss_trades"),
            "win_rate": parsed["win_rate"],
            "deal_count": parsed["deal_count"],
        })
    return reports


def report_detail(report_id: str) -> dict | None:
    directory = resolve_report_path(report_id)
    if directory is None or not directory.is_dir():
        return None
    reports = list(directory.glob("*.htm"))
    if not reports:
        return None
    htm = reports[0]
    parsed = parse_report_cached(htm)
    images = sorted(image.name for image in directory.glob("*.png"))
    logs = sorted(log.name for log in directory.glob("*_ealog.txt"))
    return {
        "id": report_id,
        "report_file": htm.name,
        "modified_at": htm.stat().st_mtime,
        "images": images,
        "logs": logs,
        **parsed,
    }


def report_file(report_id: str, filename: str) -> Path | None:
    directory = resolve_report_path(report_id)
    if directory is None or not directory.is_dir():
        return None
    candidate = (directory / filename).resolve()
    try:
        candidate.relative_to(directory.resolve())
    except ValueError:
        return None
    if not candidate.is_file() or candidate.suffix.lower() not in {".png", ".txt"}:
        return None
    return candidate
