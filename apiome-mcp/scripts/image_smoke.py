"""Smoke-test a built apiome-mcp image: a real MCP handshake and ``tools/list`` (RCM-31, #7662).

CI (``.github/workflows/apiome-mcp.yml``, job ``image``) builds the image on every pull request and
runs this file **inside that image** (``docker run -i … python - <command> < image_smoke.py``), so
the image's own Python, psycopg and bcrypt are what run:

``seed``
    Insert a tenant and an MCP API key into a migrated database and print the key's secret. The
    hash comes from :func:`apiome_mcp.mcp_auth.hash_mcp_api_key_secret`, as the dashboard stores it.

``check``
    Wait for ``GET /health``, then send ``initialize``, ``notifications/initialized`` and
    ``tools/list`` to the server's ``/mcp`` endpoint with the key, and fail unless every expected
    tool is listed. ``tools/list`` is gated by the key, so this also runs the key lookup against
    the real schema. Standard library only.

Run it locally against ``apiome-mcp serve --transport http``::

    secret=$(uv run python scripts/image_smoke.py seed --database-url postgresql://localhost/apiome_t)
    uv run python scripts/image_smoke.py check --url http://127.0.0.1:8765 --key "$secret"
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Sequence
from typing import Any

#: The protocol version the handshake asks for; one the catalog serves (docs/PROTOCOL_VERSIONS.md).
PROTOCOL_VERSION = "2025-06-18"

#: Tools ``tools/list`` must return for the smoke to pass: the catalog's core, always registered.
EXPECTED_TOOLS: tuple[str, ...] = ("ping", "spec.list", "spec.get_openapi")

#: Seconds ``check`` waits for ``GET /health`` before giving up.
DEFAULT_WAIT_SECONDS = 60.0

#: Seconds one HTTP request may take.
REQUEST_TIMEOUT_SECONDS = 15.0


class SmokeError(RuntimeError):
    """The image did not behave as an MCP server should."""


# ==================================================================================================
# Responses
# ==================================================================================================
def parse_jsonrpc_body(body: str, content_type: str) -> dict[str, Any]:
    """Return the JSON-RPC message of a streamable-HTTP response.

    The server answers either ``application/json`` or ``text/event-stream``; for a stream the
    message is the JSON of the first ``data:`` event that carries an ``id`` (a response, not a
    notification).

    Args:
        body: The response body, decoded.
        content_type: The ``Content-Type`` header (parameters allowed).

    Returns:
        The JSON-RPC response object.

    Raises:
        SmokeError: The body holds no JSON-RPC response.
    """
    if content_type.split(";", 1)[0].strip().lower() == "text/event-stream":
        for line in body.splitlines():
            if not line.startswith("data:"):
                continue
            message = json.loads(line[len("data:") :].strip())
            if isinstance(message, dict) and "id" in message:
                return message
        raise SmokeError(f"no JSON-RPC response in the event stream: {body[:500]!r}")
    message = json.loads(body)
    if not isinstance(message, dict):
        raise SmokeError(f"not a JSON-RPC object: {body[:500]!r}")
    return message


def result_of(message: dict[str, Any], method: str) -> dict[str, Any]:
    """Return ``message["result"]``, or raise with the server's error.

    Args:
        message: A JSON-RPC response.
        method: The request's method, for the error text.

    Returns:
        The result object.

    Raises:
        SmokeError: The response is an error or has no result object.
    """
    if "error" in message:
        raise SmokeError(f"{method} failed: {message['error']}")
    result = message.get("result")
    if not isinstance(result, dict):
        raise SmokeError(f"{method} returned no result: {message}")
    return result


def missing_tools(tools_result: dict[str, Any], expected: Sequence[str] = EXPECTED_TOOLS) -> list[str]:
    """Return the expected tool names a ``tools/list`` result does not list.

    Args:
        tools_result: The ``result`` of ``tools/list``.
        expected: Tool names that must be present.

    Returns:
        The missing names, in ``expected`` order (empty when all are listed).
    """
    listed = {tool.get("name") for tool in tools_result.get("tools", []) if isinstance(tool, dict)}
    return [name for name in expected if name not in listed]


# ==================================================================================================
# The client
# ==================================================================================================
class McpHttpClient:
    """A minimal streamable-HTTP MCP client: one session, bearer key, standard library only.

    Args:
        base_url: The server root, e.g. ``http://mcp:8765`` (``/mcp`` and ``/health`` are appended).
        api_key: The MCP API key sent as ``Authorization: Bearer``.
    """

    def __init__(self, base_url: str, api_key: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.session_id: str | None = None
        self._next_id = 0

    def wait_for_health(self, wait_seconds: float = DEFAULT_WAIT_SECONDS) -> None:
        """Poll ``GET /health`` until it answers 200.

        Args:
            wait_seconds: How long to keep trying.

        Raises:
            SmokeError: The server never became healthy.
        """
        deadline = time.monotonic() + wait_seconds
        last_error = "no attempt"
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"{self.base_url}/health", timeout=5) as response:
                    if response.status == 200:
                        return
                    last_error = f"HTTP {response.status}"
            except (urllib.error.URLError, OSError) as exc:
                last_error = str(exc)
            time.sleep(1)
        raise SmokeError(f"{self.base_url}/health not healthy after {wait_seconds:.0f}s: {last_error}")

    def _post(self, payload: dict[str, Any]) -> tuple[int, str, str, dict[str, str]]:
        """POST one JSON-RPC message to ``/mcp``; return status, content type, body and headers."""
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {self.api_key}",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        request = urllib.request.Request(
            f"{self.base_url}/mcp", data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                body = response.read().decode("utf-8")
                return response.status, response.headers.get("Content-Type", ""), body, dict(response.headers)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise SmokeError(f"{payload.get('method')} → HTTP {exc.code}: {body[:500]}") from None

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Send a JSON-RPC request and return its ``result``.

        Args:
            method: The MCP method.
            params: Its params.

        Returns:
            The result object.

        Raises:
            SmokeError: HTTP error, JSON-RPC error, or no result.
        """
        self._next_id += 1
        payload = {"jsonrpc": "2.0", "id": self._next_id, "method": method, "params": params or {}}
        _status, content_type, body, headers = self._post(payload)
        session = next((v for k, v in headers.items() if k.lower() == "mcp-session-id"), None)
        if session:
            self.session_id = session
        return result_of(parse_jsonrpc_body(body, content_type), method)

    def notify(self, method: str) -> None:
        """Send a JSON-RPC notification (no ``id``); the server answers 202 with no body."""
        status, _content_type, _body, _headers = self._post({"jsonrpc": "2.0", "method": method})
        if status not in (200, 202):
            raise SmokeError(f"{method} → HTTP {status}")


