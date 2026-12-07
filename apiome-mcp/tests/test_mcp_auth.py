from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastmcp import Context
from fastmcp.exceptions import AuthorizationError
from psycopg_pool import AsyncConnectionPool

from apiome_mcp.database_pool import MCP_DB_POOL_KEY
from apiome_mcp.mcp_auth import (
    McpAuthContext,
    extract_raw_mcp_api_key,
    hash_mcp_api_key_secret,
    mcp_key_prefix,
    meta_as_dict,
    normalize_stored_prefix,
    require_mcp_auth,
    schedule_mcp_key_last_used_touch,
    touch_mcp_key_last_used,
    validate_mcp_api_key,
)
from apiome_mcp.scope import Scope

_SECRET = "0123456789ab" + "cursor-test-secret"


def test_mcp_key_prefix_format() -> None:
    assert mcp_key_prefix(_SECRET) == _SECRET[:12] + "..."


def test_normalize_stored_prefix_accepts_plain_or_ellipsis() -> None:
    assert normalize_stored_prefix("abcdefghijkl") == "abcdefghijkl..."
    assert normalize_stored_prefix("  abcdefghijkl...  ") == "abcdefghijkl..."
    assert normalize_stored_prefix("abcdefghijklmno") == "abcdefghijkl..."
    with pytest.raises(ValueError, match="non-empty"):
        normalize_stored_prefix("   ")
    with pytest.raises(ValueError, match="invalid"):
        normalize_stored_prefix("...")
    with pytest.raises(ValueError, match="too short"):
        normalize_stored_prefix("abc")
    with pytest.raises(ValueError, match="too short"):
        normalize_stored_prefix("abc...")


def test_extract_prefers_http_authorization_over_meta() -> None:
    meta = {"apiome_api_key": "from-meta"}
    got = extract_raw_mcp_api_key(
        http_headers={"authorization": "Bearer from-header"},
        request_meta=meta,
    )
    assert got == "from-header"


def test_extract_bearer_case_insensitive() -> None:
    assert extract_raw_mcp_api_key(http_headers={"authorization": "bearer abc.def"}, request_meta=None) == "abc.def"


def test_extract_meta_authorization_and_raw_keys() -> None:
    assert extract_raw_mcp_api_key(http_headers={}, request_meta={"authorization": "Bearer meta-token"}) == "meta-token"
    assert extract_raw_mcp_api_key(http_headers={}, request_meta={"apiome_api_key": " raw "}) == "raw"
    assert extract_raw_mcp_api_key(http_headers={}, request_meta={"api_key": "plain"}) == "plain"


def test_meta_as_dict_merges_nested_meta() -> None:
    d = meta_as_dict({"_meta": {"api_key": "nested"}, "other": 1})
    assert d["api_key"] == "nested"
    assert d["other"] == 1


def _pool_mock(rows: list[dict]) -> MagicMock:
    cur = AsyncMock()
    cur.fetchall = AsyncMock(return_value=rows)
    cur.execute = AsyncMock()
    conn = MagicMock()
    conn.execute = AsyncMock()
    cm_cur = AsyncMock()
    cm_cur.__aenter__ = AsyncMock(return_value=cur)
    cm_cur.__aexit__ = AsyncMock(return_value=None)
    conn.cursor = MagicMock(return_value=cm_cur)
    cm_conn = AsyncMock()
    cm_conn.__aenter__ = AsyncMock(return_value=conn)
    cm_conn.__aexit__ = AsyncMock(return_value=None)
    pool = MagicMock(spec=AsyncConnectionPool)
    pool.connection = MagicMock(return_value=cm_conn)
    return pool


