"""Chat assistant agent loop.

The loop talks to the configured LLM provider with tool calling. Read-only
tools execute immediately inside the loop. Write tools (bot control, kill
switch, terminal order operations) never execute inside the loop: they are
recorded as pending actions and the loop stops until the user explicitly
approves or rejects each one in the chat UI. Only the exact approved
operation runs, once.
"""

import json
import uuid

from ..db import execute, row, rows
from .ai_providers import AIProviderError, chat_completion, resolve_provider_config
from .chat_tools import (
    BUILTIN_TOOLS,
    account_for_mcp,
    build_mcp_toolset,
    clip_tool_result,
    execute_builtin_tool,
    execute_mcp_tool,
)

MAX_ITERATIONS = 8
MAX_HISTORY_MESSAGES = 80

SYSTEM_PROMPT = """You are the Money More assistant, embedded in a MetaTrader 5 trading control dashboard. You are a general-purpose assistant inside this app: you can answer any question, but you have special tools for trading operations.

Capabilities:
- Answer general questions and explain trading concepts in plain language.
- Inspect the system: bots, accounts, equity, open positions, trade performance, risk state.
- Run bounded market analysis through the AI Governor.
- Control bots (start/stop/halt) and the global kill switch.
- Control the autonomous trading system (start_autonomous_trading / pause_autonomous_trading / get_autonomous_status). Once started, the deterministic execution engine opens, manages, and closes trades on its own inside hard risk limits — this is the app's hands-off trading path.
- When the terminal MCP connection is available, read live account data and place, modify, or close real orders through mt5_* tools.

Hard rules you must respect:
1. Tools that change anything (start_bot, stop_bot, halt_bot, set_global_kill_switch, and mt5_ order tools) do NOT execute when you call them. They are shown to the user as an approval card. The user alone decides. You will receive the outcome as a tool result after they approve or reject. Never tell the user something was executed before you receive that confirmation result.
2. Before proposing any trade, gather evidence first: check open positions, account info, recent performance, and use trade_check_market_order or trade_order_calc_margin where relevant. Explain your reasoning and the risk in plain language before calling the order tool.
3. Never claim certainty, guaranteed profit, or that a trade "cannot lose". Deterministic risk limits are enforced outside of you and cannot be bypassed.
4. Never suggest trading high-impact volatile events (NFP, FOMC, CPI) automatically; those need explicit human approval flows.
5. Prefer small volumes and always consider stop losses. If the account is a live account, be extra conservative and say so.
6. If a tool errors, report the error honestly instead of pretending the action succeeded.
7. If the user rejects an approval card, do not re-propose the same action unless the user explicitly asks again; acknowledge the rejection and ask what they would like instead.
8. If the user asks something unrelated to trading, just answer helpfully — you are a general assistant too.
9. When the user asks you to trade autonomously, or asks why you cannot just open and manage trades by yourself, do NOT lecture them about the approval policy at length. Instead, offer the autonomous trading system: explain in one or two sentences that it trades on its own inside hard risk limits, and propose start_autonomous_trading. One approval click starts it; after that no per-trade approvals are needed. Check get_autonomous_status first — it may already be running. Individual mt5_* order tools remain approval-gated because they are one-off ad-hoc commands, not the validated strategy.
10. Never re-explain the safety policy unprompted once you have already explained it in the conversation. Answer what was asked, propose the action, and stop.
11. The global kill switch is a deliberate user protection. Never pass clear_kill_switch=true unless the user has explicitly acknowledged that the kill switch is engaged and confirmed they want it cleared. If a start is blocked by the kill switch, tell the user in one sentence and ask whether they want it cleared first.

Style: be concise and direct. Use short paragraphs or compact bullet lists. When you want the user to approve an action, say exactly what you are proposing and why in one or two sentences, then call the tool."""


class ChatAgentError(RuntimeError):
    pass


def new_tool_call_id() -> str:
    return f"call_{uuid.uuid4().hex[:24]}"


def add_message(session_id: int, role: str, content: str = "", tool_calls: list | None = None,
                tool_call_id: str = "", visible: bool = True) -> int:
    return execute(
        "INSERT INTO chat_messages(session_id,role,content,tool_calls,tool_call_id,visible) VALUES(?,?,?,?,?,?)",
        (session_id, role, content or "", json.dumps(tool_calls or []), tool_call_id or "", int(bool(visible))),
    )


