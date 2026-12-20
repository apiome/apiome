"""Every list command reads past the server's first page (RCC-18, #7683).

apiome-rest pages its lists (200 versions, 1,000 of most others) and says so in the
``X-Has-More`` / ``X-Next-Cursor`` headers, or in the envelope. Here each command gets one row per
page, and what it needs is on the second. ``projects export`` is in ``test_projects_export.py``.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from pytest_httpx import HTTPXMock
from typer.testing import CliRunner, Result

from apiome_cli.client.http import RestClient
from apiome_cli.client.pact_broker_connection import BrokerConnection
from apiome_cli.commands import pact_record
from apiome_cli.config import CliSettings
from apiome_cli.exit_codes import EXIT_DELETE_REFUSED, EXIT_SUCCESS, EXIT_TAG_EXISTS
from apiome_cli.main import app
from apiome_cli.pact_record import MockTarget

runner = CliRunner()

_ENV = {
    "APIOME_API_KEY": "obj_test_key",
    "APIOME_BASE_URL": "http://localhost:8000",
    "APIOME_TENANT_ID": "acme",
}
_HOST = "http://localhost:8000/v1"
_TENANT = f"{_HOST}/tenants/acme"
_PROJECT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
_OTHER_PROJECT = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
_V1 = "11111111-1111-4111-8111-111111111111"
_V2 = "22222222-2222-4222-8222-222222222222"
_ENDPOINT = "33333333-3333-4333-8333-333333333333"

_VERSION_1 = {"id": _V1, "version_id": "1.0.0", "published": True, "created_at": "2026-10-01T00:00:00Z"}
_VERSION_2 = {"id": _V2, "version_id": "2.0.0", "published": False, "created_at": "2026-10-02T00:00:00Z"}
_TAG_1 = {"id": "t1", "name": "alpha", "version_id": _V1, "target_version_string": "1.0.0"}
_TAG_2 = {"id": "t2", "name": "stable", "version_id": _V2, "target_version_string": "2.0.0"}

_VERSIONS_URL = f"{_HOST}/versions/acme/{_PROJECT}"
_TAGS_URL = f"{_HOST}/version-tags/acme/{_PROJECT}"
_CLASSES_URL = f"{_HOST}/classes/acme?version_id={_V2}"
_FREEZE_URL = f"{_VERSIONS_URL}/{_V2}/freeze-schema"


def _run(*args: str) -> Result:
    return runner.invoke(app, list(args), env=_ENV)


def _cursor_url(url: str) -> str:
    return f"{url}{'&' if '?' in url else '?'}cursor=c2"


def _two_pages(httpx_mock: HTTPXMock, url: str, first: dict, second: dict) -> None:
    """Serve a bare-array list as two pages of one row."""
    httpx_mock.add_response(url=url, json=[first], headers={"X-Has-More": "true", "X-Next-Cursor": "c2"})
    httpx_mock.add_response(url=_cursor_url(url), json=[second], headers={"X-Has-More": "false"})


def _two_envelopes(httpx_mock: HTTPXMock, url: str, key: str, first: dict, second: dict, **extra: Any) -> None:
    """Serve an object-bodied list as two pages of one row."""
    httpx_mock.add_response(url=url, json={**extra, key: [first], "has_more": True, "next_cursor": "c2"})
    httpx_mock.add_response(
        url=_cursor_url(url), json={**extra, key: [second], "has_more": False, "next_cursor": None}
    )


def _project(httpx_mock: HTTPXMock) -> None:
    """Two pages of versions and of version tags."""
    _two_pages(httpx_mock, _VERSIONS_URL, _VERSION_1, _VERSION_2)
    _two_pages(httpx_mock, _TAGS_URL, _TAG_1, _TAG_2)


# --- classes -----------------------------------------------------------------------------------


@pytest.mark.parametrize("hydrated", [False, True], ids=["lean", "with-properties"])
def test_classes_list_all_shows_every_class(httpx_mock: HTTPXMock, hydrated: bool) -> None:
    _project(httpx_mock)
    url = f"{_HOST}/classes/acme/version/{_V2}/with-properties-tags" if hydrated else _CLASSES_URL
    _two_pages(httpx_mock, url, {"id": "c1", "name": "Charge"}, {"id": "c2", "name": "Refund"})
    # The version is given by a tag that is itself on the second page.
    result = _run("classes", "list", _PROJECT, "stable", "--all", *(["--with-properties"] if hydrated else []))
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "Charge" in result.stdout and "Refund" in result.stdout
    assert "2 classes" in result.stdout


def test_classes_create_finds_a_duplicate_name_on_a_later_page(httpx_mock: HTTPXMock) -> None:
    _project(httpx_mock)
    httpx_mock.add_response(url=_FREEZE_URL, json={"frozen": False})
    _two_pages(httpx_mock, _CLASSES_URL, {"id": "c1", "name": "Charge"}, {"id": "c2", "name": "Refund"})
    httpx_mock.add_response(url=f"{_HOST}/properties/acme/{_PROJECT}", json=[])
    result = _run("classes", "create", _PROJECT, "2.0.0", "--name", "Refund")
    assert result.exit_code != EXIT_SUCCESS
    assert "already has a class" in result.stderr
    assert all(request.method == "GET" for request in httpx_mock.get_requests())


def test_classes_create_reuses_a_project_tag_on_a_later_page(httpx_mock: HTTPXMock) -> None:
    _project(httpx_mock)
    httpx_mock.add_response(url=_FREEZE_URL, json={"frozen": False})
    httpx_mock.add_response(url=_CLASSES_URL, json=[])
    httpx_mock.add_response(url=f"{_HOST}/properties/acme/{_PROJECT}", json=[])
    httpx_mock.add_response(url=f"{_HOST}/classes/acme", method="POST", json={"id": "c9", "name": "Refund"})
    _two_pages(
        httpx_mock, f"{_HOST}/project-tags/acme/{_PROJECT}", {"id": "p1", "name": "core"}, {"id": "p2", "name": "money"}
    )
    httpx_mock.add_response(url=f"{_HOST}/project-tags/acme/classes/c9", method="POST", json={})
    result = _run("classes", "create", _PROJECT, "2.0.0", "--name", "Refund", "--tag", "money")
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert json.loads(httpx_mock.get_requests(method="POST")[-1].content) == {"tag_id": "p2"}


# --- tags --------------------------------------------------------------------------------------


def test_tags_list_counts_every_tag(httpx_mock: HTTPXMock) -> None:
    _two_pages(httpx_mock, _TAGS_URL, _TAG_1, _TAG_2)
    result = _run("--json", "tags", "list", _PROJECT)
    assert result.exit_code == EXIT_SUCCESS, result.output
    body = json.loads(result.stdout)
    assert body["total"] == 2
    assert [tag["name"] for tag in body["items"]] == ["alpha", "stable"]


def test_tags_show_finds_a_tag_on_a_later_page(httpx_mock: HTTPXMock) -> None:
    _two_pages(httpx_mock, _TAGS_URL, _TAG_1, _TAG_2)
    result = _run("--json", "tags", "show", _PROJECT, "stable")
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert json.loads(result.stdout)["id"] == "t2"


def test_tags_create_refuses_a_name_on_a_later_page(httpx_mock: HTTPXMock) -> None:
    _two_pages(httpx_mock, _TAGS_URL, _TAG_1, _TAG_2)
    result = _run("tags", "create", _PROJECT, "stable", "--version", "1.0.0")
    assert result.exit_code == EXIT_TAG_EXISTS, result.output


def test_tags_update_finds_a_tag_on_a_later_page(httpx_mock: HTTPXMock) -> None:
    _project(httpx_mock)
    httpx_mock.add_response(is_optional=True, is_reusable=True, status_code=404, json={})  # the blast radius
    result = _run("tags", "update", _PROJECT, "stable", "--version", "1.0.0", "--dry-run")
    assert result.exit_code == EXIT_SUCCESS, result.output


def test_tags_delete_finds_a_tag_on_a_later_page(httpx_mock: HTTPXMock) -> None:
    _two_pages(httpx_mock, _TAGS_URL, _TAG_1, _TAG_2)
    httpx_mock.add_response(url=f"{_TAGS_URL}/t2", method="DELETE", json={})
    result = _run("tags", "delete", _PROJECT, "stable", "--yes")
    assert result.exit_code == EXIT_SUCCESS, result.output


# --- versions ----------------------------------------------------------------------------------


def test_versions_delete_sees_a_tag_on_a_later_page(httpx_mock: HTTPXMock) -> None:
    _project(httpx_mock)
    httpx_mock.add_response(url=_FREEZE_URL, json={"frozen": False})
    result = _run("versions", "delete", _PROJECT, "2.0.0", "--yes")
    assert result.exit_code == EXIT_DELETE_REFUSED, result.output
    assert "stable" in result.stderr


def test_versions_delete_detaches_a_tag_on_a_later_page(httpx_mock: HTTPXMock) -> None:
    _project(httpx_mock)
    httpx_mock.add_response(url=_FREEZE_URL, json={"frozen": False})
    _two_pages(
        httpx_mock, f"{_HOST}/classes/acme/version/{_V2}/with-properties-tags", {"id": "c1"}, {"id": "c2"}
    )
    httpx_mock.add_response(url=f"{_HOST}/paths/acme/{_V2}", json=[])
    _two_pages(httpx_mock, _TAGS_URL, _TAG_1, _TAG_2)  # read again before detaching
    httpx_mock.add_response(url=f"{_TAGS_URL}/t2", method="DELETE", json={})
    httpx_mock.add_response(url=f"{_VERSIONS_URL}/{_V2}", method="DELETE", json={})
    result = _run("--json", "versions", "delete", _PROJECT, "2.0.0", "--yes", "--detach-tags")
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "Classes:  2" in result.stderr
    assert json.loads(result.stdout)["removed_tags"] == ["stable"]


def test_versions_show_counts_every_class_and_tag(httpx_mock: HTTPXMock) -> None:
    _project(httpx_mock)
    httpx_mock.add_response(url=f"{_VERSIONS_URL}/{_V2}", json=_VERSION_2)
    for version_id in (_V1, _V2):
        _two_pages(
            httpx_mock,
            f"{_HOST}/classes/acme/version/{version_id}/with-properties-tags",
            {"id": "c1", "name": "Charge"},
            {"id": "c2", "name": "Refund"},
        )
        httpx_mock.add_response(url=f"{_HOST}/paths/acme/{version_id}", json=[])
    httpx_mock.add_response(url=f"{_VERSIONS_URL}/compatibility", method="POST", status_code=404, json={})
    httpx_mock.add_response(url=_FREEZE_URL, json={"frozen": False})
    result = _run("versions", "show", _PROJECT, "stable")
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "stable" in result.stdout
    assert "Classes:      2 " in result.stdout


def test_versions_create_finds_the_branch_head_on_a_later_page(httpx_mock: HTTPXMock) -> None:
    _project(httpx_mock)
    _two_pages(
        httpx_mock,
        f"{_VERSIONS_URL}/version-branches",
        {"id": "b1", "name": "main", "tip_version_id": _V1},
        {"id": "b2", "name": "next", "tip_version_id": _V2},
    )
    httpx_mock.add_response(url=_VERSIONS_URL, method="POST", json={"id": "v3", "version_id": "3.0.0"})
    result = _run("versions", "create", _PROJECT, "--version", "3.0.0", "--base", "stable", "--branch", "next")
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert json.loads(httpx_mock.get_requests(method="POST")[0].content)["baseRevisionId"] == _V2


def test_versions_compatibility_finds_tags_on_a_later_page(httpx_mock: HTTPXMock) -> None:
    _project(httpx_mock)
    httpx_mock.add_response(url=f"{_VERSIONS_URL}/compatibility", method="POST", json={"findings": []})
    _run("versions", "compatibility", _PROJECT, "--base", "alpha", "--head", "stable")
    sent = json.loads(httpx_mock.get_requests(method="POST")[0].content)
    assert sent == {"baseRevisionId": _V1, "headRevisionId": _V2}


def test_versions_fork_counts_every_class_and_tag(httpx_mock: HTTPXMock) -> None:
    _project(httpx_mock)
    httpx_mock.add_response(url=f"{_HOST}/versions/acme/{_OTHER_PROJECT}", json=[])
    _two_pages(
        httpx_mock, f"{_HOST}/classes/acme/version/{_V2}/with-properties-tags", {"id": "c1"}, {"id": "c2"}
    )
    httpx_mock.add_response(url=f"{_HOST}/paths/acme/{_V2}", json=[])
    result = _run(
        "versions", "fork", _PROJECT, "stable", "--into", _OTHER_PROJECT, "--to", "3.0.0", "--include-tags", "--dry-run"
    )
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "Classes to copy:    2" in result.output and "stable" in result.output


# --- envelope lists ----------------------------------------------------------------------------

_ENVELOPES = [
    (["teams", "list"], f"{_TENANT}/teams", "teams", "slug"),
    (["mcp", "list"], f"{_HOST}/mcp/acme/endpoints", "endpoints", "name"),
    (["mcp", "source", "list", _ENDPOINT], f"{_HOST}/mcp/acme/endpoints/{_ENDPOINT}/sources", "sources", "id"),
    (["api-sources", "list"], f"{_TENANT}/api-sources", "connectors", "name"),
    (["registry", "subjects"], f"{_TENANT}/schema-registry/subjects", "subjects", "name"),
    (["registry", "versions", "orders"], f"{_TENANT}/schema-registry/subjects/orders/versions", "versions", "id"),
    (["export", "auto", "list"], f"{_HOST}/export/acme/auto-exports", "subscriptions", "id"),
    (["export", "presets", "list"], f"{_HOST}/export/acme/presets", "presets", "name"),
    (["export", "profiles", "list"], f"{_HOST}/export/acme/delivery-profiles", "profiles", "name"),
]


@pytest.mark.parametrize(("args", "url", "key", "field"), _ENVELOPES, ids=[" ".join(row[0][:3]) for row in _ENVELOPES])
def test_envelope_lists_print_every_page(
    httpx_mock: HTTPXMock, args: list[str], url: str, key: str, field: str
) -> None:
    _two_envelopes(httpx_mock, url, key, {field: "row-one"}, {field: "row-two"})
    result = _run("--json", *args)
    assert result.exit_code == EXIT_SUCCESS, result.output
    body = json.loads(result.stdout)
    rows = body[key] if isinstance(body, dict) else body
    assert [row[field] for row in rows] == ["row-one", "row-two"]
    if isinstance(body, dict):
        # A merged list does not send the reader after a page it already has.
        assert not body.get("has_more") and not body.get("next_cursor")


def test_teams_table_lists_every_page(httpx_mock: HTTPXMock) -> None:
    _two_envelopes(httpx_mock, f"{_TENANT}/teams", "teams", {"slug": "payments"}, {"slug": "risk"}, count=1)
    result = _run("teams", "list")
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "payments" in result.stdout and "risk" in result.stdout


def test_teams_list_reports_a_refusal_on_a_later_page(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        url=f"{_TENANT}/teams", json={"teams": [{"slug": "a"}], "has_more": True, "next_cursor": "c2"}
    )
    httpx_mock.add_response(url=f"{_TENANT}/teams?cursor=c2", status_code=500, json={"detail": "down"})
    result = _run("teams", "list")
    assert result.exit_code == 1
    assert result.stdout == ""


def test_pact_record_finds_a_capture_session_on_a_later_page(httpx_mock: HTTPXMock) -> None:
    client = RestClient(CliSettings(base_url="http://localhost:8000", api_key="obj_test_key"))
    conn = BrokerConnection(client=client, tenant_slug="acme", alias=False)
    target = MockTarget(base_url="https://mock.example.com", project_slug="pay", version_label="1.0.0")
    url = f"{_TENANT}/pact-captures/sessions?project=pay&version=1.0.0&consumer=web&limit=200"
    _two_envelopes(
        httpx_mock, url, "sessions", {"id": "s1", "consumer_version": "a1"}, {"id": "s2", "consumer_version": "b2"}
    )
    session = pact_record._read_session(conn, target, "web", "b2")
    assert session is not None and session["id"] == "s2"