def test_validate_success_returns_scope() -> None:
    kid = str(uuid.uuid4())
    tid = str(uuid.uuid4())
    pid = str(uuid.uuid4())
    stored_hash = hash_mcp_api_key_secret(_SECRET).decode("ascii")
    row = {
        "id": kid,
        "tenant_id": tid,
        "label": "unit",
        "scope_json": {"tenants": [tid], "projects": [pid]},
        "key_hash": stored_hash,
        "expires_at": None,
        "revoked_at": None,
        "tenant_active": True,
        "capability_mode": "explicit",
        "enabled_tools": ["ping", "spec.list"],
    }
    pool = _pool_mock([row])

    async def run() -> None:
        with patch("apiome_mcp.mcp_auth.schedule_mcp_key_last_used_touch") as sched:
            auth = await validate_mcp_api_key(pool, _SECRET)
        sched.assert_called_once_with(pool, kid)
        expected = McpAuthContext(
            key_id=kid,
            tenant_id=tid,
            label="unit",
            scope=Scope(tenants=[tid], projects=[pid]),
            capability_mode="explicit",
            enabled_tools=frozenset({"ping", "spec.list"}),
        )
        assert auth == expected
        assert auth.key_capability_snapshot().enabled_tools == frozenset({"ping", "spec.list"})

    asyncio.run(run())


def test_validate_revoked() -> None:
    row = {
        "id": str(uuid.uuid4()),
        "tenant_id": str(uuid.uuid4()),
        "label": "x",
        "scope_json": {},
        "key_hash": hash_mcp_api_key_secret(_SECRET).decode("ascii"),
        "expires_at": None,
        "revoked_at": datetime.now(timezone.utc),
        "tenant_active": True,
    }
    pool = _pool_mock([row])

    async def run() -> None:
        with pytest.raises(AuthorizationError, match="revoked"):
            await validate_mcp_api_key(pool, _SECRET)

    asyncio.run(run())


def test_validate_expired() -> None:
    row = {
        "id": str(uuid.uuid4()),
        "tenant_id": str(uuid.uuid4()),
        "label": "x",
        "scope_json": {},
        "key_hash": hash_mcp_api_key_secret(_SECRET).decode("ascii"),
        "expires_at": datetime.now(timezone.utc) - timedelta(days=1),
        "revoked_at": None,
        "tenant_active": True,
    }
    pool = _pool_mock([row])

    async def run() -> None:
        with pytest.raises(AuthorizationError, match="expired"):
            await validate_mcp_api_key(pool, _SECRET)

    asyncio.run(run())


def test_validate_wrong_secret() -> None:
    row = {
        "id": str(uuid.uuid4()),
        "tenant_id": str(uuid.uuid4()),
        "label": "x",
        "scope_json": {},
        "key_hash": hash_mcp_api_key_secret(_SECRET).decode("ascii"),
        "expires_at": None,
        "revoked_at": None,
        "tenant_active": True,
    }
    pool = _pool_mock([row])

    async def run() -> None:
        with pytest.raises(AuthorizationError, match="Invalid or unknown"):
            await validate_mcp_api_key(pool, _SECRET + "x")

    asyncio.run(run())


def test_require_mcp_auth_missing_credential() -> None:
    ctx = MagicMock(spec=Context)
    ctx.request_context = None

    async def run() -> None:
        with pytest.raises(AuthorizationError, match="MCP API key required"):
            await require_mcp_auth(ctx, {})

    asyncio.run(run())


def test_require_mcp_auth_happy_path() -> None:
    kid = str(uuid.uuid4())
    tid = str(uuid.uuid4())
    stored_hash = hash_mcp_api_key_secret(_SECRET).decode("ascii")
    row = {
        "id": kid,
        "tenant_id": tid,
        "label": "live",
        "scope_json": {},
        "key_hash": stored_hash,
        "expires_at": None,
        "revoked_at": None,
        "tenant_active": True,
    }
    pool = _pool_mock([row])
    ctx = MagicMock(spec=Context)
    ctx.request_context = None
    ctx.lifespan_context = {MCP_DB_POOL_KEY: pool}

    async def run() -> None:
        with patch("apiome_mcp.mcp_auth.schedule_mcp_key_last_used_touch") as sched:
            auth = await require_mcp_auth(ctx, {"authorization": f"Bearer {_SECRET}"})
        sched.assert_called_once_with(pool, kid)
        assert auth.key_id == kid

    asyncio.run(run())


def test_touch_mcp_key_last_used_executes_update() -> None:
    kid = str(uuid.uuid4())
    conn = MagicMock()
    conn.execute = AsyncMock()
    conn.commit = AsyncMock()
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=conn)
    cm.__aexit__ = AsyncMock(return_value=None)
    pool = MagicMock(spec=AsyncConnectionPool)
    pool.connection = MagicMock(return_value=cm)

    async def run() -> None:
        await touch_mcp_key_last_used(pool, kid)

    asyncio.run(run())
    conn.execute.assert_awaited_once()
    conn.commit.assert_awaited_once()
    call_args = conn.execute.await_args
    assert kid in str(call_args)


