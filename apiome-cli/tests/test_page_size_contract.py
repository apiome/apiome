"""Contract test: no page size the CLI sends exceeds the REST maximum (RCC-15, #7680).

A ``limit`` above an endpoint's maximum is a 422, and a mocked response hides it. The maxima are
read from the committed ``apiome-rest/openapi.yaml``. Add a row here with every new page size.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import click
import pytest
import typer
import yaml

from apiome_cli import contract_manage, contract_test_run
from apiome_cli.client import conversion_output, pagination, repository_refresh, tenant_scope
from apiome_cli.commands import mcp, pact_broker, pact_record
from apiome_cli.main import app

_OPENAPI = Path(__file__).resolve().parents[2] / "apiome-rest" / "openapi.yaml"
_TENANT = "/v1/tenants/{tenant_slug}"
_REPOSITORY = f"{_TENANT}/repositories/{{repository_id}}"

# (page size the CLI sends, GET path it is sent to)
_PAGE_SIZES = [
    (tenant_scope.TENANTS_PAGE_LIMIT, "/v1/tenants/me"),
    (repository_refresh._REPOSITORY_LOOKUP_LIMIT, f"{_TENANT}/repositories"),
    (repository_refresh._HISTORY_PAGE_LIMIT, f"{_REPOSITORY}/refresh-history"),
    (repository_refresh.MAX_STATUS_LIMIT, f"{_TENANT}/repository-files"),
    (pagination.DEFAULT_PAGE_LIMIT, "/v1/paths/{tenant_slug}/{version_id}"),
    (contract_manage._PAGE, f"{_TENANT}/contracts"),
    (contract_manage._PAGE, f"{_TENANT}/contracts/{{contract_slug}}/runs"),
    (contract_test_run._PAGE, f"{_TENANT}/contracts"),
    (mcp._REGISTRY_PAGE_LIMIT, f"{_TENANT}/mcp-registry/v0.1/servers"),
    (pact_broker._PAGE_SIZE, f"{_TENANT}/pacticipants"),
    (pact_record.SESSIONS_PAGE_LIMIT, f"{_TENANT}/pact-captures/sessions"),
]

# (command whose --limit is sent as is, GET path it is sent to)
_LIMIT_OPTIONS = [
    ("jobs list", f"{_TENANT}/jobs"),
    ("export auto runs", "/v1/export/{tenant_slug}/auto-export-runs"),
    ("mcp probe-runs", "/v1/mcp/{tenant_slug}/endpoints/{endpoint_id}/probe-runs"),
    ("api-sources runs", f"{_TENANT}/refresh-runs"),
    ("api-sources items", f"{_TENANT}/api-sources/{{connector_id}}/items"),
]


@pytest.fixture(scope="module")
def openapi() -> dict[str, Any]:
    """The committed REST contract."""
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    return yaml.load(_OPENAPI.read_text(encoding="utf-8"), Loader=loader)  # noqa: S506


def _maximum(schema: dict[str, Any]) -> float:
    """The ``maximum`` of a limit schema, also when it is nullable (``anyOf``)."""
    found = [part["maximum"] for part in (schema, *schema.get("anyOf", [])) if "maximum" in part]
    assert found, f"the contract gives no maximum: {schema}"
    return min(found)


def _limit_maximum(openapi: dict[str, Any], path: str) -> float:
    """The largest ``limit`` that ``GET path`` accepts."""
    parameters = openapi["paths"][path]["get"]["parameters"]
    return next(_maximum(p["schema"]) for p in parameters if p.get("name") == "limit")


def _option_maximum(command_path: str) -> float:
    """The largest ``--limit`` that a CLI command accepts."""
    command: click.Command = typer.main.get_command(app)
    for name in command_path.split():
        command = command.commands[name]  # type: ignore[attr-defined]
    return next(p.type.max for p in command.params if p.name == "limit")  # type: ignore[attr-defined]


@pytest.mark.parametrize(("size", "path"), _PAGE_SIZES)
def test_page_size_is_within_the_contract(openapi: dict[str, Any], size: int, path: str) -> None:
    """Every built-in page size is one the server accepts."""
    assert size <= _limit_maximum(openapi, path)


@pytest.mark.parametrize(("command", "path"), _LIMIT_OPTIONS)
def test_limit_option_is_within_the_contract(openapi: dict[str, Any], command: str, path: str) -> None:
    """``--limit`` refuses what the server would refuse."""
    assert _option_maximum(command) <= _limit_maximum(openapi, path)


def test_projection_page_size_is_within_the_contract(openapi: dict[str, Any]) -> None:
    """The conversion projection takes its limit in the request body."""
    schema = openapi["components"]["schemas"]["CatalogProjectionRequest"]["properties"]["limit"]
    assert conversion_output.PROJECTION_PAGE_SIZE <= _maximum(schema)
