"""Tests for paths, operations, and workflows read commands."""

from __future__ import annotations

import json
import re

import pytest
from typer.testing import CliRunner

from apiome_cli.exit_codes import EXIT_SUCCESS, EXIT_USAGE
from apiome_cli.main import app

pytestmark = pytest.mark.usefixtures("api_key_env")

runner = CliRunner()

_PROJECT_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
_VERSION_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
_PATH_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
_OPERATION_ID = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
_WORKFLOW_ID = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"

_PROJECT = {
    "id": _PROJECT_ID,
    "tenant_id": "11111111-1111-4111-8111-111111111111",
    "name": "Payments API",
    "slug": "payments-api",
    "source": "manual",
    "enabled": True,
}
_VERSION = {
    "id": _VERSION_ID,
    "project_id": _PROJECT_ID,
    "version": "1.0.0",
    "slug": "1.0.0",
    "source": "import",
    "enabled": True,
}
_PATH = {
    "id": _PATH_ID,
    "version_id": _VERSION_ID,
    "tenant_id": _PROJECT["tenant_id"],
    "pathname": "/payments",
    "metadata": {},
    "enabled": True,
    "created_on": "2026-01-01T00:00:00Z",
}
_OPERATION = {
    "id": _OPERATION_ID,
    "version_path_id": _PATH_ID,
    "tenant_id": _PROJECT["tenant_id"],
    "operation": "POST",
    "deprecated": False,
    "metadata": {},
    "enabled": True,
    "created_on": "2026-01-01T00:00:00Z",
    "description": {
        "operation_id": "createPayment",
        "summary": "Create a payment",
        "tags": ["payments"],
    },
}
_WORKFLOW = {
    "id": _WORKFLOW_ID,
    "version_id": _VERSION_ID,
    "tenant_id": _PROJECT["tenant_id"],
    "workflow_id": "createPaymentWorkflow",
    "summary": "Create payment flow",
    "description": None,
    "metadata": {},
    "enabled": True,
    "created_on": "2026-01-01T00:00:00Z",
}
_STEP = {
    "id": "ffffffff-ffff-4fff-8fff-ffffffffffff",
    "version_workflow_id": _WORKFLOW_ID,
    "tenant_id": _PROJECT["tenant_id"],
    "step_id": "createPayment",
    "operation_id": "createPayment",
    "operation_path": None,
    "path_operation_id": _OPERATION_ID,
    "position": 0,
    "metadata": {},
    "enabled": True,
    "created_on": "2026-01-01T00:00:00Z",
}


def _mock_project_version_scope(httpx_mock: object) -> None:
    httpx_mock.add_response(
        url="http://localhost:8000/v1/projects/acme-corp/by-slug/payments-api",
        json=_PROJECT,
    )
    httpx_mock.add_response(
        url=f"http://localhost:8000/v1/versions/acme-corp/{_PROJECT_ID}/by-version/1.0.0",
        json=_VERSION,
    )


@pytest.fixture
def api_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tier-2 commands require an API key."""
    monkeypatch.setenv("APIOME_API_KEY", "test-key")
    monkeypatch.setenv("APIOME_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("APIOME_TENANT_ID", "acme-corp")


def test_paths_list_human_output(httpx_mock: object) -> None:
    """paths list renders flattened operation rows."""
    _mock_project_version_scope(httpx_mock)
    httpx_mock.add_response(
        url=f"http://localhost:8000/v1/paths/acme-corp/{_VERSION_ID}",
        json={"total": 1, "offset": 0, "limit": 50, "items": [_PATH]},
    )
    httpx_mock.add_response(
        url=(
            f"http://localhost:8000/v1/paths/acme-corp/{_VERSION_ID}/{_PATH_ID}/operations"
        ),
        json={"total": 1, "offset": 0, "limit": 50, "items": [_OPERATION]},
    )

    result = runner.invoke(
        app,
        [
            "paths",
            "list",
            "--project",
            "payments-api",
            "--version",
            "1.0.0",
        ],
    )

    assert result.exit_code == EXIT_SUCCESS
    assert "/payments" in result.stdout
    assert "POST" in result.stdout
    assert "createPayment" in result.stdout


def test_paths_list_json_mode(httpx_mock: object) -> None:
    """paths list --json emits the API's array of path records (#3237)."""
    list_payload = {"total": 1, "items": [_PATH]}
    httpx_mock.add_response(
        url=f"http://localhost:8000/v1/paths/acme-corp/{_VERSION_ID}",
        json=list_payload,
    )

    result = runner.invoke(
        app,
        [
            "--json",
            "paths",
            "list",
            "--project",
            _PROJECT_ID,
            "--version",
            _VERSION_ID,
        ],
    )

    assert result.exit_code == EXIT_SUCCESS
    payload = json.loads(result.stdout.strip())
    assert payload == [_PATH]


