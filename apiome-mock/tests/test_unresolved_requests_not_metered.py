"""Requests that resolve no version are never metered or audited (#7728, RMK-4)."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from app.mock_routing import extract_operations
from fastapi.testclient import TestClient

from apiome_mock import guard
from apiome_mock.spec_cache import SpecCache
from apiome_mock.spec_loader import CompiledSpec

SPEC = {
    "openapi": "3.1.0",
    "info": {"title": "T", "version": "1"},
    "paths": {"/pets": {"get": {"responses": {"200": {"description": "ok"}}}}},
}


def _compiled() -> CompiledSpec:
    return CompiledSpec(
        revision_id=uuid4(),
        tenant_slug="demo",
        project_slug="petstore",
        version_label="1.0.0",
        updated_at=datetime.now(timezone.utc),
        spec=SPEC,
        operations=tuple(extract_operations(SPEC)),
    )


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch, mock_pool: object):
    """A client whose tenant exists (limits resolve) and whose recorder is observable."""
    monkeypatch.setenv("APIOME_MOCK_DATABASE_URL", "postgresql://localhost/db")
    monkeypatch.setenv("APIOME_MOCK_RATE_LIMIT_ENABLED", "false")
    from apiome_mock.settings import get_settings

    get_settings.cache_clear()
    from apiome_mock.server import create_app

    limits = SimpleNamespace(tenant_id=uuid4(), capture_allowed=())
    record = MagicMock()
    with (
        patch("apiome_mock.server.create_async_pool", return_value=mock_pool),
        patch("apiome_mock.guard.resolve_tenant_limits", new=AsyncMock(return_value=limits)),
        patch("apiome_mock.server.record_mock_request", new=record),
    ):
        app = create_app()
        app.state.db_pool = mock_pool
        app.state.spec_cache = SpecCache(max_entries=8, ttl_seconds=300.0)
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client, record
    get_settings.cache_clear()


def test_unknown_project_is_not_recorded(harness) -> None:
    client, record = harness
    with patch("apiome_mock.handler.get_mock_access_status", new=AsyncMock(return_value="missing")):
        response = client.get("/demo/junk/v9/x/y")
    assert response.status_code == 404
    record.assert_not_called()


def test_compiled_spec_missing_is_not_recorded(harness) -> None:
    client, record = harness
    with (
        patch("apiome_mock.handler.get_mock_access_status", new=AsyncMock(return_value="ok")),
        patch("apiome_mock.handler.load_compiled_spec", new=AsyncMock(return_value=None)),
    ):
        response = client.get("/demo/junk/v9/pets")
    assert response.status_code == 404
    record.assert_not_called()


def test_resolved_version_is_recorded_under_stored_slugs(harness) -> None:
    client, record = harness
    with (
        patch("apiome_mock.handler.get_mock_access_status", new=AsyncMock(return_value="ok")),
        patch("apiome_mock.handler.load_compiled_spec", new=AsyncMock(return_value=_compiled())),
    ):
        response = client.get("/demo/PetStore/1.0.0/pets")
    assert response.status_code == 200
    record.assert_called_once()
    assert record.call_args.kwargs["project"] == "petstore"
    assert record.call_args.kwargs["version"] == "1.0.0"


def test_resolved_version_404_on_unknown_operation_is_still_counted(harness) -> None:
    client, record = harness
    with (
        patch("apiome_mock.handler.get_mock_access_status", new=AsyncMock(return_value="ok")),
        patch("apiome_mock.handler.load_compiled_spec", new=AsyncMock(return_value=_compiled())),
    ):
        response = client.get("/demo/petstore/1.0.0/nope")
    assert response.status_code == 404
    record.assert_called_once()


def test_probes_use_an_address_keyed_bucket(harness, monkeypatch: pytest.MonkeyPatch) -> None:
    client, record = harness
    from apiome_mock.settings import get_settings

    monkeypatch.setenv("APIOME_MOCK_RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("APIOME_MOCK_UNKNOWN_TENANT_RPS", "1")
    get_settings.cache_clear()
    monkeypatch.setattr(guard, "_limiter", guard.TokenBucketRateLimiter())
    statuses = []
    with (
        patch("apiome_mock.guard.enforce_mock_limits", new=AsyncMock(return_value=None)),
        patch("apiome_mock.handler.get_mock_access_status", new=AsyncMock(return_value="missing")),
    ):
        for i in range(5):
            statuses.append(client.get(f"/demo/junk{i}/v{i}/x").status_code)
    assert statuses[0] == 404
    assert 429 in statuses
    record.assert_not_called()
