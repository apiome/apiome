"""Tests for resolving a tenant given as a UUID to the slug REST routes take (RCC-15, #7680)."""

from __future__ import annotations

from pathlib import Path

import click
import pytest
from pytest_httpx import HTTPXMock
from typer.testing import CliRunner

from apiome_cli.client import browse_scope, tenant_scope
from apiome_cli.client.http import RestClient
from apiome_cli.config import CliSettings
from apiome_cli.exit_codes import EXIT_SUCCESS, EXIT_USAGE
from apiome_cli.main import app

runner = CliRunner()

_BASE = "http://localhost:8000"
_TENANTS_ME = f"{_BASE}/v1/tenants/me"
_FIRST_PAGE = f"{_TENANTS_ME}?offset=0&limit=100"
_ACME = {"id": "11111111-1111-4111-8111-111111111111", "slug": "acme-corp"}
_GLOBEX = {"id": "2222abcd-2222-4222-8222-222222222222", "slug": "globex"}
_UNKNOWN_ID = "99999999-9999-4999-8999-999999999999"


def _settings(tenant: str | None) -> CliSettings:
    """CLI settings with an API key and the given configured tenant."""
    return CliSettings(base_url=_BASE, api_key="test-key", tenant_id=tenant)


def _resolve(tenant: str | None) -> str | None:
    """Resolve a configured tenant the way every tenant-scoped command does."""
    settings = _settings(tenant)
    return tenant_scope.resolve_tenant_slug(settings, RestClient(settings))


def _resolve_override(configured: str | None, override: str | None) -> str:
    """Resolve a command's own ``--tenant`` against a configured tenant."""
    settings = _settings(configured)
    return browse_scope.resolve_tenant_slug(settings, RestClient(settings), tenant_override=override)


def _mock_memberships(httpx_mock: HTTPXMock, *items: dict[str, str]) -> None:
    """Answer the membership list; any other request fails the test."""
    httpx_mock.add_response(url=_FIRST_PAGE, json={"items": list(items), "total": len(items)})


@pytest.mark.parametrize("ref", [_GLOBEX["id"], _GLOBEX["id"].upper(), f"  {_GLOBEX['id']}  "])
def test_uuid_matches_the_membership_id(httpx_mock: HTTPXMock, ref: str) -> None:
    """The slug comes from the list itself, with no request per membership."""
    _mock_memberships(httpx_mock, _ACME, _GLOBEX)
    assert _resolve(ref) == "globex"
    assert len(httpx_mock.get_requests()) == 1


def test_uuid_on_a_later_page_is_found(httpx_mock: HTTPXMock) -> None:
    """A caller with more than one page of memberships can use any of them."""
    httpx_mock.add_response(
        url=_FIRST_PAGE,
        json={"items": [_ACME], "total": 2, "has_more": True, "next_cursor": "c2"},
    )
    httpx_mock.add_response(
        url=f"{_TENANTS_ME}?cursor=c2&limit=100",
        json={"items": [_GLOBEX], "total": 2, "has_more": False},
    )
    assert _resolve(_GLOBEX["id"]) == "globex"


@pytest.mark.parametrize("memberships", [[], [_ACME], [_ACME, _GLOBEX], [{"id": _UNKNOWN_ID}]])
def test_unknown_uuid_is_refused(
    httpx_mock: HTTPXMock, capsys: pytest.CaptureFixture[str], memberships: list[dict[str, str]]
) -> None:
    """A wrong UUID never falls back to another tenant, even the caller's only one."""
    _mock_memberships(httpx_mock, *memberships)
    with pytest.raises(click.exceptions.Exit) as exc:
        _resolve(_UNKNOWN_ID)
    assert exc.value.exit_code == EXIT_USAGE
    assert "tenant was not found" in capsys.readouterr().err


def test_slug_and_missing_tenant_need_no_request() -> None:
    """Only a UUID needs the server."""
    assert _resolve("Acme Corp") == "acme-corp"
    assert _resolve(None) is None


def test_override_uuid_wins_over_the_configured_tenant(httpx_mock: HTTPXMock) -> None:
    """``--tenant <uuid>`` resolves itself, not the configured tenant."""
    _mock_memberships(httpx_mock, _ACME, _GLOBEX)
    assert _resolve_override("acme-corp", _GLOBEX["id"]) == "globex"


def test_override_slug_and_fallback_to_the_configured_tenant() -> None:
    """A slug override is used as is; a blank or absent one means the configured tenant."""
    assert _resolve_override("acme-corp", "Globex") == "globex"
    assert _resolve_override("acme-corp", "  ") == "acme-corp"
    assert _resolve_override("acme-corp", None) == "acme-corp"


def test_projects_list_with_a_tenant_uuid(httpx_mock: HTTPXMock, monkeypatch: pytest.MonkeyPatch) -> None:
    """The ticket's command: ``apiome --tenant <uuid> projects list``."""
    monkeypatch.setenv("APIOME_API_KEY", "test-key")
    monkeypatch.setenv("APIOME_BASE_URL", _BASE)
    _mock_memberships(httpx_mock, _ACME, _GLOBEX)
    httpx_mock.add_response(url=f"{_BASE}/v1/projects/globex", json=[])
    result = runner.invoke(app, ["--tenant", _GLOBEX["id"], "projects", "list"])
    assert result.exit_code == EXIT_SUCCESS, result.output


def test_spec_export_reads_the_override_tenant(
    httpx_mock: HTTPXMock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``spec export --tenant <uuid>`` exports from that tenant, not the configured one."""
    monkeypatch.setenv("APIOME_API_KEY", "test-key")
    monkeypatch.setenv("APIOME_BASE_URL", _BASE)
    monkeypatch.setenv("APIOME_TENANT_ID", "acme-corp")
    project_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    version_id = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    _mock_memberships(httpx_mock, _ACME, _GLOBEX)
    httpx_mock.add_response(
        url=f"{_BASE}/v1/projects/globex/{project_id}", json={"id": project_id, "slug": "payments"}
    )
    httpx_mock.add_response(
        url=f"{_BASE}/v1/versions/globex/{project_id}/{version_id}", json={"id": version_id, "slug": "1.0.0"}
    )
    httpx_mock.add_response(url=f"{_BASE}/v1/schema/globex/payments/1.0.0", content=b"{}")
    out = tmp_path / "openapi.json"
    args = ["spec", "export", "--project", project_id, "--version", version_id]
    result = runner.invoke(app, [*args, "--tenant", _GLOBEX["id"], "--output", str(out)])
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert out.read_bytes() == b"{}"
