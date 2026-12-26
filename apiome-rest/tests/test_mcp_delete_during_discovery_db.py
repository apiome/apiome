"""Deleting an MCP endpoint while its discovery runs leaves nothing behind — RCH-29 (#7552).

``DELETE`` purges an endpoint's versions, jobs and credential row. A discovery that was already
connected to the server used to finish afterwards and write them again. These tests delete the
endpoint in the middle of a real discovery job (only the network call is faked) and check what is
left, and race each writer against a delete that has not committed yet on a second connection.

Rows are committed (two connections have to see them) and removed again after each test. Skipped
without a reachable migrated database.
"""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterator, List

import psycopg2
import pytest
from psycopg2.extras import RealDictCursor

from app import mcp_discovery_engine
from app.config import settings
from app.database import Database
from app.mcp_client import (
    DiscoveryListings,
    DiscoverySurface,
    InitializeResult,
    McpAuthRequiredError,
    ServerInfo,
)

pytestmark = pytest.mark.requires_db

_NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
_ISSUER = "https://as.example"


def _surface() -> DiscoverySurface:
    """A one-tool surface, as a discovery of the stub server would return it."""
    init = InitializeResult(
        protocol_version="2025-06-18",
        server_info=ServerInfo(name="stub", title="Stub", version="1.0"),
        capabilities={"tools": {}},
        instructions=None,
        raw={},
    )
    listings = DiscoveryListings(tools=[{"name": "alpha", "inputSchema": {"type": "object"}}])
    return DiscoverySurface.from_discovery(init, listings)


class _Endpoint:
    """One committed tenant and MCP endpoint, and what is stored under the endpoint."""

    def __init__(self, db: Database, conn: Any) -> None:
        self.db = db
        self.conn = conn
        token = uuid.uuid4().hex[:12]
        self.tenant_id = self._one(
            "INSERT INTO apiome.tenants (name, slug) VALUES (%s, %s) RETURNING id::text AS v",
            (f"race-{token}", f"race-{token}"),
        )
        self.user_id = self._one(
            "INSERT INTO apiome.users (name, email, password) VALUES ('Ada', %s, 'x') RETURNING id::text AS v",
            (f"{token}@race.example",),
        )
        self.row = db.insert_mcp_endpoint(
            tenant_id=self.tenant_id,
            creator_id=self.user_id,
            name="Race",
            base_slug="race",
            endpoint_url="https://mcp.example.com/mcp",
            transport="streamable_http",
        )
        self.id = str(self.row["id"])

    def _one(self, sql: str, params: Any) -> Any:
        with self.conn.cursor() as cursor:
            cursor.execute(sql, params)
            value = cursor.fetchone()["v"]
        self.conn.commit()
        return value

    def delete(self) -> None:
        assert self.db.soft_delete_mcp_endpoint(self.tenant_id, self.id) is not None

    def count(self, table: str) -> int:
        return self._one(f"SELECT count(*) AS v FROM apiome.{table} WHERE endpoint_id = %s::uuid", (self.id,))

    def column(self, name: str) -> Any:
        return self._one(f"SELECT {name} AS v FROM apiome.mcp_endpoints WHERE id = %s::uuid", (self.id,))

    def assert_nothing_written(self) -> None:
        """The delete's purge holds, and the retired row carries no discovery outcome."""
        assert self.count("mcp_endpoint_versions") == 0
        assert self.count("mcp_endpoint_credentials") == 0
        assert self.count("mcp_discovery_jobs") == 0
        assert self.column("current_version_id") is None
        assert self.column("last_discovered_at") is None
        assert self.column("consecutive_failures") == 0
        assert self.column("transport_metadata") is None

    def drop(self) -> None:
        self.conn.rollback()
        with self.conn.cursor() as cursor:
            cursor.execute("DELETE FROM apiome.mcp_endpoints WHERE tenant_id = %s::uuid", (self.tenant_id,))
            cursor.execute("DELETE FROM apiome.tenants WHERE id = %s::uuid", (self.tenant_id,))
            cursor.execute("DELETE FROM apiome.users WHERE id = %s::uuid", (self.user_id,))
        self.conn.commit()


def _connect() -> Any:
    return psycopg2.connect(settings.effective_database_url, cursor_factory=RealDictCursor, connect_timeout=3)


