"""Body-size cap and early internal-token gate (#7729, RMK-5)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from apiome_mock.body_limit import BodyLimitMiddleware, InternalRoute

TOKEN = "s3cret"


def _app(limit: int = 1024, token: str | None = TOKEN) -> tuple[FastAPI, dict[str, int]]:
    """A tiny app that counts how many times its handlers ran (i.e. read a body)."""
    reads = {"n": 0}
    app = FastAPI()

    @app.post("/echo")
    async def echo(request: Request) -> dict[str, int]:
        reads["n"] += 1
        return {"size": len(await request.body())}

    @app.post("/__sandbox__")
    async def sandbox(payload: dict[str, Any]) -> dict[str, int]:
        reads["n"] += 1
        return {"keys": len(payload)}

    app.add_middleware(
        BodyLimitMiddleware,
        max_body_bytes=limit,
        internal_routes={"/__sandbox__": InternalRoute("disabled", 4096)},
        internal_token=lambda: token,
    )
    return app, reads


def test_small_body_passes() -> None:
    app, _ = _app()
    assert TestClient(app).post("/echo", content=b"x" * 100).json() == {"size": 100}


def test_declared_oversize_refused_before_reading() -> None:
    app, reads = _app()
    response = TestClient(app).post("/echo", content=b"x" * 2000)
    assert response.status_code == 413
    assert response.headers["content-type"].startswith("application/problem+json")
    assert reads["n"] == 0


def test_streamed_oversize_refused_without_content_length() -> None:
    app, _ = _app()

    def chunks() -> Any:
        for _ in range(10):
            yield b"x" * 300

    response = TestClient(app).post("/echo", content=chunks())
    assert response.status_code == 413


def test_exact_limit_allowed() -> None:
    app, _ = _app(limit=1024)
    assert TestClient(app).post("/echo", content=b"x" * 1024).status_code == 200


def test_internal_route_unauthenticated_never_parses_body() -> None:
    app, reads = _app()
    client = TestClient(app)
    assert client.post("/__sandbox__", content=b"not json at all").status_code == 401
    assert client.post("/__sandbox__", headers={"X-Internal-Service-Token": "nope"}, content=b"{").status_code == 403
    assert reads["n"] == 0


def test_internal_route_disabled_without_token() -> None:
    app, _ = _app(token=None)
    assert TestClient(app).post("/__sandbox__", json={}).status_code == 503


def test_internal_route_non_ascii_token_is_403_not_500() -> None:
    app, _ = _app()
    response = TestClient(app).post(
        "/__sandbox__", headers={"X-Internal-Service-Token": "é".encode("latin-1")}, json={}
    )
    assert response.status_code == 403


def test_internal_route_valid_token_and_own_limit() -> None:
    app, _ = _app()
    client = TestClient(app)
    ok = client.post("/__sandbox__", headers={"X-Internal-Service-Token": TOKEN}, json={"a": "x" * 2000})
    assert ok.status_code == 200  # larger than the ordinary 1024 limit, under the route's 4096
    big = client.post("/__sandbox__", headers={"X-Internal-Service-Token": TOKEN}, json={"a": "x" * 5000})
    assert big.status_code == 413


@pytest.mark.parametrize("limit", [1024])
def test_portable_runtime_applies_the_limit(limit: int) -> None:
    from apiome_mock.portable_config import PortableSettings

    assert PortableSettings.isolated(bundle="x").max_request_body_bytes == 1_048_576
