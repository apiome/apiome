"""The golden path's credentials are ones REST and MCP accept (REL-13, #8103).

``scripts/golden_path/smoke.py`` checks that a read-only member is refused a write by signing in as
the seed's Ada with the HS256 JWT apiome-ui would send (``scripts/golden_path/golden_path_auth.py``).
If that token stopped decoding here, the check would fail with a 401 instead of proving the 403, so
this test pins the token to :func:`app.auth.decode_jwt`. It also pins how the smoke test recognises
MCP refusing a call that carries no key.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import jwt
import pytest
from app.auth import decode_jwt
from app.config import INSECURE_JWT_SECRET_FALLBACK, settings

_MODULE_PATH = Path(__file__).resolve().parents[2] / "scripts" / "golden_path" / "golden_path_auth.py"
_ADA = "00000000-0000-4000-8000-000000000001"


def _load() -> ModuleType:
    """Import ``golden_path_auth`` from the scripts directory (it is not a package)."""
    spec = importlib.util.spec_from_file_location("golden_path_auth", _MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


auth = _load()


def test_dev_fallback_secret_matches_rest():
    """A stack without BETTER_AUTH_SECRET verifies with REST's fallback; the smoke test signs with it."""
    assert auth.DEV_JWT_SECRET_FALLBACK == INSECURE_JWT_SECRET_FALLBACK


def test_minted_session_decodes_in_rest():
    """REST reads the user from the minted token exactly as from apiome-ui's."""
    token = auth.mint_session_jwt(settings.effective_jwt_secret, _ADA, "ada@example.com")
    payload = decode_jwt(f"Bearer {token}")
    assert payload is not None
    assert payload["user_id"] == _ADA
    assert payload["sub"] == _ADA
    assert payload["email"] == "ada@example.com"
    assert payload["exp"] > payload["iat"]


def test_minted_session_matches_pyjwt():
    """The hand-rolled HS256 signature is the one PyJWT computes."""
    token = auth.mint_session_jwt("s3cret", _ADA, "ada@example.com", now=1_700_000_000)
    decoded = jwt.decode(token, "s3cret", algorithms=["HS256"], options={"verify_exp": False})
    assert decoded == {
        "user_id": _ADA,
        "sub": _ADA,
        "email": "ada@example.com",
        "iat": 1_700_000_000,
        "exp": 1_700_000_600,
    }


def test_session_signed_with_another_secret_is_rejected():
    """A token signed with the wrong secret is not accepted: the check would see 401, not 403."""
    token = auth.mint_session_jwt("not-the-stack-secret", _ADA, "ada@example.com")
    assert decode_jwt(token) is None


def test_expired_session_is_rejected():
    """``exp`` is set, so a stale token fails rather than living forever."""
    token = auth.mint_session_jwt(settings.effective_jwt_secret, _ADA, "ada@example.com", now=1_000)
    assert decode_jwt(token) is None


@pytest.mark.parametrize(
    "secret, lifetime",
    [("", 600), ("s3cret", 0), ("s3cret", -1)],
)
def test_mint_rejects_bad_input(secret: str, lifetime: int):
    """An empty secret or a non-positive lifetime is a programming error."""
    with pytest.raises(ValueError):
        auth.mint_session_jwt(secret, _ADA, "ada@example.com", lifetime_seconds=lifetime)


def _tool_result(*texts: str, **extra) -> dict:
    """A ``tools/call`` answer whose result is an error with these text blocks."""
    content = [{"type": "text", "text": text} for text in texts]
    return {"jsonrpc": "2.0", "id": 2, "result": {"content": content, "isError": True, **extra}}


_KEY_REQUIRED = "MCP API key required: send Authorization: Bearer <api_key> over HTTP."


@pytest.mark.parametrize(
    "status, body, refused",
    [
        (200, {"jsonrpc": "2.0", "id": 2, "error": {"code": -32001, "message": "MCP API key required"}}, True),
        (401, None, True),
        (403, {"detail": "forbidden"}, True),
        (200, {"jsonrpc": "2.0", "id": 2, "result": {"structuredContent": {"items": []}}}, False),
        (200, {"jsonrpc": "2.0", "id": 2, "result": {"isError": True, "content": []}}, False),
        # The MCP SDK answers a refused tools/call with an error result, not a JSON-RPC error.
        (200, _tool_result(_KEY_REQUIRED), True),
        (200, _tool_result("Error calling tool 'project.list'"), False),
        (200, _tool_result(_KEY_REQUIRED, "and some data"), False),
        (200, _tool_result(_KEY_REQUIRED, structuredContent={"items": [1]}), False),
        (200, _tool_result(_KEY_REQUIRED, isError=False), False),
        (500, _tool_result(_KEY_REQUIRED), False),
        (200, {"jsonrpc": "2.0", "id": 2, "error": {"code": -32602, "message": "bad params"}}, False),
        (500, {"jsonrpc": "2.0", "id": 2, "error": {"code": -32001, "message": "x"}}, False),
        (200, None, False),
    ],
)
def test_is_mcp_key_refusal(status: int, body, refused: bool):
    """Only the key gate's refusal (or an HTTP 401/403) counts; a tool that ran does not."""
    assert auth.is_mcp_key_refusal(status, body) is refused