def test_schedule_mcp_key_last_used_touch_uses_event_loop() -> None:
    pool = MagicMock(spec=AsyncConnectionPool)
    captured: list[object] = []

    async def run() -> None:
        mock_loop = MagicMock()

        def capture_task(coro: object) -> MagicMock:
            captured.append(coro)
            return MagicMock()

        mock_loop.create_task.side_effect = capture_task
        with patch("apiome_mcp.mcp_auth.touch_mcp_key_last_used", new=AsyncMock()):
            with patch("asyncio.get_running_loop", return_value=mock_loop):
                schedule_mcp_key_last_used_touch(pool, "key-id")
        mock_loop.create_task.assert_called_once()
        assert len(captured) == 1
        assert asyncio.iscoroutine(captured[0])
        await captured[0]  # type: ignore[misc]

    asyncio.run(run())


def _probe_server():
    """A one-tool server that takes ``require_mcp_auth`` the way the real tools do."""
    from fastmcp import FastMCP
    from fastmcp.dependencies import Depends

    server = FastMCP("auth-probe")

    @server.tool
    async def probe(auth: McpAuthContext = Depends(require_mcp_auth)) -> str:
        return auth.label

    return server


def test_require_mcp_auth_resolves_as_a_dependency_without_a_key() -> None:
    """Resolved by FastMCP, the dependency must answer with the auth error, not a TypeError.

    A bare ``ctx: Context`` parameter is not injected into a dependency, so every keyed tool
    used to fail with "Failed to resolve dependency 'auth'" before the key was even read.
    """
    from fastmcp import Client
    from fastmcp.exceptions import ToolError

    async def run() -> None:
        async with Client(_probe_server()) as client:
            with pytest.raises(ToolError) as excinfo:
                await client.call_tool("probe", {})
        message = str(excinfo.value)
        assert "Failed to resolve dependency" not in message
        assert "MCP API key required" in message

    asyncio.run(run())


def test_require_mcp_auth_resolves_as_a_dependency_with_a_key() -> None:
    from fastmcp import Client

    stored_hash = hash_mcp_api_key_secret(_SECRET).decode("ascii")
    row = {
        "id": str(uuid.uuid4()),
        "tenant_id": str(uuid.uuid4()),
        "label": "resolved",
        "scope_json": {},
        "key_hash": stored_hash,
        "expires_at": None,
        "revoked_at": None,
        "tenant_active": True,
    }
    pool = _pool_mock([row])

    async def run() -> None:
        with (
            patch("apiome_mcp.mcp_auth.get_db_pool", return_value=pool),
            patch("apiome_mcp.mcp_auth.schedule_mcp_key_last_used_touch"),
        ):
            async with Client(_probe_server()) as client:
                result = await client.call_tool("probe", {}, meta={"apiome_api_key": _SECRET})
        assert result.data == "resolved"

    asyncio.run(run())


# ==================================================================================================
# DBP-1.21 (#7204): warm path, policy columns, last_used_at throttle
# ==================================================================================================
def _key_row(**overrides: object) -> dict:
    row = {
        "id": str(uuid.uuid4()),
        "tenant_id": str(uuid.uuid4()),
        "label": "warm",
        "scope_json": {},
        "key_hash": hash_mcp_api_key_secret(_SECRET).decode("ascii"),
        "expires_at": None,
        "revoked_at": None,
        "tenant_active": True,
        "capability_mode": "inherit",
        "enabled_tools": [],
    }
    row.update(overrides)
    return row