def run_check(base_url: str, api_key: str, *, wait_seconds: float = DEFAULT_WAIT_SECONDS) -> list[str]:
    """Handshake with the server and list its tools.

    Args:
        base_url: The server root.
        api_key: A valid MCP API key.
        wait_seconds: How long to wait for ``/health``.

    Returns:
        The listed tool names, sorted.

    Raises:
        SmokeError: Any step failed or an expected tool is missing.
    """
    client = McpHttpClient(base_url, api_key)
    client.wait_for_health(wait_seconds)
    init = client.request(
        "initialize",
        {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "apiome-mcp-image-smoke", "version": "1"},
        },
    )
    if init.get("protocolVersion") != PROTOCOL_VERSION:
        raise SmokeError(f"initialize negotiated {init.get('protocolVersion')!r}, not {PROTOCOL_VERSION}")
    client.notify("notifications/initialized")
    tools = client.request("tools/list")
    missing = missing_tools(tools)
    if missing:
        raise SmokeError(f"tools/list is missing {missing}")
    return sorted(str(tool["name"]) for tool in tools.get("tools", []))


# ==================================================================================================
# Seeding (runs where apiome_mcp is installed: the image)
# ==================================================================================================
def seed_key(database_url: str) -> str:
    """Insert a smoke tenant and an MCP API key for it; return the key's secret.

    Args:
        database_url: A migrated, disposable database.

    Returns:
        The plain secret to send as the bearer key.
    """
    import psycopg

    from apiome_mcp.mcp_auth import hash_mcp_api_key_secret, mcp_key_prefix

    secret = "mcp_" + secrets.token_urlsafe(40)
    tenant = uuid.uuid4()
    with psycopg.connect(database_url) as conn:
        conn.execute(
            "INSERT INTO apiome.tenants (id, name, slug) VALUES (%s, %s, %s)",
            (tenant, "Image smoke", f"image-smoke-{tenant.hex[:12]}"),
        )
        conn.execute(
            "INSERT INTO apiome.mcp_api_keys (key_hash, prefix, label, tenant_id) VALUES (%s, %s, %s, %s)",
            (hash_mcp_api_key_secret(secret).decode("ascii"), mcp_key_prefix(secret), "image smoke", tenant),
        )
        conn.commit()
    return secret


def main(argv: Sequence[str] | None = None) -> int:
    """Command-line entry point; see the module docstring.

    Args:
        argv: Arguments (defaults to ``sys.argv[1:]``).

    Returns:
        The exit code: 0 on success, 1 on a failed smoke.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0] if __doc__ else None)
    sub = parser.add_subparsers(dest="command", required=True)
    seed = sub.add_parser("seed", help="insert a tenant and an MCP API key; print the secret")
    seed.add_argument("--database-url", required=True)
    check = sub.add_parser("check", help="initialize + tools/list against a running server")
    check.add_argument("--url", required=True, help="server root, e.g. http://mcp:8765")
    check.add_argument("--key", required=True, help="the MCP API key")
    check.add_argument("--wait", type=float, default=DEFAULT_WAIT_SECONDS, help="seconds to wait for /health")
    args = parser.parse_args(argv)

    if args.command == "seed":
        print(seed_key(args.database_url))
        return 0
    try:
        names = run_check(args.url, args.key, wait_seconds=args.wait)
    except SmokeError as exc:
        print(f"image smoke failed: {exc}", file=sys.stderr)
        return 1
    print(f"image smoke passed: initialize + tools/list ({len(names)} tools)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
