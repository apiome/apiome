"""The check budget, body limit and counter of the Contracts check routes — SCT-1.4 (#7377).

Exercised on a toy route that uses the helpers the way SCT-2.5's ``POST …/contracts/check`` will:
the body is read through :func:`read_contract_check_body`, the budget is counted per workspace, and
the check is counted, not audited.
"""

from __future__ import annotations

from typing import Iterator

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.config import settings
from app.contracts_limits import (
    CODE_CHECK_RATE_LIMITED,
    CODE_CHECK_TOO_LARGE,
    OTHER,
    check_counts,
    count_contract_check,
    enforce_contract_check_budget,
    read_contract_check_body,
    reset_contract_check_state,
)


def _app() -> FastAPI:
    toy = FastAPI()

    @toy.post("/v1/tenants/{tenant}/contracts/check")
    def check(tenant: str, raw: bytes = Depends(read_contract_check_body)) -> dict:
        enforce_contract_check_budget(tenant)
        count_contract_check("check", "ok", exchanges=1)
        return {"bytes": len(raw)}

    return toy


@pytest.fixture
def client(monkeypatch) -> Iterator[TestClient]:
    reset_contract_check_state()
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_window_seconds", 60)
    monkeypatch.setattr(settings, "contracts_check_rate_limit_per_minute", 2)
    monkeypatch.setattr(settings, "contracts_check_max_bytes", 64)
    yield TestClient(_app())
    reset_contract_check_state()


def test_the_defaults() -> None:
    fresh = type(settings)()
    assert fresh.contracts_check_rate_limit_per_minute == 60
    assert fresh.contracts_check_max_bytes == 20 * 1024 * 1024


def test_a_workspace_spends_its_budget_then_gets_429(client: TestClient) -> None:
    assert client.post("/v1/tenants/acme/contracts/check", content=b"{}").status_code == 200
    assert client.post("/v1/tenants/acme/contracts/check", content=b"{}").status_code == 200
    refused = client.post("/v1/tenants/acme/contracts/check", content=b"{}")
    assert refused.status_code == 429
    assert refused.json()["detail"]["code"] == CODE_CHECK_RATE_LIMITED
    assert int(refused.headers["Retry-After"]) >= 1
    # Another workspace has its own budget.
    assert client.post("/v1/tenants/globex/contracts/check", content=b"{}").status_code == 200
    assert check_counts() == {"check": {"ok": 3, "rate-limited": 1}}


def test_the_budget_is_off_when_rate_limiting_is(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    for _ in range(5):
        assert client.post("/v1/tenants/acme/contracts/check", content=b"{}").status_code == 200


def test_a_body_over_the_limit_is_refused_with_413(client: TestClient) -> None:
    refused = client.post("/v1/tenants/acme/contracts/check", content=b"x" * 65)
    assert refused.status_code == 413
    assert refused.json()["detail"]["code"] == CODE_CHECK_TOO_LARGE
    assert "64 bytes" in refused.json()["detail"]["message"]
    assert client.post("/v1/tenants/acme/contracts/check", content=b"x" * 64).status_code == 200


def test_a_declared_length_over_the_limit_is_refused_before_reading(client: TestClient) -> None:
    refused = client.post(
        "/v1/tenants/acme/contracts/check", content=b"{}", headers={"Content-Length": "100000"}
    )
    assert refused.status_code == 413


def test_a_streamed_body_over_the_limit_is_refused(client: TestClient) -> None:
    def chunks() -> Iterator[bytes]:
        for _ in range(10):
            yield b"x" * 10

    assert client.post("/v1/tenants/acme/contracts/check", content=chunks()).status_code == 413


def test_tags_outside_the_vocabulary_are_folded() -> None:
    reset_contract_check_state()
    count_contract_check("check-trace", "invalid")
    count_contract_check("tenant-acme", "secret-body")
    count_contract_check("cases-from", "ok", exchanges=-5)
    assert check_counts() == {
        "cases-from": {"ok": 1},
        "check-trace": {"invalid": 1},
        OTHER: {OTHER: 1},
    }
    reset_contract_check_state()
    assert check_counts() == {}
