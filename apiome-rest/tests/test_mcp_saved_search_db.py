"""Saved MCP catalog searches bind ``filters`` as JSON (RCH-17, #7540).

``create_mcp_saved_search`` and ``update_mcp_saved_search`` write the ``filters`` ``jsonb`` column.
They used to bind the normalised filters ``dict`` raw, which psycopg2 cannot adapt
(``can't adapt type 'dict'``), so every create and every PATCH of ``filters`` was a 500. The route
tests mock the accessors, so nothing caught it.

* The DB-free tests capture the parameters each accessor binds and adapt them the way psycopg2 does
  before it sends a statement: a raw ``dict`` fails there.
* The ``requires_db`` test drives the real :class:`~app.database.Database` on a migrated database
  (V150): create, list, then patch ``filters``, inside one always-rolled-back transaction. Skipped
  without a reachable database.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, Iterator, List, Tuple

import psycopg2
import pytest
from psycopg2.extensions import TRANSACTION_STATUS_IDLE, adapt
from psycopg2.extras import RealDictCursor

from app.config import settings
from app.database import Database
from app.mcp_saved_search import normalize_saved_search_filters


def _capture(monkeypatch: pytest.MonkeyPatch, db: Database) -> List[Tuple[str, Tuple[Any, ...]]]:
    """Replace ``db.execute_query`` with a recorder; return the list of ``(sql, params)`` it fills."""
    calls: List[Tuple[str, Tuple[Any, ...]]] = []

    def _record(query: str, params: Tuple[Any, ...] = ()) -> List[Dict[str, Any]]:
        calls.append((query, tuple(params)))
        return [{"id": "row"}]

    monkeypatch.setattr(db, "execute_query", _record)
    return calls


def _adapt_all(params: Tuple[Any, ...]) -> None:
    """Adapt every parameter as psycopg2 does before sending; raises on an unadaptable one."""
    for value in params:
        adapt(value)


def test_create_binds_filters_as_adaptable_json(monkeypatch: pytest.MonkeyPatch) -> None:
    """The INSERT's parameters all adapt: ``filters`` goes through ``Json``."""
    db = Database()
    calls = _capture(monkeypatch, db)
    filters = normalize_saved_search_filters({"grades": ["A"]})

    db.create_mcp_saved_search(
        str(uuid.uuid4()), str(uuid.uuid4()),
        name="Weekly", filters=filters, query="", sort="grade", is_pinned=False,
    )

    (_, params), = calls
    _adapt_all(params)
    assert params[3].adapted == filters


def test_update_binds_filters_as_adaptable_json(monkeypatch: pytest.MonkeyPatch) -> None:
    """The UPDATE's parameters all adapt when ``filters`` is patched."""
    db = Database()
    calls = _capture(monkeypatch, db)
    filters = normalize_saved_search_filters({"transports": ["sse"]})

    db.update_mcp_saved_search(
        str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4()), filters=filters
    )

    (sql, params), = calls
    assert "filters = %s::jsonb" in sql
    _adapt_all(params)
    assert params[0].adapted == filters


class _NoCommitConnection:
    """A real connection whose commits and rollbacks are swallowed, so one test is one transaction."""

    closed = False

    class _Info:
        transaction_status = TRANSACTION_STATUS_IDLE

    info = _Info()

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def cursor(self, *args: Any, **kwargs: Any) -> Any:
        return self._conn.cursor(*args, **kwargs)

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

    @property
    def autocommit(self) -> bool:
        return False

    @autocommit.setter
    def autocommit(self, value: bool) -> None:
        pass


@pytest.fixture
def owner() -> Iterator[Tuple[Database, str, str]]:
    """A real ``Database`` in one rolled-back transaction, with a fresh tenant and user.

    Yields:
        ``(db, tenant_id, user_id)``.
    """
    try:
        conn = psycopg2.connect(
            settings.effective_database_url, cursor_factory=RealDictCursor, connect_timeout=3
        )
    except psycopg2.OperationalError:
        pytest.skip("no database reachable")
    with conn.cursor() as probe:
        probe.execute("SELECT to_regclass('apiome.mcp_saved_searches') IS NOT NULL AS ok")
        ready = probe.fetchone()["ok"]
    if not ready:
        conn.close()
        pytest.skip("V150 (mcp_saved_searches) is not applied")

    db = Database()
    db.connection = _NoCommitConnection(conn)
    suffix = uuid.uuid4().hex[:8]
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "INSERT INTO apiome.tenants (name, slug) VALUES (%s, %s) RETURNING id::text AS id",
                (f"saved-{suffix}", f"saved-{suffix}"),
            )
            tenant_id = cursor.fetchone()["id"]
            cursor.execute(
                "INSERT INTO apiome.users (name, email, password) VALUES ('Ada', %s, 'x') "
                "RETURNING id::text AS id",
                (f"ada-{suffix}@example.com",),
            )
            user_id = cursor.fetchone()["id"]
        yield db, tenant_id, user_id
    finally:
        conn.rollback()
        conn.close()


@pytest.mark.requires_db
def test_saved_search_round_trip_create_list_patch_filters(owner: Tuple[Database, str, str]) -> None:
    """Create, list, then patch ``filters`` against the real table."""
    db, tenant_id, user_id = owner
    filters = normalize_saved_search_filters({"grades": ["A", "ungraded"], "transports": ["sse"]})

    created = db.create_mcp_saved_search(
        tenant_id, user_id, name="Weekly review", filters=filters,
        query="weather", sort="grade", is_pinned=True,
    )
    assert created["filters"] == filters

    listed = db.list_mcp_saved_searches(tenant_id, user_id)
    assert [(r["name"], r["filters"]) for r in listed] == [("Weekly review", filters)]

    patched_filters = normalize_saved_search_filters({"healths": ["healthy"]})
    patched = db.update_mcp_saved_search(
        tenant_id, user_id, str(created["id"]), filters=patched_filters
    )
    assert patched is not None
    assert patched["filters"] == patched_filters
    assert patched["name"] == "Weekly review"
    assert patched["is_pinned"] is True

    fetched = db.get_mcp_saved_search(tenant_id, user_id, str(created["id"]))
    assert fetched["filters"] == patched_filters
