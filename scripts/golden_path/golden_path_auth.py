"""Credentials for the golden-path smoke test (REL-13, #8103). Standard library only.

``smoke.py`` signs in three ways:

* the seeded **REST** API key, as ``X-API-Key``;
* the seeded **MCP** API key (the same secret, ``apiome-db/seed/dev/011_mcp_api_key.sql``), as
  ``Authorization: Bearer``;
* a **session** of a seeded user, as the HS256 JWT apiome-ui signs for apiome-rest. The read-only
  check uses it: Ada is only a Viewer of Globex (``010_test_stack.sql``), and an API key carries no
  member's role.

Kept apart from ``smoke.py`` (which needs httpx and openapi-spec-validator) so apiome-rest's tests
can check that REST accepts the token minted here (``apiome-rest/tests/test_golden_path_auth.py``).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any, Dict, Optional

#: The secret apiome-rest falls back to outside production when ``BETTER_AUTH_SECRET`` is unset
#: (``app.config.INSECURE_JWT_SECRET_FALLBACK``): what a stack started without one verifies with.
DEV_JWT_SECRET_FALLBACK = "your-secret-key-here"

#: The JSON-RPC error code apiome-mcp answers a missing or unusable key with
#: (``apiome_mcp.catalog_key_gate.MCP_KEY_REJECTED_CODE``).
MCP_KEY_REJECTED_CODE = -32001

#: How the refusal of a call without a key starts (``apiome_mcp.mcp_auth.MCP_KEY_REQUIRED_MESSAGE``).
MCP_KEY_REQUIRED_PREFIX = "MCP API key required:"


def _b64url(raw: bytes) -> str:
    """Encode ``raw`` as unpadded base64url, as JWTs do."""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def mint_session_jwt(
    secret: str,
    user_id: str,
    email: str,
    *,
    lifetime_seconds: int = 600,
    now: Optional[float] = None,
) -> str:
    """Sign the HS256 JWT apiome-ui sends apiome-rest for a signed-in user.

    The claims match apiome-ui's (``user_id``, ``sub``, ``email``), plus ``iat`` and ``exp``.

    Args:
        secret: The stack's ``BETTER_AUTH_SECRET`` (or :data:`DEV_JWT_SECRET_FALLBACK`). Must be
            non-empty.
        user_id: The seeded user's UUID.
        email: The seeded user's email.
        lifetime_seconds: How long the token is valid for; positive.
        now: The issue time in epoch seconds; defaults to the current time.

    Returns:
        The compact token (``header.payload.signature``), without a ``Bearer`` prefix.

    Raises:
        ValueError: When ``secret`` is empty or ``lifetime_seconds`` is not positive.
    """
    if not secret:
        raise ValueError("a JWT secret is required")
    if lifetime_seconds <= 0:
        raise ValueError("lifetime_seconds must be positive")
    issued = int(time.time() if now is None else now)
    header = {"alg": "HS256", "typ": "JWT"}
    payload: Dict[str, Any] = {
        "user_id": user_id,
        "sub": user_id,
        "email": email,
        "iat": issued,
        "exp": issued + lifetime_seconds,
    }
    signing_input = ".".join(
        _b64url(json.dumps(part, separators=(",", ":")).encode("utf-8")) for part in (header, payload)
    )
    signature = hmac.new(secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256).digest()
    return f"{signing_input}.{_b64url(signature)}"


def is_mcp_key_refusal(status_code: int, body: Optional[Dict[str, Any]]) -> bool:
    """Whether an MCP answer refuses the caller for want of a key.

    apiome-mcp answers with HTTP 200 and a JSON-RPC error (:data:`MCP_KEY_REJECTED_CODE`), except
    on ``tools/call``: there the MCP SDK turns the gate's error into an ``isError`` result whose
    only content is the message (:data:`MCP_KEY_REQUIRED_PREFIX`). An HTTP 401 or 403 in front of
    it refuses too. Any other tool result, ``isError`` or not, is not a refusal: the tool ran.

    Args:
        status_code: The HTTP status of the answer.
        body: The JSON-RPC message parsed from the answer, or ``None`` when it had none.

    Returns:
        ``True`` when the call was refused.
    """
    if status_code in (401, 403):
        return True
    if status_code != 200 or not isinstance(body, dict):
        return False
    if "result" in body:
        return _is_key_required_result(body["result"])
    error = body.get("error")
    return isinstance(error, dict) and error.get("code") == MCP_KEY_REJECTED_CODE


def _is_key_required_result(result: Any) -> bool:
    """Whether a ``tools/call`` result is the key gate's message and carries nothing else."""
    if not isinstance(result, dict) or result.get("isError") is not True or result.get("structuredContent"):
        return False
    content = result.get("content")
    if not isinstance(content, list) or len(content) != 1 or not isinstance(content[0], dict):
        return False
    return str(content[0].get("text", "")).startswith(MCP_KEY_REQUIRED_PREFIX)
