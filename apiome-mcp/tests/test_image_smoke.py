"""RCM-31 (#7662): the image smoke client (``scripts/image_smoke.py``) against a stub MCP server."""

from __future__ import annotations

import importlib.util
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "image_smoke.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("image_smoke", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


smoke = _load()

KEY = "mcp_smoke-test-key-0123456789"


# ==================================================================================================
# Parsing
# ==================================================================================================
def test_parses_an_event_stream_response() -> None:
    body = 'event: message\ndata: {"jsonrpc":"2.0","method":"notifications/message"}\n\n'
    body += 'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"ok":true}}\n\n'
    assert smoke.parse_jsonrpc_body(body, "text/event-stream; charset=utf-8") == {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {"ok": True},
    }


def test_parses_a_json_response() -> None:
    assert smoke.parse_jsonrpc_body('{"jsonrpc":"2.0","id":2,"result":{}}', "application/json")["id"] == 2


def test_an_event_stream_without_a_response_is_an_error() -> None:
    with pytest.raises(smoke.SmokeError, match="no JSON-RPC response"):
        smoke.parse_jsonrpc_body("event: message\n\n", "text/event-stream")


def test_a_jsonrpc_error_is_reported() -> None:
    with pytest.raises(smoke.SmokeError, match="tools/list failed"):
        smoke.result_of({"jsonrpc": "2.0", "id": 1, "error": {"code": -32001, "message": "no key"}}, "tools/list")


def test_missing_tools() -> None:
    result = {"tools": [{"name": "ping"}, {"name": "spec.list"}]}
    assert smoke.missing_tools(result) == ["spec.get_openapi"]
    assert smoke.missing_tools({"tools": [{"name": n} for n in smoke.EXPECTED_TOOLS]}) == []


# ==================================================================================================
# The handshake, against a stub server
# ==================================================================================================
class _StubMcp(BaseHTTPRequestHandler):
    """Answers like FastMCP's streamable HTTP: SSE responses, a session id, 202 for notifications."""

    tools: list[str] = list(smoke.EXPECTED_TOOLS)
    seen: list[dict[str, Any]] = []

    def log_message(self, *args: Any) -> None:  # keep test output quiet
        return

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        self.send_response(200 if self.path == "/health" else 404)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append({"message": message, "session": self.headers.get("Mcp-Session-Id")})
        if self.headers.get("Authorization") != f"Bearer {KEY}":
            self._sse({"jsonrpc": "2.0", "id": message.get("id"), "error": {"code": -32001, "message": "bad key"}})
            return
        if "id" not in message:
            self.send_response(202)
            self.end_headers()
            return
        if message["method"] == "initialize":
            result: dict[str, Any] = {"protocolVersion": message["params"]["protocolVersion"], "capabilities": {}}
        else:
            result = {"tools": [{"name": name} for name in type(self).tools]}
        self._sse({"jsonrpc": "2.0", "id": message["id"], "result": result}, session="s-1")

    def _sse(self, message: dict[str, Any], session: str | None = None) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        if session:
            self.send_header("mcp-session-id", session)
        self.end_headers()
        self.wfile.write(f"event: message\ndata: {json.dumps(message)}\n\n".encode())


@pytest.fixture
def server() -> Iterator[str]:
    _StubMcp.tools = list(smoke.EXPECTED_TOOLS)
    _StubMcp.seen = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _StubMcp)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_check_runs_initialize_initialized_and_tools_list(server: str) -> None:
    assert smoke.run_check(server, KEY, wait_seconds=5) == sorted(smoke.EXPECTED_TOOLS)
    methods = [entry["message"]["method"] for entry in _StubMcp.seen]
    assert methods == ["initialize", "notifications/initialized", "tools/list"]
    # The session the server opened rides on every later message.
    assert [entry["session"] for entry in _StubMcp.seen] == [None, "s-1", "s-1"]


def test_check_fails_when_a_tool_is_missing(server: str) -> None:
    _StubMcp.tools = ["ping"]
    with pytest.raises(smoke.SmokeError, match="missing"):
        smoke.run_check(server, KEY, wait_seconds=5)


def test_check_fails_with_a_rejected_key(server: str) -> None:
    with pytest.raises(smoke.SmokeError, match="initialize failed"):
        smoke.run_check(server, "mcp_wrong-key-0123456789", wait_seconds=5)


def test_main_exit_codes(server: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert smoke.main(["check", "--url", server, "--key", KEY, "--wait", "5"]) == 0
    assert "image smoke passed" in capsys.readouterr().out
    _StubMcp.tools = []
    assert smoke.main(["check", "--url", server, "--key", KEY, "--wait", "5"]) == 1
    assert "image smoke failed" in capsys.readouterr().err


def test_an_unhealthy_server_times_out() -> None:
    with pytest.raises(smoke.SmokeError, match="not healthy"):
        smoke.McpHttpClient("http://127.0.0.1:9", KEY).wait_for_health(1.5)