@pytest.fixture
def endpoint(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Endpoint]:
    try:
        conn = _connect()
    except psycopg2.OperationalError:
        pytest.skip("no database reachable")
    with conn.cursor() as probe:
        probe.execute("SELECT to_regclass('apiome.mcp_endpoints') IS NOT NULL AS ok")
        ready = probe.fetchone()["ok"]
    conn.rollback()
    if not ready:
        conn.close()
        pytest.skip("the MCP catalog migrations are not applied")
    db = Database()
    monkeypatch.setattr(mcp_discovery_engine, "db", db)
    created = _Endpoint(db, conn)
    try:
        yield created
    finally:
        created.drop()
        conn.close()
        db.connect().close()


async def _discover_and_delete(
    endpoint: _Endpoint, monkeypatch: pytest.MonkeyPatch, answer: Callable[[], Any]
) -> None:
    """Run one discovery job whose server answers only after the endpoint has been deleted."""

    async def _invoke(*_args: Any, **_kwargs: Any) -> Any:
        endpoint.delete()
        return answer()

    monkeypatch.setattr(mcp_discovery_engine, "_invoke_discovery", _invoke)
    job = endpoint.db.enqueue_mcp_discovery_job(endpoint.id, endpoint.tenant_id)["job"]
    await mcp_discovery_engine._drive_discovery_job(str(job["id"]), dict(endpoint.row))


async def test_a_discovery_that_succeeds_after_the_delete_writes_nothing(
    endpoint: _Endpoint, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _discover_and_delete(endpoint, monkeypatch, lambda: (_surface(), None, None))

    endpoint.assert_nothing_written()


async def test_a_401_after_the_delete_stores_no_credential_row(
    endpoint: _Endpoint, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _metadata(*_args: Any, **_kwargs: Any) -> Dict[str, Any]:
        endpoints = {f"{name}_endpoint": f"{_ISSUER}/{name}" for name in ("authorization", "token")}
        return {"issuer": _ISSUER, "resource": "https://mcp.example.com/mcp", **endpoints}

    def _unauthorized() -> Any:
        raise McpAuthRequiredError("401", www_authenticate="Bearer")

    monkeypatch.setattr(mcp_discovery_engine, "discover_oauth_metadata", _metadata)

    await _discover_and_delete(endpoint, monkeypatch, _unauthorized)

    endpoint.assert_nothing_written()


def _record_version(db: Database, endpoint_id: str) -> Any:
    surface = _surface()
    return db.record_mcp_discovery_version(
        endpoint_id,
        version_row=surface.to_version_row(),
        capability_rows=surface.to_capability_rows(None),
        change_rows=[],
        discovered_at=_NOW,
    )


_WRITERS: List[Any] = [
    pytest.param(_record_version, id="version"),
    pytest.param(
        lambda db, eid: db.touch_mcp_endpoint_discovery(eid, status="unchanged", discovered_at=_NOW), id="touch"
    ),
    pytest.param(
        lambda db, eid: db.record_mcp_discovery_failure(
            eid,
            discovered_at=_NOW,
            backoff_base_seconds=60,
            backoff_max_seconds=600,
            quarantine_threshold=1,
            quarantine_reason="boom",
        ),
        id="failure",
    ),
    pytest.param(
        lambda db, eid: db.merge_mcp_endpoint_oauth_metadata(eid, {"issuer": _ISSUER}),
        id="oauth-metadata",
    ),
    pytest.param(
        lambda db, eid: db.set_mcp_endpoint_transport_metadata(eid, {"host": "h"}, observed_at=_NOW),
        id="transport-metadata",
    ),
]


@pytest.mark.parametrize("write", _WRITERS)
def test_a_writer_that_races_the_delete_waits_for_it_and_writes_nothing(
    endpoint: _Endpoint, write: Callable[[Database, str], Any]
) -> None:
    deleting = _connect()
    errors: List[BaseException] = []

    def _write() -> None:
        try:
            write(endpoint.db, endpoint.id)
        except BaseException as exc:  # noqa: BLE001 - reported on the test's thread
            errors.append(exc)

    try:
        with deleting.cursor() as cursor:
            cursor.execute(
                "UPDATE apiome.mcp_endpoints SET deleted_at = CURRENT_TIMESTAMP, enabled = false "
                "WHERE id = %s::uuid",
                (endpoint.id,),
            )
        writer = threading.Thread(target=_write, daemon=True)
        writer.start()
        # Long enough for the writer to reach the row the delete holds.
        writer.join(timeout=1.0)
        deleting.commit()
        writer.join(timeout=10.0)
        assert not writer.is_alive()
    finally:
        deleting.close()

    assert errors == []
    endpoint.assert_nothing_written()
