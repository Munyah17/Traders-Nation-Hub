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
