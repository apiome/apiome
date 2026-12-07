"""Restricted-scope API keys on the optional-auth routes — RCH-4 (#7527).

``resolve_optional_tenant_member_auth`` (the Browse member slice and the MCP registry) and
``validate_private_access`` (the private-version document routes) validated an API key row and
returned without consulting its scopes, so a key minted for one narrow job — ``usage:ingest`` for a
Collector, ``diff:read`` for CI — read every private project and spec in the workspace. Both now
apply the machine-key scope allowlist: none of these routes is on it, so only a full-access key
passes.

Database-free: ``validate_api_key`` is stubbed.
"""

from __future__ import annotations

from typing import Any, Dict, List
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import auth, main
from app.main import app

client = TestClient(app, raise_server_exceptions=False)

#: The scopes a restricted machine key can hold (``auth.API_KEY_SCOPE_*``), one per row.
RESTRICTED: List[List[str]] = [
    ["usage:ingest"],
    ["diff:read"],
    ["lint:read"],
    ["registry:read"],
    ["pact:read", "pact:publish"],
]


def _key(scopes: Any, tenant_slug: str = "acme") -> Dict[str, Any]:
    return {"tenant_slug": tenant_slug, "scopes": scopes, "created_by_user_id": None}


class _Request:
    """The two attributes the scope allowlist reads."""

    def __init__(self, path: str, method: str = "GET") -> None:
        self.method = method
        self.url = type("Url", (), {"path": path})()


BROWSE = _Request("/v1/browse/tenants/acme/projects")
SPEC = _Request("/v1/schema/acme/pets/1.0.0")
PRIVATE = {"visibility": "private"}


# ----------------------------------------------------------------- the Browse / registry helper


@pytest.mark.parametrize("scopes", RESTRICTED, ids=lambda s: ",".join(s))
def test_member_auth_refuses_a_restricted_key(scopes: List[str]) -> None:
    with patch.object(auth.db, "validate_api_key", return_value=_key(scopes)):
        with pytest.raises(HTTPException) as exc:
            auth.resolve_optional_tenant_member_auth("acme", authorization=None, x_api_key="k", request=BROWSE)
    assert exc.value.status_code == 403
    assert "scope" in exc.value.detail and "full access" in exc.value.detail


@pytest.mark.parametrize("scopes", [["*"], ["*", "usage:ingest"], None])
def test_member_auth_admits_a_full_access_key(scopes: Any) -> None:
    with patch.object(auth.db, "validate_api_key", return_value=_key(scopes)):
        assert (
            auth.resolve_optional_tenant_member_auth("acme", authorization=None, x_api_key="k", request=BROWSE) is True
        )


def test_member_auth_still_refuses_another_tenants_key_first() -> None:
    with patch.object(auth.db, "validate_api_key", return_value=_key(["*"], "other")):
        with pytest.raises(HTTPException) as exc:
            auth.resolve_optional_tenant_member_auth("acme", authorization=None, x_api_key="k", request=BROWSE)
    assert exc.value.status_code == 403 and "tenant" in exc.value.detail


def test_member_auth_without_credentials_is_still_the_public_slice() -> None:
    assert auth.resolve_optional_tenant_member_auth("acme", authorization=None, x_api_key=None, request=BROWSE) is False


# ----------------------------------------------------------------- the private document routes


@pytest.mark.parametrize("scopes", RESTRICTED, ids=lambda s: ",".join(s))
def test_private_access_refuses_a_restricted_key(scopes: List[str]) -> None:
    with patch.object(main.db, "validate_api_key", return_value=_key(scopes)):
        with pytest.raises(HTTPException) as exc:
            main.validate_private_access(PRIVATE, "acme", "k", SPEC)
    assert exc.value.status_code == 403


def test_private_access_admits_a_full_access_key() -> None:
    with patch.object(main.db, "validate_api_key", return_value=_key(["*"])):
        main.validate_private_access(PRIVATE, "acme", "k", SPEC)