def test_a_second_validation_skips_bcrypt_and_rereads_the_row_by_id() -> None:
    row = _key_row()
    pool = _pool_mock([row])
    cur = pool.connection.return_value.__aenter__.return_value.cursor.return_value.__aenter__.return_value

    async def run() -> None:
        with patch("apiome_mcp.mcp_auth.schedule_mcp_key_last_used_touch") as touch:
            await validate_mcp_api_key(pool, _SECRET)
            with patch("apiome_mcp.mcp_auth.bcrypt.checkpw", side_effect=AssertionError("bcrypt on the warm path")):
                again = await validate_mcp_api_key(pool, _SECRET)
        assert again.key_id == row["id"]
        assert touch.call_count == 1  # last_used_at at most once a minute
        warm_sql, warm_params = cur.execute.await_args_list[1].args
        assert "WHERE k.id = %(id)s::uuid AND k.key_hash = %(hash)s" in warm_sql
        assert warm_params == {"id": row["id"], "hash": row["key_hash"], "tool": None}

    asyncio.run(run())


def test_a_warm_miss_falls_back_to_the_full_check_and_reports_revocation() -> None:
    row = _key_row()
    pool = _pool_mock([row])

    async def run() -> None:
        with patch("apiome_mcp.mcp_auth.schedule_mcp_key_last_used_touch"):
            await validate_mcp_api_key(pool, _SECRET)
            row["revoked_at"] = datetime.now(timezone.utc)
            with pytest.raises(AuthorizationError, match="revoked"):
                await validate_mcp_api_key(pool, _SECRET)

    asyncio.run(run())


def test_the_called_tools_policy_comes_back_with_the_key() -> None:
    row = _key_row(
        has_policy=True,
        default_mode="explicit",
        allow_anonymous_mcp=False,
        policy_tool_id="spec.list",
        in_ceiling=True,
        default_enabled=False,
        anonymous_enabled=True,
    )
    pool = _pool_mock([row])

    async def run() -> None:
        with patch("apiome_mcp.mcp_auth.schedule_mcp_key_last_used_touch"):
            auth = await validate_mcp_api_key(pool, _SECRET, tool_name="spec.list")
        assert auth.call_policy is not None and auth.call_policy.tool_name == "spec.list"
        tenant = auth.call_policy.tenant
        assert tenant is not None and tenant.default_mode == "explicit" and tenant.allow_anonymous_mcp is False
        assert set(tenant.tools) == {"spec.list"} and tenant.tools["spec.list"].default_enabled is False

    asyncio.run(run())


def test_a_tenant_without_policy_prefetches_none() -> None:
    pool = _pool_mock([_key_row(has_policy=False, policy_tool_id=None)])

    async def run() -> None:
        with patch("apiome_mcp.mcp_auth.schedule_mcp_key_last_used_touch"):
            auth = await validate_mcp_api_key(pool, _SECRET, tool_name="ping")
        assert auth.call_policy is not None and auth.call_policy.tenant is None

    asyncio.run(run())


def test_the_last_used_update_skips_rows_written_in_the_last_minute() -> None:
    from apiome_mcp.mcp_auth import _TOUCH_LAST_USED

    assert "last_used_at < CURRENT_TIMESTAMP - INTERVAL '1 minute'" in _TOUCH_LAST_USED


def test_a_key_of_a_disabled_or_deleted_workspace_is_refused_on_the_cold_path() -> None:
    """#7637: the statement reports the workspace as inactive, so a correct secret still fails."""
    pool = _pool_mock([_key_row(tenant_active=False)])

    async def run() -> None:
        with pytest.raises(AuthorizationError, match="workspace"):
            await validate_mcp_api_key(pool, _SECRET)

    asyncio.run(run())


def test_disabling_the_workspace_revokes_a_cached_key_on_the_next_call() -> None:
    """#7637: the warm path re-reads the row, so the change takes effect immediately."""
    row = _key_row()
    pool = _pool_mock([row])

    async def run() -> None:
        with patch("apiome_mcp.mcp_auth.schedule_mcp_key_last_used_touch"):
            await validate_mcp_api_key(pool, _SECRET)
            row["tenant_active"] = False
            with pytest.raises(AuthorizationError, match="workspace"):
                await validate_mcp_api_key(pool, _SECRET)

    asyncio.run(run())


def test_the_key_statement_joins_the_tenant() -> None:
    from apiome_mcp.mcp_auth import KEY_AND_POLICY_COLUMNS

    assert "INNER JOIN apiome.tenants t ON t.id = k.tenant_id" in KEY_AND_POLICY_COLUMNS
    assert "(t.enabled AND t.deleted_at IS NULL) AS tenant_active" in KEY_AND_POLICY_COLUMNS
