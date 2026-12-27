"""REL-17 (#8107): apiome-mock works as its own database role, ``apiome_mock`` (migration V517).

Needs ``APIOME_MOCK_TEST_DATABASE_URL``, a migrated scratch database signed in to as a superuser;
skipped without it, a failure in CI (``tests/db_requirement.py``). The session store's and the
capture recorder's database tests run as the role too, which covers the triggers on their tables.

**Added a statement and this fails?**

* "permission denied": grant what it reads or writes in a new migration. Name the columns where V517
  does; a table V517 grants whole is read as a whole row somewhere.
* "built at run time": add the statement's shapes to :data:`BUILT`, or its helper to :data:`RUNNERS`.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from apiome_mcp.database_role import OWNER_LIKE_SQL
from service_statements import (
    Statement,
    functions_named,
    names_used,
    refusals,
    source_statements,
    tables_with_rights,
)

from apiome_mock import canonical_loader, consumer_capture, spec_loader
from apiome_mock.database_pool import MOCK_ROLE

DATABASE_URL = os.environ.get("APIOME_MOCK_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.requires_database,
    pytest.mark.skipif(not DATABASE_URL, reason="APIOME_MOCK_TEST_DATABASE_URL not set"),
]

INSUFFICIENT_PRIVILEGE = "42501"

#: What the statements built at run time look like, in every shape.
BUILT = {
    "canonical_loader.load_canonical_spec: query": [
        canonical_loader._RESOLVE_PUBLISHED_SOURCE,
        canonical_loader._RESOLVE_DRAFT_SOURCE,
    ],
    "consumer_capture.sweep_expired_captures: statement": [
        consumer_capture._PURGE_CALLS,
        consumer_capture._PURGE_USAGE,
        consumer_capture._PURGE_SESSIONS,
    ],
    "spec_cache.run_notify_listener: sql.SQL('LISTEN {}').format(sql.Identifier(channel))": [
        "LISTEN apiome_mock_spec_published"
    ],
    "spec_loader._read_spec_inputs: query": [spec_loader._RESOLVE_PUBLISHED_SPEC, spec_loader._RESOLVE_DRAFT_SPEC],
}

#: The table a trigger on ``mock_session`` keeps the session count in (V430).
WRITTEN_BY_TRIGGERS = {"mock_session_slots"}

#: Predicates over the rows a statement read already (V507): they read no table themselves.
ROW_PREDICATES = {"is_listed", "is_live_owner", "is_publicly_listed"}


def statements() -> list[Statement]:
    """Every statement apiome-mock runs, with those of apiome-mcp's specification loader, which it calls."""
    loader = source_statements(
        "apiome_mcp", only="spec_openapi_loaders", runners={"spec_openapi_loaders._fetch": 1}, built={}
    )
    return source_statements("apiome_mock", runners={}, built=BUILT) + loader


@pytest.fixture
def owner() -> Iterator[psycopg.Connection[Any]]:
    """A transaction as the owner, rolled back afterwards."""
    assert DATABASE_URL
    with psycopg.connect(DATABASE_URL) as conn:
        yield conn
        conn.rollback()


@pytest.fixture
def as_mock(owner: psycopg.Connection[Any]) -> psycopg.Connection[Any]:
    """The same transaction as ``apiome_mock``."""
    owner.execute(f"SET LOCAL ROLE {MOCK_ROLE}")
    return owner


def _code(conn: psycopg.Connection[Any], sql: str) -> str | None:
    """The SQLSTATE ``sql`` is refused with, or ``None`` when it runs."""
    try:
        with conn.transaction(force_rollback=True):
            conn.execute(sql.encode())
    except psycopg.Error as exc:
        return exc.sqlstate
    return None


def test_every_statement_in_the_source_is_allowed(as_mock: psycopg.Connection[Any]) -> None:
    found = statements()
    assert len(found) > 50
    assert refusals(as_mock, found) == []


def test_the_statements_call_no_function_that_reads_a_table(owner: psycopg.Connection[Any]) -> None:
    """``EXPLAIN`` does not look inside a function: run a new one as the role, as apiome-mcp's test does."""
    assert functions_named(owner, statements()) <= ROW_PREDICATES


def test_the_role_has_no_right_on_a_table_the_mock_does_not_use(owner: psycopg.Connection[Any]) -> None:
    assert tables_with_rights(owner, MOCK_ROLE) - names_used(statements()) <= WRITTEN_BY_TRIGGERS


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT password FROM apiome.users",
        "SELECT email FROM apiome.users",
        "SELECT encrypted_secret FROM apiome.upstream_credentials",
        "SELECT key_hash FROM apiome.mcp_api_keys",
        "SELECT * FROM apiome.external_auth_providers",
        # Tables it reads in part: the other columns stay closed.
        "SELECT * FROM apiome.api_keys",
        "SELECT created_by FROM apiome.mock_broker_bindings",
        # Tables it reads: no writes beyond its own list.
        "UPDATE apiome.versions SET mock_enabled = true",
        "DELETE FROM apiome.projects",
        "INSERT INTO apiome.tenants (name, slug) VALUES ('x', 'x')",
        "UPDATE apiome.api_keys SET last_used_at = now()",
        "UPDATE apiome.mock_broker_bindings SET tls_verify = false",
        "UPDATE apiome.access_audit SET action = 'x'",
        "DELETE FROM apiome.access_audit",
        "TRUNCATE apiome.mock_session",
        "CREATE TABLE apiome.x (id int)",
        "ALTER TABLE apiome.versions ADD COLUMN x int",
        "DROP TABLE apiome.mock_session",
        "CREATE ROLE apiome_x",
        "COPY apiome.version_tags TO PROGRAM 'cat'",
    ],
)
def test_everything_else_is_refused(as_mock: psycopg.Connection[Any], sql: str) -> None:
    assert _code(as_mock, sql) == INSUFFICIENT_PRIVILEGE


def test_the_start_up_check_tells_the_role_from_the_owner(owner: psycopg.Connection[Any]) -> None:
    row = owner.execute(OWNER_LIKE_SQL).fetchone()
    assert row is not None and row[1] is True
    owner.execute(f"SET LOCAL ROLE {MOCK_ROLE}")
    assert owner.execute(OWNER_LIKE_SQL).fetchone() == (MOCK_ROLE, False)
