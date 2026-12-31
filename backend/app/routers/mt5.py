from pathlib import Path

from fastapi import APIRouter, HTTPException

from ..config import DEFAULT_MT5_MQL5_ROOT
from ..db import row
from ..services import mt5_link
from ..services.chat_tools import account_for_mcp
from ..services.control_plane import file_state, read_status_file
from ..services.mt5_mcp import Mt5McpError

router = APIRouter(prefix="/api/mt5", tags=["mt5"])


def _account_or_default(account_id: int | None) -> dict | None:
    if account_id is not None:
        return row("SELECT * FROM accounts WHERE id=?", (account_id,))
    account, _ = account_for_mcp(None)
    return account


@router.get("/status")
def mt5_status() -> dict:
    root = DEFAULT_MT5_MQL5_ROOT
    return {
        "mql5_root": str(root),
        "mql5_root_exists": root.is_dir(),
        "metaeditor_exists": Path(r"C:\Program Files\MetaTrader 5\MetaEditor64.exe").is_file(),
        "terminal_exists": Path(r"C:\Program Files\MetaTrader 5\terminal64.exe").is_file(),
        "files": file_state(),
    }


@router.get("/ea-status")
def ea_status() -> dict:
    return read_status_file()


@router.get("/link/fingerprint")
def link_fingerprint(account_id: int | None = None) -> dict:
    account = _account_or_default(account_id)
    return {
        "environment": mt5_link.local_fingerprint(),
        "account": mt5_link.account_fingerprint(account) if account else None,
        "server_timezone": mt5_link.server_timezone_model(),
        "generated_at": mt5_link.utc_now_iso(),
    }


@router.get("/link/checklist")
def link_checklist(account_id: int | None = None) -> dict:
    account = _account_or_default(account_id)
    return mt5_link.build_checklist(account)


@router.get("/link/reconcile")
def link_reconcile(account_id: int | None = None) -> dict:
    account = _account_or_default(account_id)
    return mt5_link.reconcile(account)


@router.get("/link/timeframes")
def link_timeframes() -> dict:
    return mt5_link.execution_timeframes()


@router.get("/link/symbols")
def link_symbols(symbols: str = "") -> dict:
    requested = [part for part in (symbols or "").split(",") if part.strip()]
    return mt5_link.describe_symbols(requested)


@router.get("/link/contracts")
def link_contracts(account_id: int | None = None) -> dict:
    account = _account_or_default(account_id)
    if not account:
        return {"contracts": [], "account_id": None}
    return {"contracts": mt5_link.contracts(account["id"]), "account_id": account["id"]}


@router.post("/link/contracts/refresh")
def link_contracts_refresh(account_id: int | None = None) -> dict:
    account = _account_or_default(account_id)
    if not account:
        raise HTTPException(status_code=404, detail="no account configured")
    try:
        return mt5_link.refresh_contracts(account)
    except (Mt5McpError, RuntimeError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/link/magic/next")
def link_magic_next() -> dict:
    return mt5_link.next_magic()