def test_paths_list_passes_method_and_tag_filters(httpx_mock: object) -> None:
    """paths list forwards method and tag filters to the REST API."""
    _mock_project_version_scope(httpx_mock)
    httpx_mock.add_response(
        url=(
            f"http://localhost:8000/v1/paths/acme-corp/{_VERSION_ID}?method=POST&tag=payments"
        ),
        json={"total": 0, "offset": 0, "limit": 50, "items": []},
    )

    result = runner.invoke(
        app,
        [
            "paths",
            "list",
            "--project",
            "payments-api",
            "--version",
            "1.0.0",
            "--method",
            "post",
            "--tag",
            "payments",
        ],
    )

    assert result.exit_code == EXIT_SUCCESS
    assert len(httpx_mock.get_requests()) == 3


def test_paths_show_by_pathname(httpx_mock: object) -> None:
    """paths show resolves a path template and prints its tree (#3237)."""
    _mock_project_version_scope(httpx_mock)
    httpx_mock.add_response(
        url=f"http://localhost:8000/v1/paths/acme-corp/{_VERSION_ID}",
        json={"total": 1, "offset": 0, "limit": 50, "items": [_PATH]},
    )
    httpx_mock.add_response(
        url=f"http://localhost:8000/v1/paths/acme-corp/{_VERSION_ID}/{_PATH_ID}/full",
        json={**_PATH, "operations": [_OPERATION]},
    )

    result = runner.invoke(
        app,
        [
            "paths",
            "show",
            "/payments",
            "--project",
            "payments-api",
            "--version",
            "1.0.0",
        ],
    )

    assert result.exit_code == EXIT_SUCCESS
    assert "createPayment" in result.stdout


def test_paths_show_json_mode(httpx_mock: object) -> None:
    """paths show --json returns the API's ``…/full`` path object (#3237)."""
    httpx_mock.add_response(
        url=f"http://localhost:8000/v1/paths/acme-corp/{_VERSION_ID}/{_PATH_ID}",
        json=_PATH,
    )
    httpx_mock.add_response(
        url=f"http://localhost:8000/v1/paths/acme-corp/{_VERSION_ID}/{_PATH_ID}/full",
        json={**_PATH, "operations": [_OPERATION]},
    )

    result = runner.invoke(
        app,
        [
            "--json",
            "paths",
            "show",
            _PATH_ID,
            "--project",
            _PROJECT_ID,
            "--version",
            _VERSION_ID,
        ],
    )

    assert result.exit_code == EXIT_SUCCESS
    payload = json.loads(result.stdout.strip())
    assert payload["id"] == _PATH_ID
    assert payload["operations"] == [_OPERATION]


def _detailed(operation: dict, **details: object) -> dict:
    """An operation as ``GET …/{path_id}/full`` returns it."""
    return {**operation, "parameters": [], "requestBody": None, "responses": [], **details}


_GET_OPERATION_ID = "dddddddd-dddd-4ddd-8ddd-000000000001"
_POST_BODY = {
    "id": "body-post",
    "name": "PaymentBody",
    "required": True,
    "content_types": [{"media_type": "application/json", "class_id": "class-1", "class_name": "Payment"}],
}
_POST_RESPONSES = [
    {
        "id": "response-201",
        "status_code": "201",
        "content_types": [{"media_type": "application/json", "inline_schema": {"type": "object"}}],
    },
    {"id": "response-204", "status_code": "204", "class_id": "class-1", "content_types": []},
]
_IDEMPOTENCY_KEY = {
    "id": "param-key",
    "name": "Idempotency-Key",
    "in_location": "header",
    "data": {"schema": {"type": "string"}},
}
# The GET comes first and has its own details: none of them may appear for the POST.
_FULL_PATH = {
    **_PATH,
    "operations": [
        _detailed(
            {
                **_OPERATION,
                "id": _GET_OPERATION_ID,
                "operation": "GET",
                "description": {"operation_id": "listPayments", "tags": ["reports"]},
            },
            parameters=[{"id": "param-cursor", "name": "cursor", "in_location": "query", "data": {}}],
            responses=[
                {"id": "response-200", "status_code": "200", "content_types": [{"media_type": "text/csv"}]}
            ],
        ),
        _detailed(
            _OPERATION, parameters=[_IDEMPOTENCY_KEY], requestBody=_POST_BODY, responses=_POST_RESPONSES
        ),
    ],
}


def _mock_operation_lookup(httpx_mock: object, *full_paths: dict) -> None:
    """Mock the version's path list and each path's ``…/full``; any other route fails the test."""
    httpx_mock.add_response(
        url=f"http://localhost:8000/v1/paths/acme-corp/{_VERSION_ID}",
        json=[{key: value for key, value in full.items() if key != "operations"} for full in full_paths],
    )
    for full in full_paths:
        httpx_mock.add_response(
            url=f"http://localhost:8000/v1/paths/acme-corp/{_VERSION_ID}/{full['id']}/full",
            json=full,
        )


