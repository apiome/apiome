"""The project, version and class routes refuse a request that carries no credentials (#7889)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


@pytest.mark.parametrize(
    "method, path",
    [
        ("GET", "/v1/projects/acme"),
        ("GET", "/v1/projects/acme/p1"),
        ("GET", "/v1/projects/acme/by-slug/pets"),
        ("POST", "/v1/projects/acme"),
        ("PUT", "/v1/projects/acme/p1"),
        ("DELETE", "/v1/projects/acme/p1"),
        ("POST", "/v1/projects/acme/p1/restore"),
        ("GET", "/v1/versions/acme/p1"),
        ("GET", "/v1/versions/acme/p1/v1"),
        ("GET", "/v1/versions/acme/sunset-timeline"),
        ("POST", "/v1/versions/acme/p1"),
        ("POST", "/v1/versions/acme/p1/fork"),
        ("POST", "/v1/versions/acme/p1/compatibility"),
        ("PUT", "/v1/versions/acme/p1/v1"),
        ("DELETE", "/v1/versions/acme/p1/v1"),
        ("POST", "/v1/versions/acme/p1/v1/publish"),
        ("POST", "/v1/versions/acme/p1/v1/unpublish"),
        ("GET", "/v1/classes/acme"),
        ("GET", "/v1/classes/acme/c1"),
        ("GET", "/v1/classes/acme/c1/properties"),
        ("POST", "/v1/classes/acme"),
        ("PUT", "/v1/classes/acme/c1"),
        ("DELETE", "/v1/classes/acme/c1"),
    ],
)
def test_no_credentials_is_a_401(method: str, path: str) -> None:
    body = {} if method in ("POST", "PUT") else None
    response = client.request(method, path, json=body)
    assert response.status_code == 401, response.text
    assert "Authentication required" in response.json()["detail"]
