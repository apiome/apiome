"""Preview tokens for private published versions — RCU-61 (#7865).

The Published page used to open a private version with the workspace API key in the URL. It now
exchanges the key for a token that opens that one version for five minutes. These tests hold who can
mint one (a full-access key of the same workspace, in a header) and what one opens.

Database-free: the version lookup and ``validate_api_key`` are stubbed.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import main
from app.main import app
from app.private_preview_token import PREVIEW_TOKEN_TTL_SECONDS, mint_preview_token, verify_preview_token

client = TestClient(app, raise_server_exceptions=False)

KEY = b"k" * 32
NOW = 1_800_000_000.0
MINT = "/v1/preview-token/acme/pets/1.0.0"
VIEWERS = ["schema", "swagger", "arazzo", "json"]


# ----------------------------------------------------------------- the token itself


def test_a_token_opens_its_version_until_it_expires() -> None:
    token, expires_at = mint_preview_token("v1", now=NOW, key=KEY)
    assert expires_at == int(NOW) + PREVIEW_TOKEN_TTL_SECONDS
    assert verify_preview_token(token, "v1", now=NOW, key=KEY)
    assert verify_preview_token(token, "v1", now=expires_at - 1, key=KEY)
    assert not verify_preview_token(token, "v1", now=expires_at, key=KEY)


def test_a_token_opens_no_other_version_and_no_other_server() -> None:
    token, _ = mint_preview_token("v1", now=NOW, key=KEY)
    assert not verify_preview_token(token, "v2", now=NOW, key=KEY)
    assert not verify_preview_token(token, "v1", now=NOW, key=b"x" * 32)


def test_moving_the_expiry_breaks_the_signature() -> None:
    token, expires_at = mint_preview_token("v1", now=NOW, key=KEY)
    forged = f"{expires_at + 3600}.{token.split('.')[1]}"
    assert not verify_preview_token(forged, "v1", now=NOW, key=KEY)


@pytest.mark.parametrize("token", ["", ".", "abc", "1.", "-1.x", "٣.x", "9" * 5000 + ".x", "1800000300.é", "1.\ud800"])
def test_a_malformed_token_is_refused_without_an_error(token: str) -> None:
    assert not verify_preview_token(token, "v1", now=NOW, key=KEY)


# ----------------------------------------------------------------- minting


@pytest.fixture
def version(monkeypatch: pytest.MonkeyPatch) -> Dict[str, Any]:
    """One private published version, and two keys of ``acme`` (``full``, ``narrow``) and one of ``other``."""
    row = {"id": "v1", "visibility": "private", "published": True, "version_id": "1.0.0"}
    keys = {
        "full": {"tenant_slug": "acme", "scopes": ["*"]},
        "narrow": {"tenant_slug": "acme", "scopes": ["diff:read"]},
        "foreign": {"tenant_slug": "other", "scopes": ["*"]},
    }

    def lookup(tenant: str, project: str, label: str) -> Optional[Dict[str, Any]]:
        return row if (tenant, project, label) == ("acme", "pets", "1.0.0") else None

    monkeypatch.setattr(main.db, "get_version_by_slugs", lookup, raising=False)
    monkeypatch.setattr(main.db, "validate_api_key", keys.get, raising=False)
    return row


def test_a_full_access_key_mints_a_token_for_the_version(version: Dict[str, Any]) -> None:
    response = client.post(MINT, headers={"X-API-Key": "full"})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == {"token", "expires_at"}
    assert "full" not in body["token"]
    assert verify_preview_token(body["token"], "v1")


@pytest.mark.parametrize(
    ("headers", "status"),
    [({}, 401), ({"X-API-Key": "unknown"}, 401), ({"X-API-Key": "foreign"}, 401), ({"X-API-Key": "narrow"}, 403)],
    ids=["no key", "unknown key", "another workspace's key", "restricted key"],
)
@pytest.mark.parametrize("visibility", ["private", "public"])
def test_nobody_else_mints_one(
    version: Dict[str, Any], visibility: str, headers: Dict[str, str], status: int
) -> None:
    version["visibility"] = visibility
    assert client.post(MINT, headers=headers).status_code == status


def test_the_key_is_not_read_from_the_url(version: Dict[str, Any]) -> None:
    assert client.post(MINT, params={"api_key": "full"}).status_code == 401


def test_an_unknown_or_unpublished_version_gets_no_token(version: Dict[str, Any]) -> None:
    assert client.post("/v1/preview-token/acme/pets/9.9.9", headers={"X-API-Key": "full"}).status_code == 404
    version["published"] = False
    assert client.post(MINT, headers={"X-API-Key": "full"}).status_code == 403


# ----------------------------------------------------------------- opening a viewer


class _PastTheGuard(HTTPException):
    """Raised by the stubbed content read, so a test sees that the access check let the request by."""

    def __init__(self) -> None:
        super().__init__(status_code=418)


@pytest.fixture
def content(monkeypatch: pytest.MonkeyPatch) -> None:
    def reached(*_args: Any, **_kwargs: Any) -> None:
        raise _PastTheGuard()

    monkeypatch.setattr(main.db, "get_spec_snapshot", reached, raising=False)
    monkeypatch.setattr(main.db, "get_classes_for_version", reached, raising=False)
    monkeypatch.setattr(main, "revision_openapi", reached)


@pytest.mark.parametrize("viewer", VIEWERS)
def test_every_viewer_takes_the_token(version: Dict[str, Any], content: None, viewer: str) -> None:
    token, _ = mint_preview_token("v1")
    url = f"/v1/{viewer}/acme/pets/1.0.0"
    assert client.get(url).status_code == 401
    assert client.get(url, params={"preview_token": token}).status_code == 418


@pytest.mark.parametrize("viewer", VIEWERS)
def test_every_viewer_refuses_an_expired_or_foreign_token(
    version: Dict[str, Any], content: None, viewer: str
) -> None:
    expired, _ = mint_preview_token("v1", now=NOW - 10**9)
    foreign, _ = mint_preview_token("v2")
    for token in (expired, foreign, "junk"):
        response = client.get(f"/v1/{viewer}/acme/pets/1.0.0", params={"preview_token": token})
        assert response.status_code == 401
        assert "preview link has expired" in response.json()["detail"]


def test_a_token_does_not_open_an_unpublished_version(version: Dict[str, Any], content: None) -> None:
    version["published"] = False
    token, _ = mint_preview_token("v1")
    assert client.get("/v1/schema/acme/pets/1.0.0", params={"preview_token": token}).status_code == 403


def test_the_swagger_page_sends_no_referrer(version: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """The page loads its scripts from a CDN: its URL must not travel with those requests."""
    monkeypatch.setattr(main, "revision_openapi", lambda *a, **k: {"openapi": "3.1.0"})
    token, _ = mint_preview_token("v1")
    response = client.get("/v1/swagger/acme/pets/1.0.0", params={"preview_token": token})
    assert response.status_code == 200
    assert response.headers["referrer-policy"] == "no-referrer"
