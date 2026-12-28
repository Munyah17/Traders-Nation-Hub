"""Provider-independent LLM client layer.

The trading engine never depends on a specific AI vendor. OpenAI-compatible
endpoints cover OpenAI, xAI (Grok), OpenRouter and most local inference
servers (Ollama, vLLM, LM Studio); Anthropic uses its own messages shape.
Adding a provider is a preset entry, not an architectural change.
"""

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass

from ..db import get_setting, set_setting
from ..security import protect_text, unprotect_text


class AIProviderError(RuntimeError):
    pass


PROVIDER_PRESETS = {
    "openai": {
        "kind": "openai",
        "base_url": "https://api.openai.com/v1",
        "env_key": "OPENAI_API_KEY",
        "default_model": "gpt-4o-mini",
    },
    "xai": {
        "kind": "openai",
        "base_url": "https://api.x.ai/v1",
        "env_key": "XAI_API_KEY",
        "default_model": "grok-3-mini",
    },
    "openrouter": {
        "kind": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "env_key": "OPENROUTER_API_KEY",
        "default_model": "",
    },
    "anthropic": {
        "kind": "anthropic",
        "base_url": "https://api.anthropic.com",
        "env_key": "ANTHROPIC_API_KEY",
        "default_model": "claude-haiku-4-5",
    },
    "local": {
        "kind": "openai",
        "base_url": "http://127.0.0.1:11434/v1",
        "env_key": "",
        "default_model": "",
    },
}


@dataclass
class ProviderConfig:
    provider: str
    kind: str
    base_url: str
    model: str
    api_key: str

    def public(self) -> dict:
        return {
            "provider": self.provider,
            "kind": self.kind,
            "base_url": self.base_url,
            "model": self.model,
            "has_api_key": bool(self.api_key),
        }


def _setting_or_env(key: str, env: str, default: str = "") -> str:
    return (get_setting(key, "") or os.environ.get(env, "") or default).strip()


def resolve_api_key(provider: str, preset: dict) -> str:
    generic = os.environ.get("AI_API_KEY", "").strip()
    if generic:
        return generic
    env_name = preset.get("env_key", "")
    if env_name and os.environ.get(env_name, "").strip():
        return os.environ[env_name].strip()
    encrypted = get_setting("ai_api_key_encrypted", "")
    if encrypted:
        try:
            return unprotect_text(encrypted).strip()
        except RuntimeError:
            return ""
    return ""


def resolve_provider_config() -> ProviderConfig | None:
    provider = _setting_or_env("ai_provider", "AI_PROVIDER").lower()
    if not provider and os.environ.get("OPENAI_API_KEY", "").strip() and os.environ.get("AI_MODEL", "").strip():
        provider = "openai"
    if not provider:
        return None
    preset = PROVIDER_PRESETS.get(provider)
    base_url = _setting_or_env("ai_base_url", "AI_BASE_URL")
    if preset:
        kind = preset["kind"]
        base_url = base_url or preset["base_url"]
    else:
        kind = "openai"
        if not base_url:
            return None
    model = _setting_or_env("ai_model", "AI_MODEL") or (preset or {}).get("default_model", "")
    if not model:
        return None
    api_key = resolve_api_key(provider, preset or {})
    if kind == "openai" and not api_key and provider != "local":
        return None
    return ProviderConfig(
        provider=provider,
        kind=kind,
        base_url=base_url.rstrip("/"),
        model=model,
        api_key=api_key,
    )


def save_provider_config(provider: str, model: str, base_url: str = "", api_key: str = "") -> None:
    provider = provider.strip().lower()
    if provider and provider not in PROVIDER_PRESETS and not base_url.strip():
        raise AIProviderError(f"unknown provider '{provider}' requires a base URL")
    set_setting("ai_provider", provider)
    set_setting("ai_model", model.strip())
    set_setting("ai_base_url", base_url.strip())
    if api_key.strip():
        set_setting("ai_api_key_encrypted", protect_text(api_key.strip()))


def clear_provider_config() -> None:
    set_setting("ai_provider", "")
    set_setting("ai_model", "")
    set_setting("ai_base_url", "")
    set_setting("ai_api_key_encrypted", "")


