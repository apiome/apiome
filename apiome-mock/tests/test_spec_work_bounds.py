"""Spec-driven synthesis and validation run off the event loop under a deadline (RMK-2, #7726)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from app.mock_routing import extract_operations
from fastapi.testclient import TestClient

from apiome_mock import bounded_work
from apiome_mock.bounded_work import SpecWorkTimeoutError, run_spec_work
from apiome_mock.spec_cache import SpecCache
from apiome_mock.spec_loader import CompiledSpec

BASE = "/demo/hostile/1.0.0"

#: A spec a hostile tenant could publish: a backtracking query pattern, a huge ``minItems`` and a
#: cyclic required ``$ref`` in a schema-only response.
HOSTILE_SPEC: dict[str, Any] = {
    "openapi": "3.1.0",
    "info": {"title": "Hostile", "version": "1.0.0"},
    "paths": {
        "/codes": {
            "get": {
                "parameters": [
                    {"name": "code", "in": "query", "schema": {"type": "string", "pattern": "^(a+)+$"}},
                ],
                "responses": {"200": {"description": "ok", "content": {"application/json": {"example": {"ok": True}}}}},
            }
        },
        "/trees": {
            "get": {
                "responses": {
                    "200": {
                        "description": "ok",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["many", "tree", "text"],
                                    "properties": {
                                        "many": {
                                            "type": "array",
                                            "minItems": 100_000_000,
                                            "items": {"type": "integer"},
                                        },
                                        "tree": {"$ref": "#/components/schemas/Node"},
                                        "text": {"type": "string", "minLength": 10_000_000_000},
                                    },
                                }
                            }
                        },
                    }
                }
            }
        },
    },
    "components": {
        "schemas": {
            "Node": {
                "type": "object",
                "required": ["left", "right"],
                "properties": {
                    "left": {"$ref": "#/components/schemas/Node"},
                    "right": {"$ref": "#/components/schemas/Node"},
                },
            }
        }
    },
}


def _compiled() -> CompiledSpec:
    return CompiledSpec(
        revision_id=uuid4(),
        tenant_slug="demo",
        project_slug="hostile",
        version_label="1.0.0",
        updated_at=datetime.now(timezone.utc),
        spec=HOSTILE_SPEC,
        operations=tuple(extract_operations(HOSTILE_SPEC)),
    )


@pytest.fixture
def mock_client(monkeypatch: pytest.MonkeyPatch, mock_pool: object) -> Iterator[TestClient]:
    monkeypatch.setenv("APIOME_MOCK_DATABASE_URL", "postgresql://localhost/db")
    monkeypatch.setenv("APIOME_MOCK_RATE_LIMIT_ENABLED", "false")
    from apiome_mock.settings import get_settings

    get_settings.cache_clear()
    from apiome_mock.server import create_app

    with (
        patch("apiome_mock.server.create_async_pool", return_value=mock_pool),
        patch("apiome_mock.server.resolve_limits_for_tenant", new=AsyncMock(return_value=None)),
        patch("apiome_mock.server.record_mock_request"),
        patch("apiome_mock.handler.get_mock_access_status", new=AsyncMock(return_value="ok")),
        patch("apiome_mock.handler.load_compiled_spec", new=AsyncMock(return_value=_compiled())),
    ):
        app = create_app()
        app.state.db_pool = mock_pool
        app.state.spec_cache = SpecCache(max_entries=8, ttl_seconds=300.0)
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client
    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# run_spec_work
# ---------------------------------------------------------------------------


def test_run_spec_work_returns_the_result_from_a_worker_thread() -> None:
    import threading

    loop_thread = threading.get_ident()
    result = asyncio.run(run_spec_work(threading.get_ident))
    assert result != loop_thread


def test_run_spec_work_raises_after_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bounded_work, "SPEC_WORK_TIMEOUT_SECONDS", 0.05)
    with pytest.raises(SpecWorkTimeoutError, match="did not finish"):
        asyncio.run(run_spec_work(time.sleep, 0.5))


# ---------------------------------------------------------------------------
# Over HTTP
# ---------------------------------------------------------------------------


def test_a_backtracking_query_pattern_does_not_stall_the_request(mock_client: TestClient) -> None:
    started = time.monotonic()
    response = mock_client.get(f"{BASE}/codes", params={"code": "a" * 40 + "!"})
    assert time.monotonic() - started < 5.0
    # The unsafe pattern is not enforced, so the request is served.
    assert response.status_code == 200, response.text


def test_a_hostile_schema_only_response_is_bounded(mock_client: TestClient) -> None:
    started = time.monotonic()
    response = mock_client.get(f"{BASE}/trees")
    assert time.monotonic() - started < 10.0
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["many"]) <= 5
    assert len(body["text"]) <= 4096


def test_synthesis_past_the_deadline_answers_503(mock_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bounded_work, "SPEC_WORK_TIMEOUT_SECONDS", 0.05)

    def _slow(*_args: Any, **_kwargs: Any) -> Any:
        time.sleep(0.5)
        raise AssertionError("not reached by the caller")

    with patch("apiome_mock.handler.resolve_response_body", new=_slow):
        response = mock_client.get(f"{BASE}/trees")
    assert response.status_code == 503
    assert response.headers["content-type"] == "application/problem+json"
    assert "spec-work-timeout" in response.json()["type"]


def test_validation_past_the_deadline_answers_503(mock_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bounded_work, "SPEC_WORK_TIMEOUT_SECONDS", 0.05)

    def _slow(*_args: Any, **_kwargs: Any) -> Any:
        time.sleep(0.5)
        return None

    with patch("apiome_mock.request_validator._validate_operation_request", new=_slow):
        response = mock_client.get(f"{BASE}/codes", params={"code": "aaa"})
    assert response.status_code == 503
    assert "spec-work-timeout" in response.json()["type"]
