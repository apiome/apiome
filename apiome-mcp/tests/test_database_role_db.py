"""REL-17 (#8107): apiome-mcp works as its own database role, ``apiome_mcp`` (migration V517).

Needs ``APIOME_MCP_TEST_DATABASE_URL``, a migrated scratch database signed in to as a superuser;
skipped without it, a failure in CI (``tests/db_requirement.py``).

**Added a statement and this fails?**

* "permission denied": grant what it reads or writes in a new migration. Name the columns where V517
  does; a table V517 grants whole is read as a whole row somewhere.
* "built at run time": add the statement's shapes to :data:`BUILT`, or its helper to :data:`RUNNERS`.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from service_statements import Statement, functions_named, names_used, refusals, source_statements, tables_with_rights

from apiome_mcp import agent_quotas, agent_usage_sweep, spec_describe_tool, spec_get_openapi_tool
from apiome_mcp.audit_writer import TABLES
from apiome_mcp.database_role import MCP_ROLE, OWNER_LIKE_SQL
from apiome_mcp.mcp_auth import McpAuthContext
from apiome_mcp.project_list_tool import build_project_list_query
from apiome_mcp.scope import Scope
from apiome_mcp.spec_authorization import build_authorized_spec_sql_predicate, build_mcp_scope_sql_predicate
from apiome_mcp.spec_list_tags_tool import build_scoped_histogram_query
from apiome_mcp.spec_list_tool import build_spec_list_query
from apiome_mcp.spec_search_tool import build_spec_search_query
from apiome_mcp.spec_semantic_search_tool import build_semantic_search_query

DATABASE_URL = os.environ.get("APIOME_MCP_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.requires_database,
    pytest.mark.skipif(not DATABASE_URL, reason="set APIOME_MCP_TEST_DATABASE_URL to a migrated database"),
]

INSUFFICIENT_PRIVILEGE = "42501"
_ID = uuid.UUID(int=1)
_NOW = datetime(2026, 1, 1, tzinfo=UTC)

#: A key limited to one workspace and one project: every scope predicate is in its statements.
_SCOPED = McpAuthContext(
    key_id=str(_ID), tenant_id=str(_ID), label="t", scope=Scope(tenants=(str(_ID),), projects=(str(_ID),))
)
_CALLERS = (None, _SCOPED)

_PUBLIC_SCOPE = build_mcp_scope_sql_predicate(_SCOPED, tenant_column="s.tenant_id", project_column="s.project_id")[0]
_PRIVATE_AUTH = build_authorized_spec_sql_predicate(
    _SCOPED, tenant_column="p.tenant_id", project_column="v.project_id", visibility_column="v.visibility"
)[0]
_LISTING_SCOPE = build_mcp_scope_sql_predicate(_SCOPED, tenant_column="p.tenant_id", project_column="v.project_id")[0]

#: Functions that run the statement they are given, with that argument's position.
RUNNERS = {
    "agent_access._key_rows": 1,
    "agent_usage_sweep._scalar": 1,
    "mcp_auth._fetch_key_rows": 1,
    "spec_openapi_loaders._fetch": 1,
}

#: What the statements built at run time look like, in every shape.
BUILT = {
    "agent_usage_sweep.run_agent_usage_sweep: sql": [sql for _, sql in agent_usage_sweep.PURGE_STEPS],
    "audit_writer._write_batch: table_def.insert_sql(len(chunk))": [t.insert_sql(2) for t in TABLES.values()],
    "audit_writer._write_groups: TABLES[table].insert_sql(1)": [t.insert_sql(1) for t in TABLES.values()],
    "project_list_tool.build_project_list_response: query": [
        build_project_list_query(auth_ctx=caller, tenant=_ID, project=_ID, cursor=cursor, limit=2)[0]
        for caller in _CALLERS
        for cursor in (None, (_NOW, _ID, _ID))
    ],
    "spec_describe_tool.build_spec_describe_response: query": [
        spec_describe_tool._DESCRIBE_QUERY_AUTHENTICATED.format(public_scope=_PUBLIC_SCOPE, private_auth=_PRIVATE_AUTH)
    ],
    "spec_get_openapi_tool._resolve_spec_row: query": [
        spec_get_openapi_tool._GET_OPENAPI_QUERY_AUTHENTICATED.format(
            public_scope=_PUBLIC_SCOPE, private_auth=_PRIVATE_AUTH
        )
    ],
    "spec_list_tags_tool._scoped_histogram: build_scoped_histogram_query(access_sql)": [
        build_scoped_histogram_query(_LISTING_SCOPE)
    ],
    "spec_list_tool.build_spec_list_response: query": [
        build_spec_list_query(auth_ctx=caller, tenant=_ID, project=_ID, cursor=cursor, limit=2)[0]
        for caller in _CALLERS
        for cursor in (None, (_NOW, _ID))
    ],
    "spec_search_tool.build_spec_search_response: "
    "build_spec_search_query(has_cursor=decoded is not None, access_sql=access_sql)": [
        build_spec_search_query(has_cursor=cursor, access_sql=access)
        for cursor in (False, True)
        for access in ("TRUE", _LISTING_SCOPE)
    ],
    "spec_semantic_search_tool.build_spec_semantic_search_response: "
    "build_semantic_search_query(has_cursor=decoded is not None, access_sql=access_sql)": [
        build_semantic_search_query(has_cursor=cursor, access_sql=access)
        for cursor in (False, True)
        for access in ("TRUE", _LISTING_SCOPE)
    ],
}

#: Tables no statement names, because functions the statements call read or write them.
READ_BY_FUNCTIONS = {
    "agent_invocation_daily",
    "agent_invocation_rollup_days",
    "licenses",
    "tenant_licenses",
}


def statements() -> list[Statement]:
    """Every statement apiome-mcp runs."""
    return source_statements("apiome_mcp", runners=RUNNERS, built=BUILT)


def run_functions(conn: psycopg.Connection[Any]) -> set[str]:
    """Run the database functions apiome-mcp calls, as the connection's current role.

    One call of 200 days ago (see :func:`_seed_old_call`) takes the sweep through all of its steps:
    a day is rolled up and finalized, and its rows are past every retention.

    Returns:
        The names of the functions that ran.
    """
    now = datetime.now(UTC)
    days = conn.execute("SELECT d FROM apiome.agent_invocation_open_days(%s) d", (now,)).fetchall()
    assert len(days) > 100, "the seeded call is not seen: the sweep's steps would not run"
    conn.execute("SELECT apiome.rollup_agent_invocation_day(%s, %s, %s)", (days[0][0], now, timedelta(hours=6)))
    config = agent_usage_sweep.AgentUsageSweepConfig()
    purged = {}
    for field, sql in agent_usage_sweep.PURGE_STEPS:
        row = conn.execute(sql, agent_usage_sweep._purge_params(field, now, 10, config)).fetchone()  # type: ignore[arg-type]
        purged[field] = row[0] if row else None
    assert purged["invocations_purged"] == 1 and purged["rollups_purged"] == 1, purged
    conn.execute(agent_quotas._AGENT_KEY_QUOTA, (_ID,)).fetchone()
    conn.execute(agent_quotas._AGENT_KEY_CALL_COUNT, (_ID, "2026-01-01")).fetchone()
    return {
        "agent_invocation_open_days",
        "rollup_agent_invocation_day",
        *(sql.split("apiome.")[1].split("(")[0] for _, sql in agent_usage_sweep.PURGE_STEPS),
        "agent_key_quota",
        "agent_key_call_count",
    }


#: Predicates over the rows a statement read already (V507): they read no table themselves.
ROW_PREDICATES = {"is_listed", "is_live_owner", "is_publicly_listed"}


def _seed_old_call(conn: psycopg.Connection[Any]) -> None:
    """One agent call of 200 days ago, as the owner, in a workspace of its own; its key and toolset are not there."""
    conn.execute("INSERT INTO apiome.tenants (id, name, slug) VALUES (%s, 'REL-17', 'rel-17-role')", (_ID,))
    conn.execute("SET LOCAL session_replication_role = replica")
    conn.execute(
        """
        INSERT INTO apiome.agent_invocations
            (tenant_id, key_id, toolset_id, tool_name, target, invoked_at, latency_ms, outcome, request_bytes,
             response_bytes)
        VALUES (%(id)s, %(id)s, %(id)s, 'list_pets', 'mock', now() - interval '200 days', 1, 'success', 1, 1)
        """,
        {"id": _ID},
    )
    conn.execute("SET LOCAL session_replication_role = origin")


@pytest.fixture
def owner() -> Iterator[psycopg.Connection[Any]]:
    """A transaction as the owner, rolled back afterwards."""
    assert DATABASE_URL
    with psycopg.connect(DATABASE_URL) as conn:
        yield conn
        conn.rollback()


@pytest.fixture
def as_mcp(owner: psycopg.Connection[Any]) -> psycopg.Connection[Any]:
    """The same transaction as ``apiome_mcp``."""
    owner.execute(f"SET LOCAL ROLE {MCP_ROLE}")
    return owner


def _code(conn: psycopg.Connection[Any], sql: str) -> str | None:
    """The SQLSTATE ``sql`` is refused with, or ``None`` when it runs."""
    try:
        with conn.transaction(force_rollback=True):
            conn.execute(sql.encode())
    except psycopg.Error as exc:
        return exc.sqlstate
    return None


def test_every_statement_in_the_source_is_allowed(as_mcp: psycopg.Connection[Any]) -> None:
    found = statements()
    assert len(found) > 50
    assert refusals(as_mcp, found) == []


def test_every_database_function_runs(owner: psycopg.Connection[Any]) -> None:
    _seed_old_call(owner)
    owner.execute(f"SET LOCAL ROLE {MCP_ROLE}")
    ran = run_functions(owner)
    assert functions_named(owner, statements()) - ROW_PREDICATES == ran


def test_the_role_has_no_right_on_a_table_mcp_does_not_use(owner: psycopg.Connection[Any]) -> None:
    assert tables_with_rights(owner, MCP_ROLE) - names_used(statements()) == READ_BY_FUNCTIONS - names_used(
        statements()
    )


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT password FROM apiome.users",
        "SELECT email FROM apiome.users",
        "SELECT credential_ciphertext FROM apiome.mock_broker_bindings",
        "SELECT * FROM apiome.mcp_endpoint_credentials",
        "SELECT * FROM apiome.external_auth_providers",
        # Tables it reads in part: the other columns stay closed.
        "SELECT * FROM apiome.api_keys",
        "SELECT created_by FROM apiome.upstream_credentials",
        # Tables it reads: no writes beyond its own list.
        "UPDATE apiome.versions SET published = true",
        "DELETE FROM apiome.projects",
        "INSERT INTO apiome.tenants (name, slug) VALUES ('x', 'x')",
        "UPDATE apiome.api_keys SET key_hash = 'x'",
        "UPDATE apiome.mcp_api_keys SET key_hash = 'x'",
        "INSERT INTO apiome.mcp_api_keys (key_hash, prefix, label, tenant_id) VALUES ('x', 'x', 'x', NULL)",
        "UPDATE apiome.mcp_access_audit SET success = true",
        "TRUNCATE apiome.agent_invocations",
        "CREATE TABLE apiome.x (id int)",
        "ALTER TABLE apiome.versions ADD COLUMN x int",
        "DROP TABLE apiome.agent_invocations",
        "CREATE ROLE apiome_x",
        "COPY apiome.version_tags TO PROGRAM 'cat'",
    ],
)
def test_everything_else_is_refused(as_mcp: psycopg.Connection[Any], sql: str) -> None:
    assert _code(as_mcp, sql) == INSUFFICIENT_PRIVILEGE


def test_the_start_up_check_tells_the_role_from_the_owner(owner: psycopg.Connection[Any]) -> None:
    row = owner.execute(OWNER_LIKE_SQL).fetchone()
    assert row is not None and row[1] is True
    owner.execute(f"SET LOCAL ROLE {MCP_ROLE}")
    assert owner.execute(OWNER_LIKE_SQL).fetchone() == (MCP_ROLE, False)
