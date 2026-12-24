import subprocess
from pathlib import Path

from fastapi import APIRouter, HTTPException

from ..db import execute, row, rows
from ..schemas import AccountIn, AccountPatch
from ..security import protect_text, unprotect_text
from ..services.mt5_mcp import Mt5McpClient, Mt5McpError

router = APIRouter(prefix="/api/accounts", tags=["accounts"])
DEFAULT_TERMINAL = r"C:\Program Files\MetaTrader 5\terminal64.exe"


def public_account(account: dict) -> dict:
    result = dict(account)
    result["has_mcp_api_key"] = bool(result.pop("mcp_api_key_encrypted", ""))
    result["has_password"] = bool(result.pop("password_encrypted", ""))
    return result


def get_account_or_404(account_id: int) -> dict:
    account = row("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not account:
        raise HTTPException(status_code=404, detail="account not found")
    return account


@router.get("")
def list_accounts() -> list[dict]:
    return [public_account(item) for item in rows("SELECT * FROM accounts ORDER BY id")]


@router.post("", status_code=201)
def create_account(payload: AccountIn) -> dict:
    try:
        key = protect_text(payload.mcp_api_key)
        password = protect_text(payload.password)
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    account_id = execute(
        """
        INSERT INTO accounts(label,login,server,environment,broker_type,terminal_label,terminal_path,data_path,
                             mcp_url,mcp_api_key_encrypted,password_encrypted,autostart,notes)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            payload.label, payload.login, payload.server, payload.environment, payload.broker_type,
            payload.terminal_label, payload.terminal_path, payload.data_path, payload.mcp_url,
            key, password, int(payload.autostart), payload.notes,
        ),
    )
    return public_account(get_account_or_404(account_id))


@router.get("/{account_id}")
def get_account(account_id: int) -> dict:
    return public_account(get_account_or_404(account_id))


@router.patch("/{account_id}")
def patch_account(account_id: int, payload: AccountPatch) -> dict:
    get_account_or_404(account_id)
    changes = payload.model_dump(exclude_unset=True)
    assignments = []
    values = []
    mapping = {
        "label": "label", "login": "login", "server": "server", "environment": "environment",
        "broker_type": "broker_type", "terminal_label": "terminal_label", "terminal_path": "terminal_path",
        "data_path": "data_path", "mcp_url": "mcp_url", "status": "status", "notes": "notes",
    }
    for field, column in mapping.items():
        if field in changes:
            assignments.append(f"{column}=?")
            values.append(changes[field])
    if "autostart" in changes:
        assignments.append("autostart=?")
        values.append(int(bool(changes["autostart"])))
    try:
        if changes.get("mcp_api_key"):
            assignments.append("mcp_api_key_encrypted=?")
            values.append(protect_text(changes["mcp_api_key"]))
        if changes.get("password"):
            assignments.append("password_encrypted=?")
            values.append(protect_text(changes["password"]))
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    if assignments:
        assignments.append("updated_at=CURRENT_TIMESTAMP")
        execute(f"UPDATE accounts SET {', '.join(assignments)} WHERE id=?", (*values, account_id))
    return public_account(get_account_or_404(account_id))


@router.delete("/{account_id}", status_code=204)
def delete_account(account_id: int) -> None:
    get_account_or_404(account_id)
    execute("DELETE FROM accounts WHERE id=?", (account_id,))


@router.post("/{account_id}/test-mcp")
def test_mcp(account_id: int) -> dict:
    account = get_account_or_404(account_id)
    if not account["mcp_api_key_encrypted"]:
        raise HTTPException(status_code=400, detail="MCP API key is not configured for this account")
    try:
        api_key = unprotect_text(account["mcp_api_key_encrypted"])
        client = Mt5McpClient(account["mcp_url"], api_key)
        tools = client.tools()
        workspace = client.call("get_workspace_info")
    except (RuntimeError, Mt5McpError) as exc:
        execute("UPDATE accounts SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", ("mcp-error", account_id))
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    execute("UPDATE accounts SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", ("mcp-connected", account_id))
    return {"connected": True, "tool_count": len(tools), "tools_preview": tools[:12], "workspace": workspace}


@router.post("/{account_id}/launch-terminal")
def launch_terminal(account_id: int) -> dict:
    account = get_account_or_404(account_id)
    terminal = Path(account["terminal_path"] or DEFAULT_TERMINAL)
    if not terminal.is_file():
        raise HTTPException(status_code=400, detail=f"terminal not found: {terminal}")
    args = [str(terminal), f"/login:{account['login']}"]
    try:
        process = subprocess.Popen(args)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    execute(
        "INSERT INTO risk_events(account_id,event_type,severity,message,payload) VALUES(?,?,?,?,?)",
        (account_id, "terminal-launch", "info", "Terminal launch requested", f"{{\"pid\":{process.pid}}}"),
    )
    return {
        "launched": True,
        "pid": process.pid,
        "note": "The command line can select an account number but cannot safely supply a password. Save the password in the terminal once, or use the official Python integration after installing a compatible Python runtime.",
    }
