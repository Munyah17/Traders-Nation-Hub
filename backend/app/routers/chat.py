from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..db import execute, row, rows
from ..services.ai_providers import resolve_provider_config
from ..services.chat_agent import (
    ChatAgentError,
    add_message,
    reject_stale_pending_actions,
    resolve_action,
    run_loop,
    visible_messages,
)
from ..services.chat_tools import account_for_mcp, discover_mcp_tools, MCP_READ_TOOLS, MCP_WRITE_TOOLS

router = APIRouter(prefix="/api/chat", tags=["chat"])


class SessionIn(BaseModel):
    title: str = "New chat"
    account_id: int | None = None


class MessageIn(BaseModel):
    content: str


class ResolveIn(BaseModel):
    approved: bool


def get_session_or_404(session_id: int) -> dict:
    session = row("SELECT * FROM chat_sessions WHERE id=?", (session_id,))
    if not session:
        raise HTTPException(status_code=404, detail="chat session not found")
    return session


def session_payload(session_id: int) -> dict:
    session = get_session_or_404(session_id)
    conversation = visible_messages(session_id)
    pending = rows("SELECT COUNT(*) AS count FROM chat_actions WHERE session_id=? AND status='pending'", (session_id,))
    return {
        "session": session,
        "messages": conversation["messages"],
        "orphan_actions": conversation["orphan_actions"],
        "pending_count": pending[0]["count"] if pending else 0,
    }


@router.get("/status")
def chat_status() -> dict:
    config = resolve_provider_config()
    accounts = rows("SELECT * FROM accounts ORDER BY id")
    mcp_accounts = []
    for account in accounts:
        if account.get("mcp_api_key_encrypted"):
            mcp_accounts.append({"id": account["id"], "label": account["label"], "environment": account["environment"]})
    terminal_tools = {"available": False, "read_tools": 0, "order_tools": 0, "error": ""}
    if mcp_accounts:
        account, _ = account_for_mcp(None)
        try:
            schemas = discover_mcp_tools(account)
            names = {schema["name"] for schema in schemas}
            terminal_tools = {
                "available": True,
                "read_tools": len(names & MCP_READ_TOOLS),
                "order_tools": len(names & MCP_WRITE_TOOLS),
                "error": "",
            }
        except Exception as exc:
            terminal_tools["error"] = str(exc)
    return {
        "provider_configured": config is not None,
        "provider": config.public() if config else None,
        "mcp_accounts": mcp_accounts,
        "terminal": terminal_tools,
    }


@router.get("/sessions")
def list_sessions() -> list[dict]:
    sessions = rows("SELECT * FROM chat_sessions ORDER BY updated_at DESC, id DESC LIMIT 50")
    for session in sessions:
        count = rows("SELECT COUNT(*) AS count FROM chat_messages WHERE session_id=? AND visible=1", (session["id"],))
        session["message_count"] = count[0]["count"] if count else 0
    return sessions


@router.post("/sessions", status_code=201)
def create_session(payload: SessionIn) -> dict:
    account_id = payload.account_id or None
    if account_id and not row("SELECT id FROM accounts WHERE id=?", (account_id,)):
        raise HTTPException(status_code=400, detail="account does not exist")
    session_id = execute(
        "INSERT INTO chat_sessions(title,account_id) VALUES(?,?)",
        ((payload.title or "New chat").strip()[:80] or "New chat", account_id),
    )
    return session_payload(session_id)


@router.get("/sessions/{session_id}")
def get_session(session_id: int) -> dict:
    return session_payload(session_id)


@router.delete("/sessions/{session_id}", status_code=204)
def delete_session(session_id: int) -> None:
    get_session_or_404(session_id)
    execute("DELETE FROM chat_sessions WHERE id=?", (session_id,))


@router.post("/sessions/{session_id}/messages")
def send_message(session_id: int, payload: MessageIn) -> dict:
    session = get_session_or_404(session_id)
    content = (payload.content or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="message content is empty")
    if len(content) > 8000:
        raise HTTPException(status_code=400, detail="message is too long (8000 characters max)")
    reject_stale_pending_actions(session_id)
    add_message(session_id, "user", content, visible=True)
    if session["title"] == "New chat":
        execute("UPDATE chat_sessions SET title=? WHERE id=?", (content[:60], session_id))
    execute("UPDATE chat_sessions SET updated_at=CURRENT_TIMESTAMP WHERE id=?", (session_id,))
    try:
        outcome = run_loop(session_id)
    except ChatAgentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    result = session_payload(session_id)
    result["outcome"] = outcome
    return result


@router.post("/actions/{action_id}/resolve")
def resolve_chat_action(action_id: int, payload: ResolveIn) -> dict:
    action = row("SELECT * FROM chat_actions WHERE id=?", (action_id,))
    if not action:
        raise HTTPException(status_code=404, detail="action not found")
    try:
        resolution = resolve_action(action_id, bool(payload.approved))
    except ChatAgentError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    result = session_payload(action["session_id"])
    result["resolution"] = {
        "action_id": action_id,
        "approved": resolution["approved"],
        "result": resolution["result"],
        "continuation_status": resolution["continuation"].get("status"),
    }
    return result
