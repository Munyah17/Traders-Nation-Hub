import json
import urllib.error
import urllib.request


class Mt5McpError(RuntimeError):
    pass


class Mt5McpClient:
    def __init__(self, url: str, api_key: str, timeout: int = 20):
        self.url = url
        self.api_key = api_key.strip()
        self.timeout = timeout
        self.session_id = None
        self._next_id = 0
        if not self.api_key:
            raise Mt5McpError("MCP API key is not configured")
        self._initialize()

    def _initialize(self) -> None:
        result = self.rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "money-more-control-plane", "version": "0.1"},
            },
        )
        if "error" in result:
            raise Mt5McpError(str(result["error"]))
        self.info = result.get("result", {})
        self.rpc("notifications/initialized", None, notify=True)

    def rpc(self, method: str, params: dict | None, notify: bool = False) -> dict:
        body = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if not notify:
            self._next_id += 1
            body["id"] = self._next_id
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {self.api_key}",
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        request = urllib.request.Request(
            self.url,
            data=json.dumps(body).encode(),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                self.session_id = response.headers.get("Mcp-Session-Id") or self.session_id
                raw = response.read().decode("utf-8", "replace")
                content_type = response.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise Mt5McpError(f"MCP HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise Mt5McpError(f"cannot reach MCP endpoint {self.url}: {exc.reason}") from exc
        if notify or not raw.strip():
            return {}
        if "text/event-stream" in content_type or not raw.lstrip().startswith("{"):
            for line in raw.splitlines():
                if line.startswith("data:"):
                    try:
                        parsed = json.loads(line[5:].strip())
                    except ValueError:
                        continue
                    if parsed.get("id") == body.get("id"):
                        return parsed
            return {}
        return json.loads(raw)

    def tools(self) -> list[str]:
        result = self.rpc("tools/list", {})
        return [tool.get("name", "") for tool in result.get("result", {}).get("tools", [])]

    def call(self, tool: str, **arguments) -> dict:
        result = self.rpc("tools/call", {"name": tool, "arguments": arguments})
        if "error" in result:
            return {"isError": True, "error": result["error"]}
        payload = result.get("result", {})
        if payload.get("structuredContent") is not None:
            return payload["structuredContent"]
        text = "\n".join(
            item.get("text", "")
            for item in payload.get("content", [])
            if item.get("type") == "text"
        )
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = {"text": text}
        if payload.get("isError") and isinstance(parsed, dict):
            parsed["isError"] = True
        return parsed