def _show_operation(ref: str, *options: str, as_json: bool = False) -> object:
    """Run ``operations show`` with the project and version given as UUIDs."""
    scope = ["--project", _PROJECT_ID, "--version", _VERSION_ID]
    return runner.invoke(
        app, [*(["--json"] if as_json else []), "operations", "show", ref, *scope, *options]
    )


def test_operations_show_by_operation_id(httpx_mock: object) -> None:
    """operations show prints the named operation's details, not its sibling's (#7682)."""
    _mock_operation_lookup(httpx_mock, _FULL_PATH)

    result = _show_operation("createPayment")

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "Method: POST" in result.stdout
    assert "Operation ID: createPayment" in result.stdout
    assert "Parameters: 1" in result.stdout
    assert re.search(r"Idempotency-Key\W+header\W+inline", result.stdout)
    assert "Required: True" in result.stdout
    assert "application/json: $ref" in result.stdout
    assert "Responses: 2" in result.stdout
    assert re.search(r"201\W+application/json\W+inline", result.stdout)
    assert re.search(r"204\W+\$ref", result.stdout)
    assert "cursor" not in result.stdout
    assert "text/csv" not in result.stdout


def test_operations_show_json_mode(httpx_mock: object) -> None:
    """operations show --json emits the operation's own rows as the API returns them (#7682)."""
    _mock_operation_lookup(httpx_mock, _FULL_PATH)

    result = _show_operation(_OPERATION_ID, as_json=True)

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert json.loads(result.stdout) == {
        "path": _PATH,
        "operation": _OPERATION,
        "parameters": [_IDEMPOTENCY_KEY],
        "request_body": _POST_BODY,
        "responses": _POST_RESPONSES,
    }


def test_operations_show_without_details(httpx_mock: object) -> None:
    """An operation with no parameters, body, responses or description still prints."""
    bare = _detailed({**_OPERATION, "description": None})
    _mock_operation_lookup(httpx_mock, {**_PATH, "operations": [bare]})

    result = _show_operation(_OPERATION_ID)

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "Parameters: 0" in result.stdout
    assert "Request body: (none)" in result.stdout
    assert "Responses: 0" in result.stdout


def test_operations_show_unknown_operation_exits_usage(httpx_mock: object) -> None:
    """An operation that no path has is a usage error."""
    _mock_operation_lookup(httpx_mock, _FULL_PATH, {**_PATH, "id": _WORKFLOW_ID, "operations": []})

    result = _show_operation("refundPayment")

    assert result.exit_code == EXIT_USAGE
    assert "Operation not found: 'refundPayment'" in result.stderr


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        (("--method", "get"), "GET"),
        (("--tag", "payments"), "POST"),
        (("--method", "get", "--tag", "payments"), None),
        ((), None),
    ],
)
def test_operations_show_filters_narrow_the_lookup(
    httpx_mock: object, options: tuple[str, ...], expected: str | None
) -> None:
    """--method / --tag pick between operations that share an operationId."""
    get_operation, post_operation = _FULL_PATH["operations"]
    description = {**get_operation["description"], "operation_id": "createPayment"}
    _mock_operation_lookup(
        httpx_mock,
        {**_PATH, "operations": [{**get_operation, "description": description}, post_operation]},
    )

    result = _show_operation("createPayment", *options)

    if expected:
        assert result.exit_code == EXIT_SUCCESS, result.output
        assert f"Method: {expected}" in result.stdout
    else:
        assert result.exit_code == EXIT_USAGE
        assert ("not found" if options else "is ambiguous") in result.stderr


def test_paths_list_missing_project_exits_usage(httpx_mock: object) -> None:
    """Unknown project slug maps to a clear usage error."""
    httpx_mock.add_response(
        url="http://localhost:8000/v1/projects/acme-corp/by-slug/missing",
        status_code=404,
        json={"code": 404, "message": "not found"},
    )

    result = runner.invoke(
        app,
        [
            "paths",
            "list",
            "--project",
            "missing",
            "--version",
            "1.0.0",
        ],
    )

    assert result.exit_code == EXIT_USAGE
    assert "404" in result.stderr


def test_paths_list_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tier 2 paths commands exit usage without an API key."""
    monkeypatch.delenv("APIOME_API_KEY", raising=False)
    result = runner.invoke(
        app,
        [
            "paths",
            "list",
            "--project",
            _PROJECT_ID,
            "--version",
            _VERSION_ID,
        ],
    )
    assert result.exit_code == EXIT_USAGE