def test_private_access_needs_no_key_for_a_public_version() -> None:
    main.validate_private_access({"visibility": "public"}, "acme", None, SPEC)


# ----------------------------------------------------------------- through the real routes


def _stub_version(monkeypatch: pytest.MonkeyPatch) -> None:
    version = {"id": "v1", "visibility": "private", "published": True, "version_id": "1.0.0"}
    monkeypatch.setattr(main.db, "get_version_by_slugs", lambda *a, **k: version, raising=False)
    monkeypatch.setattr(main.db, "get_published_version_by_slugs", lambda *a, **k: version, raising=False)


_DOCUMENT_URLS = [
    "/v1/schema/acme/pets/1.0.0",
    "/v1/swagger/acme/pets/1.0.0",
    "/v1/arazzo/acme/pets/1.0.0",
    "/v1/json/acme/pets/1.0.0",
    "/v1/schema/acme/pets/1.0.0/Pet",
    "/v1/arazzo/acme/pets/1.0.0/Pet",
    "/v1/json/acme/pets/1.0.0/Pet",
]


def _takes_api_key_query(url: str) -> bool:
    """Whether the route that serves ``url`` also accepts the key as ``?api_key=``."""
    for route in app.routes:
        match = getattr(route, "path_regex", None)
        if match is not None and match.match(url) and "GET" in getattr(route, "methods", ()):
            return any(p.name == "api_key" for p in route.dependant.query_params)
    raise AssertionError(f"no route serves {url}")


@pytest.mark.parametrize("url", _DOCUMENT_URLS)
def test_a_usage_ingest_key_cannot_read_a_private_document(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    """Header and ``?api_key=`` alike: the answer is 403 (or 404 for a class the stub lacks), never 200."""
    _stub_version(monkeypatch)
    attempts: List[Dict[str, Any]] = [{"headers": {"X-API-Key": "k"}}]
    if _takes_api_key_query(url):
        attempts.append({"params": {"api_key": "k"}})
    with patch.object(main.db, "validate_api_key", return_value=_key(["usage:ingest"])):
        for sent in attempts:
            response = client.get(url, **sent)
            assert response.status_code in (403, 404), (url, sent, response.status_code, response.text[:200])


@pytest.mark.parametrize("url", _DOCUMENT_URLS[:5])
def test_the_same_routes_pass_the_guard_for_a_full_access_key(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    """The refusal above is the scope, not a broken stub: a full-access key gets past the access check."""
    _stub_version(monkeypatch)
    seen: List[str] = []

    def spy(row: Dict[str, Any], request: Any) -> None:
        seen.append(row["tenant_slug"])

    monkeypatch.setattr(main, "enforce_api_key_row_scopes", spy)
    with patch.object(main.db, "validate_api_key", return_value=_key(["*"])):
        response = client.get(url, headers={"X-API-Key": "k"})
    assert seen == ["acme"], (url, response.status_code, response.text[:200])


def test_a_usage_ingest_key_is_403_on_the_browse_member_slice() -> None:
    with (
        patch("app.browse_public_routes.db.get_tenant_row_by_slug", return_value={"id": "t1"}),
        patch.object(auth.db, "validate_api_key", return_value=_key(["usage:ingest"])),
    ):
        response = client.get("/v1/browse/tenants/acme/projects", headers={"X-API-Key": "k"})
    assert response.status_code == 403
    assert "scope" in response.json()["detail"]


def test_a_usage_ingest_key_is_403_on_the_mcp_registry() -> None:
    with (
        patch.object(auth.db, "validate_api_key", return_value=_key(["usage:ingest"])),
        patch("app.mcp_registry_routes.db.validate_api_key", return_value=_key(["usage:ingest"])),
    ):
        response = client.get("/v1/tenants/acme/mcp-registry/v0.1/servers", headers={"X-API-Key": "k"})
    assert response.status_code == 403