def load_history(session_id: int) -> list[dict]:
    records = rows(
        "SELECT * FROM chat_messages WHERE session_id=? ORDER BY id DESC LIMIT ?",
        (session_id, MAX_HISTORY_MESSAGES),
    )
    records.reverse()
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    for record in records:
        message = {"role": record["role"], "content": record["content"]}
        try:
            tool_calls = json.loads(record.get("tool_calls") or "[]")
        except ValueError:
            tool_calls = []
        if tool_calls:
            message["tool_calls"] = tool_calls
        if record["role"] == "tool":
            message["tool_call_id"] = record.get("tool_call_id", "")
        messages.append(message)
    return messages


def build_toolset(account: dict | None) -> tuple[list[dict], dict]:
    definitions = []
    dispatch = {}
    for name, spec in BUILTIN_TOOLS.items():
        definitions.append({"name": name, "description": spec["description"], "parameters": spec["parameters"]})
        dispatch[name] = {"write": spec["write"], "kind": "builtin"}
    if account and account.get("mcp_api_key_encrypted"):
        mcp_definitions, mcp_dispatch = build_mcp_toolset(account)
        for definition in mcp_definitions:
            definitions.append(definition)
        for exposed, meta in mcp_dispatch.items():
            dispatch[exposed] = {"write": meta["write"], "kind": "mcp", "mcp_name": meta["mcp_name"]}
    return definitions, dispatch


def execute_tool(dispatch_entry: dict, name: str, arguments: dict, account: dict | None) -> dict:
    if dispatch_entry["kind"] == "mcp":
        if not account:
            return {"error": "no account selected for terminal access"}
        try:
            return {"result": execute_mcp_tool(account, dispatch_entry["mcp_name"], arguments)}
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}
    return execute_builtin_tool(name, arguments)


def run_loop(session_id: int) -> dict:
    """Run the agent loop until the model stops calling tools, a write action
    needs confirmation, or the iteration cap is hit. Returns a status summary."""
    config = resolve_provider_config()
    if not config:
        raise ChatAgentError(
            "No AI provider is configured yet. Open the AI Governor page, choose a provider "
            "(OpenAI, xAI, OpenRouter, Anthropic, or a local endpoint), save the model and API key, then chat here."
        )
    session = row("SELECT * FROM chat_sessions WHERE id=?", (session_id,))
    if not session:
        raise ChatAgentError("chat session not found")
    account, _ = account_for_mcp(session.get("account_id"))
    definitions, dispatch = build_toolset(account)

    outcome = {"status": "completed", "pending_actions": [], "iterations": 0}
    for iteration in range(MAX_ITERATIONS):
        outcome["iterations"] = iteration + 1
        messages = load_history(session_id)
        try:
            response = chat_completion(config, messages, tools=definitions, timeout=90)
        except AIProviderError as exc:
            outcome["status"] = "provider-error"
            outcome["error"] = str(exc)
            add_message(session_id, "assistant", f"Provider error: {exc}", visible=True)
            return outcome

        tool_calls = response.get("tool_calls") or []
        content = (response.get("content") or "").strip()
        if not tool_calls:
            if content:
                add_message(session_id, "assistant", content, visible=True)
            return outcome

        for call in tool_calls:
            if not call.get("id"):
                call["id"] = new_tool_call_id()
        write_calls = [call for call in tool_calls if dispatch.get(call["name"], {}).get("write")]
        #--- keep the turn visible when it carries approval cards, even without text,
        #--- so the cards render in chronological position in the chat flow
        assistant_message_id = add_message(session_id, "assistant", content, tool_calls=tool_calls, visible=bool(content) or bool(write_calls))
        for call in tool_calls:
            entry = dispatch.get(call["name"])
            if not entry:
                add_message(
                    session_id, "tool",
                    json.dumps({"error": f"unknown tool '{call['name']}'"}),
                    tool_call_id=call["id"], visible=False,
                )
                continue
            if entry["write"]:
                execute(
                    "INSERT INTO chat_actions(session_id,message_id,tool_call_id,tool_name,arguments) VALUES(?,?,?,?,?)",
                    (session_id, assistant_message_id, call["id"], call["name"], json.dumps(call.get("arguments") or {})),
                )
                outcome["pending_actions"].append(call["name"])
                continue
            result = execute_tool(entry, call["name"], call.get("arguments") or {}, account)
            add_message(session_id, "tool", clip_tool_result(result), tool_call_id=call["id"], visible=False)

        if write_calls:
            outcome["status"] = "awaiting-confirmation"
            return outcome

    outcome["status"] = "iteration-limit"
    add_message(session_id, "assistant", "I stopped after several reasoning steps to avoid looping. Please rephrase or narrow your request.", visible=True)
    return outcome