def _post_json(url: str, body: dict, headers: dict, timeout: int) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise AIProviderError(f"provider HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise AIProviderError(f"cannot reach provider: {exc.reason}") from exc
    except ValueError as exc:
        raise AIProviderError("provider returned invalid JSON envelope") from exc


def complete_chat(
    config: ProviderConfig,
    system: str,
    user: str,
    *,
    json_mode: bool = True,
    timeout: int = 30,
    max_tokens: int = 1200,
) -> str:
    if config.kind == "anthropic":
        payload = _post_json(
            config.base_url + "/v1/messages",
            {
                "model": config.model,
                "max_tokens": max_tokens,
                "system": system,
                "messages": [{"role": "user", "content": user}],
                "temperature": 0.1,
            },
            {
                "x-api-key": config.api_key,
                "anthropic-version": "2023-06-01",
            },
            timeout,
        )
        try:
            return "".join(
                block.get("text", "") for block in payload.get("content", []) if block.get("type") == "text"
            )
        except AttributeError as exc:
            raise AIProviderError("anthropic response missing content blocks") from exc
    body = {
        "model": config.model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0.1,
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    headers = {"Authorization": f"Bearer {config.api_key}"} if config.api_key else {}
    payload = _post_json(config.base_url + "/chat/completions", body, headers, timeout)
    try:
        return payload["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as exc:
        raise AIProviderError("provider response missing message content") from exc


#--- Agentic multi-turn chat -------------------------------------------------
#
# Internal canonical shapes (OpenAI-flavoured):
#   message: {"role": "system"|"user"|"assistant"|"tool", "content": str,
#             "tool_calls": [{"id": str, "name": str, "arguments": dict}],   # assistant only
#             "tool_call_id": str}                                            # tool only
#   tool:    {"name": str, "description": str, "parameters": <json-schema object>}
#   result:  {"content": str, "tool_calls": [{"id", "name", "arguments"}], "stop": bool}


def _openai_tools(tools: list[dict]) -> list[dict]:
    return [
        {"type": "function", "function": {"name": tool["name"], "description": tool.get("description", ""), "parameters": tool.get("parameters", {"type": "object", "properties": {}})}}
        for tool in tools
    ]


def _openai_messages(messages: list[dict]) -> list[dict]:
    converted = []
    for message in messages:
        item = {"role": message["role"], "content": message.get("content") or ""}
        if message["role"] == "assistant" and message.get("tool_calls"):
            item["tool_calls"] = [
                {
                    "id": call["id"],
                    "type": "function",
                    "function": {"name": call["name"], "arguments": json.dumps(call.get("arguments") or {})},
                }
                for call in message["tool_calls"]
            ]
        if message["role"] == "tool":
            item["tool_call_id"] = message.get("tool_call_id", "")
        converted.append(item)
    return converted


def _anthropic_messages(messages: list[dict]) -> tuple[str, list[dict]]:
    system_parts = []
    converted = []
    pending_tool_results = []

    def flush_tool_results() -> None:
        if pending_tool_results:
            converted.append({"role": "user", "content": list(pending_tool_results)})
            pending_tool_results.clear()

    for message in messages:
        role = message["role"]
        if role == "system":
            if message.get("content"):
                system_parts.append(message["content"])
            continue
        if role == "tool":
            pending_tool_results.append({
                "type": "tool_result",
                "tool_use_id": message.get("tool_call_id", ""),
                "content": message.get("content") or "",
            })
            continue
        flush_tool_results()
        if role == "assistant" and message.get("tool_calls"):
            blocks = []
            if message.get("content"):
                blocks.append({"type": "text", "text": message["content"]})
            for call in message["tool_calls"]:
                blocks.append({"type": "tool_use", "id": call["id"], "name": call["name"], "input": call.get("arguments") or {}})
            converted.append({"role": "assistant", "content": blocks})
        else:
            converted.append({"role": role, "content": message.get("content") or ""})
    flush_tool_results()
    return "\n\n".join(system_parts), converted


def chat_completion(
    config: ProviderConfig,
    messages: list[dict],
    tools: list[dict] | None = None,
    *,
    timeout: int = 60,
    max_tokens: int = 2048,
    temperature: float = 0.3,
) -> dict:
    """Multi-turn chat with optional tool calling, normalised across providers."""
    if config.kind == "anthropic":
        system, anthropic_messages = _anthropic_messages(messages)
        body = {
            "model": config.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": anthropic_messages,
            "temperature": temperature,
        }
        if tools:
            body["tools"] = [
                {"name": tool["name"], "description": tool.get("description", ""), "input_schema": tool.get("parameters", {"type": "object", "properties": {}})}
                for tool in tools
            ]
        payload = _post_json(
            config.base_url + "/v1/messages",
            body,
            {"x-api-key": config.api_key, "anthropic-version": "2023-06-01"},
            timeout,
        )
        content_text = []
        tool_calls = []
        for block in payload.get("content", []):
            if block.get("type") == "text":
                content_text.append(block.get("text", ""))
            elif block.get("type") == "tool_use":
                tool_calls.append({"id": block.get("id", ""), "name": block.get("name", ""), "arguments": block.get("input") or {}})
        return {
            "content": "".join(content_text),
            "tool_calls": tool_calls,
            "stop": payload.get("stop_reason") in {"end_turn", "stop_sequence", "max_tokens"},
        }
    body = {
        "model": config.model,
        "messages": _openai_messages(messages),
        "temperature": temperature,
    }
    if tools:
        body["tools"] = _openai_tools(tools)
    headers = {"Authorization": f"Bearer {config.api_key}"} if config.api_key else {}
    payload = _post_json(config.base_url + "/chat/completions", body, headers, timeout)
    try:
        message = payload["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise AIProviderError("provider response missing message") from exc
    tool_calls = []
    for raw_call in message.get("tool_calls") or []:
        function = raw_call.get("function", {})
        try:
            arguments = json.loads(function.get("arguments") or "{}")
        except ValueError:
            arguments = {"_raw": function.get("arguments", "")}
        tool_calls.append({"id": raw_call.get("id", ""), "name": function.get("name", ""), "arguments": arguments})
    return {
        "content": message.get("content") or "",
        "tool_calls": tool_calls,
        "stop": not tool_calls,
    }