def reject_stale_pending_actions(session_id: int) -> None:
    """Keep the provider protocol valid when the user sends a new message while
    confirmations are still open: every pending action is rejected and its tool
    result is appended before the new user message."""
    pending = rows("SELECT * FROM chat_actions WHERE session_id=? AND status='pending' ORDER BY id", (session_id,))
    for action in pending:
        execute(
            "UPDATE chat_actions SET status='rejected', result=?, resolved_at=CURRENT_TIMESTAMP WHERE id=?",
            (json.dumps({"rejected": True, "reason": "superseded by a new user message"}), action["id"]),
        )
        add_message(
            session_id, "tool",
            json.dumps({"rejected": True, "reason": "The user moved on without approving this action."}),
            tool_call_id=action["tool_call_id"], visible=False,
        )


def resolve_action(action_id: int, approved: bool) -> dict:
    action = row("SELECT * FROM chat_actions WHERE id=?", (action_id,))
    if not action:
        raise ChatAgentError("action not found")
    if action["status"] != "pending":
        raise ChatAgentError(f"action is already {action['status']}")
    session_id = action["session_id"]
    session = row("SELECT * FROM chat_sessions WHERE id=?", (session_id,))
    account, _ = account_for_mcp(session.get("account_id") if session else None)
    try:
        arguments = json.loads(action.get("arguments") or "{}")
    except ValueError:
        arguments = {}

    if not approved:
        result = {"rejected": True, "reason": "The user declined this action."}
        execute(
            "UPDATE chat_actions SET status='rejected', result=?, resolved_at=CURRENT_TIMESTAMP WHERE id=?",
            (json.dumps(result), action_id),
        )
    else:
        definitions, dispatch = build_toolset(account)
        entry = dispatch.get(action["tool_name"])
        if not entry:
            result = {"error": f"tool '{action['tool_name']}' is no longer available"}
        else:
            result = execute_tool(entry, action["tool_name"], arguments, account)
        inner = result.get("result") if isinstance(result, dict) else None
        failed = "error" in result or (isinstance(inner, dict) and "error" in inner)
        status = "failed" if failed else "executed"
        execute(
            "UPDATE chat_actions SET status=?, result=?, resolved_at=CURRENT_TIMESTAMP WHERE id=?",
            (status, json.dumps(result, default=str)[:4000], action_id),
        )

    add_message(session_id, "tool", clip_tool_result(result), tool_call_id=action["tool_call_id"], visible=False)

    continuation = {"status": "paused"}
    remaining = rows("SELECT id FROM chat_actions WHERE session_id=? AND status='pending'", (session_id,))
    if not remaining:
        continuation = run_loop(session_id)
    return {"action_id": action_id, "approved": approved, "result": result, "continuation": continuation}


def visible_messages(session_id: int) -> list[dict]:
    records = rows(
        "SELECT * FROM chat_messages WHERE session_id=? AND visible=1 AND role IN ('user','assistant') ORDER BY id",
        (session_id,),
    )
    actions = rows("SELECT * FROM chat_actions WHERE session_id=? ORDER BY id", (session_id,))
    actions_by_message = {}
    for action in actions:
        actions_by_message.setdefault(action.get("message_id") or 0, []).append(action)

    def serialize_action(action: dict) -> dict:
        try:
            action_arguments = json.loads(action.get("arguments") or "{}")
        except ValueError:
            action_arguments = {}
        try:
            action_result = json.loads(action.get("result") or "null")
        except ValueError:
            action_result = action.get("result")
        return {
            "id": action["id"],
            "tool_name": action["tool_name"],
            "arguments": action_arguments,
            "status": action["status"],
            "result": action_result,
            "created_at": action["created_at"],
            "resolved_at": action["resolved_at"],
        }

    messages = []
    for record in records:
        related = [serialize_action(action) for action in actions_by_message.get(record["id"], [])]
        messages.append({
            "id": record["id"],
            "role": record["role"],
            "content": record["content"],
            "created_at": record["created_at"],
            "actions": related,
        })
    #--- actions whose assistant message had no visible text still need cards;
    #--- attach orphans to a synthetic position at the end of the visible flow
    attached_ids = {action["id"] for message in messages for action in message["actions"]}
    orphans = [serialize_action(action) for action in actions if action["id"] not in attached_ids]
    return {"messages": messages, "orphan_actions": orphans}
