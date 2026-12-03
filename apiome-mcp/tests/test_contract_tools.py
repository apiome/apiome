"""MCP contract tools — SCT-5.6 (#7401).

The tools against a mocked apiome-rest (``httpx.MockTransport``): each calls its internal contract route with
the key's tenant, the key id and the internal service token; arguments are translated to the REST field names
(the check body is exactly what ``POST …/contracts/check`` reads); the bounded answer comes back as REST sent
it. Every failure path is a ``ToolError`` that names the problem: a key limited to projects or to another
tenant, both or neither of two exclusive inputs, wrong types, out-of-range numbers (never clamped), unknown
choices, an ignore rule without a reason, the route not configured, unreachable, and a REST refusal with its
code — among them the switched-off agent switch of ``contract_run_start``. Last, the tools are live on the
server, annotated read-only / write, in the shared registry, and their descriptions never say *pact*.
"""

from __future__ import annotations

import asyncio
import functools
import json
import uuid
from typing import Any

import httpx
import pytest
from fastmcp.exceptions import ToolError
from pydantic import SecretStr

from apiome_mcp.contract_tools import (
    MAX_ENTRIES,
    build_contract_check_response,
    build_contract_get_response,
    build_contract_list_response,
    build_contract_run_get_response,
    build_contract_run_start_response,
    build_contract_schema_check_response,
    build_contract_trace_check_response,
)
from apiome_mcp.mcp_auth import McpAuthContext
from apiome_mcp.scope import Scope
from apiome_mcp.settings import Settings


def _sync(fn: Any) -> Any:
    """Run an async test with ``asyncio.run``, as the rest of this suite does (no pytest async plugin)."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        return asyncio.run(fn(*args, **kwargs))

    return wrapper


TENANT = str(uuid.uuid4())
OTHER_TENANT = str(uuid.uuid4())
KEY = str(uuid.uuid4())
TOKEN = "internal-token-0123456789"
SPEC = "project/petstore/1.0.0"
SCHEMA = f"{SPEC}/Pet"
EXCHANGE = {"request": {"method": "GET", "url": "https://api.example.com/pets/1"}, "response": {"status": 200}}
REPORT = {
    "verdict": "passed",
    "summary": {"exchanges": 1},
    "exchanges": [],
    "entriesTotal": 1,
    "entriesTruncated": False,
}


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = dict(
        database_url="postgresql://u:p@localhost:5432/apiome",
        internal_secret="internal-secret-0123456789",
        rest_internal_url="http://rest:8000/",
        rest_internal_service_token=SecretStr(TOKEN),
    )
    values.update(overrides)
    return Settings(**values)


def _auth(scope: Scope | None = None) -> McpAuthContext:
    return McpAuthContext(key_id=KEY, tenant_id=TENANT, label="test", scope=scope or Scope())


class _Rest:
    """A recording mock of apiome-rest's internal contract routes."""

    def __init__(self, status: int = 200, payload: Any = None, raw: Any = None) -> None:
        self.requests: list[httpx.Request] = []
        self.status = status
        self.payload = payload if payload is not None else REPORT

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status, json=self.payload)

    def body(self, index: int = -1) -> dict[str, Any]:
        return json.loads(self.requests[index].content)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


async def _check(rest: _Rest, **kwargs: Any) -> dict[str, Any]:
    kwargs.setdefault("spec", SPEC)
    kwargs.setdefault("exchange", EXCHANGE)
    return await build_contract_check_response(
        auth_ctx=_auth(), settings=_settings(), transport=rest.transport, **kwargs
    )


# ---------------------------------------------------------------------------------------------
# What each tool sends
# ---------------------------------------------------------------------------------------------


@_sync
async def test_contract_check_sends_the_rest_check_body() -> None:
    rest = _Rest()
    result = await _check(
        rest,
        profile="strict",
        mode="consumer",
        ignore=[{"code": "request.header.undeclared", "reason": "The gateway adds it."}],
        base_path="/v2",
        max_entries=5,
    )
    assert result == REPORT
    request = rest.requests[0]
    assert str(request.url) == "http://rest:8000/v1/internal/mcp/contracts/check"
    assert request.headers["X-Internal-Service-Token"] == TOKEN
    assert rest.body() == {
        "tenantId": TENANT,
        "keyId": KEY,
        "check": {
            "spec": SPEC,
            "exchanges": EXCHANGE,
            "profile": "strict",
            "mode": "consumer",
            "ignore": [{"code": "request.header.undeclared", "reason": "The gateway adds it."}],
            "base_path": "/v2",
        },
        "maxEntries": 5,
    }


@_sync
async def test_contract_check_defaults_and_raw_input() -> None:
    rest = _Rest()
    await _check(rest, exchange=None, input=" curl https://x/pets ", source="curl")
    sent = rest.body()
    assert sent["maxEntries"] == 25
    assert sent["check"] == {"spec": SPEC, "input": "curl https://x/pets", "source": "curl"}


@_sync
async def test_contract_trace_check_sends_the_trace_body() -> None:
    rest = _Rest(payload={"verdict": "passed", "steps": []})
    trace = {"format": "apiome.contract.trace/v1", "workflow": {"id": "checkout"}, "steps": []}
    await build_contract_trace_check_response(
        auth_ctx=_auth(),
        workflow="project/flows/1.0.0",
        trace=trace,
        spec=SPEC,
        mode="provider",
        max_entries=3,
        settings=_settings(),
        transport=rest.transport,
    )
    assert str(rest.requests[0].url).endswith("/v1/internal/mcp/contracts/check-trace")
    assert rest.body()["check"] == {"spec": SPEC, "mode": "provider", "workflow": "project/flows/1.0.0", "trace": trace}
    assert rest.body()["maxEntries"] == 3


@_sync
async def test_contract_trace_check_har_input_carries_the_workflow_id() -> None:
    rest = _Rest()
    await build_contract_trace_check_response(
        auth_ctx=_auth(),
        workflow="project/flows/1.0.0",
        input="{}",
        workflow_id="checkout",
        inputs={"cart": 7},
        settings=_settings(),
        transport=rest.transport,
    )
    assert rest.body()["check"] == {
        "workflow": "project/flows/1.0.0",
        "input": "{}",
        "workflow_id": "checkout",
        "inputs": {"cart": 7},
    }


@_sync
async def test_contract_schema_check_sends_the_validate_body() -> None:
    """SCT-9.11: the validate route's fields, and a falsy payload is still a payload."""
    answer = {"valid": False, "report": {"verdict": "failed", "findings": []}}
    rest = _Rest(payload=answer)
    kwargs: dict[str, Any] = dict(auth_ctx=_auth(), settings=_settings(), transport=rest.transport)
    ignore = [{"code": "payload.undeclared", "schema": "Pet", "reason": "Known."}]
    result = await build_contract_schema_check_response(
        schema=SCHEMA, payload={"id": 1}, profile="strict", mode="consumer", ignore=ignore, max_findings=5, **kwargs
    )
    assert result == answer
    assert rest.requests[0].url.path == "/v1/internal/mcp/contracts/check-schema"
    assert rest.body() == {
        "tenantId": TENANT,
        "keyId": KEY,
        "schemaRef": SCHEMA,
        "check": {"instance": {"id": 1}, "profile": "strict", "mode": "consumer", "ignore": ignore},
        "maxFindings": 5,
    }
    for falsy in (0, False, "", [], {}):
        await build_contract_schema_check_response(schema=SCHEMA, payload=falsy, **kwargs)
        assert rest.body()["check"] == {"instance": falsy} and rest.body()["maxFindings"] == 25
    await build_contract_schema_check_response(
        schema=SPEC, pointer="/paths/~1pets/post", payload_text=" <pet/>", media_type="xml", **kwargs
    )
    assert rest.body()["check"] == {
        "instance_text": " <pet/>",
        "media_type": "application/xml",
        "pointer": "/paths/~1pets/post",
    }


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({}, "exactly one"),
        ({"payload": {}, "payload_text": "{}"}, "exactly one"),
        ({"payload_text": 3}, "must be a string"),
        ({"payload": {}, "media_type": "json"}, "leave it out"),
        ({"payload_text": "{}", "media_type": "yaml"}, "media_type must be one of"),
        ({"payload": {}, "schema": " "}, "schema is required"),
        ({"payload": {}, "profile": "loose"}, "profile must be one of"),
        ({"payload": {}, "ignore": [{"code": "payload.schema"}]}, "reason is required"),
        ({"payload": {}, "max_findings": 101}, "max_findings must be from 1 to 100"),
    ],
)
@_sync
async def test_contract_schema_check_refuses_bad_arguments_before_sending(kwargs: dict[str, Any], message: str) -> None:
    rest = _Rest()
    call = {"schema": SCHEMA, "auth_ctx": _auth(), "settings": _settings(), "transport": rest.transport, **kwargs}
    with pytest.raises(ToolError, match=message):
        await build_contract_schema_check_response(**call)
    assert rest.requests == []


@_sync
async def test_contract_list_sends_filters_and_page() -> None:
    page = {"items": [{"slug": "orders"}], "next_cursor": "c1"}
    rest = _Rest(payload=page)
    result = await build_contract_list_response(
        auth_ctx=_auth(),
        q=" orders ",
        verdict="failed",
        limit=10,
        cursor="c0",
        settings=_settings(),
        transport=rest.transport,
    )
    assert result == page
    assert str(rest.requests[0].url).endswith("/v1/internal/mcp/contracts/list")
    assert rest.body() == {
        "tenantId": TENANT,
        "keyId": KEY,
        "q": "orders",
        "project": None,
        "label": None,
        "verdict": "failed",
        "limit": 10,
        "cursor": "c0",
    }


@_sync
async def test_contract_list_defaults_the_page_size() -> None:
    rest = _Rest(payload={"items": [], "next_cursor": None})
    await build_contract_list_response(auth_ctx=_auth(), settings=_settings(), transport=rest.transport)
    assert rest.body()["limit"] == 25


@_sync
async def test_contract_get_and_run_get_and_run_start() -> None:
    rest = _Rest(payload={"ok": True})
    kwargs: dict[str, Any] = {"auth_ctx": _auth(), "settings": _settings(), "transport": rest.transport}
    await build_contract_get_response(contract=" orders ", **kwargs)
    await build_contract_run_get_response(contract="orders", run=3, max_entries=7, **kwargs)
    await build_contract_run_start_response(
        contract="orders", version="2.0.0", profile="lenient", cases=["Get one"], **kwargs
    )
    paths = [request.url.path for request in rest.requests]
    assert paths == [
        "/v1/internal/mcp/contracts/get",
        "/v1/internal/mcp/contracts/run-get",
        "/v1/internal/mcp/contracts/run-start",
    ]
    assert rest.body(0)["contract"] == "orders"
    assert rest.body(1) == {"tenantId": TENANT, "keyId": KEY, "contract": "orders", "run": 3, "maxEntries": 7}
    assert rest.body(2) == {
        "tenantId": TENANT,
        "keyId": KEY,
        "contract": "orders",
        "version": "2.0.0",
        "profile": "lenient",
        "cases": ["Get one"],
    }


# ---------------------------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------------------------


@_sync
async def test_a_project_limited_key_is_refused_by_every_tool() -> None:
    limited = _auth(Scope(projects=[str(uuid.uuid4())]))
    rest = _Rest()
    kw: dict[str, Any] = {"settings": _settings(), "transport": rest.transport}
    calls = [
        build_contract_check_response(auth_ctx=limited, spec=SPEC, exchange=EXCHANGE, **kw),
        build_contract_trace_check_response(auth_ctx=limited, workflow=SPEC, trace={}, **kw),
        build_contract_schema_check_response(auth_ctx=limited, schema=SCHEMA, payload={}, **kw),
        build_contract_list_response(auth_ctx=limited, **kw),
        build_contract_get_response(auth_ctx=limited, contract="a", **kw),
        build_contract_run_get_response(auth_ctx=limited, contract="a", run=1, **kw),
        build_contract_run_start_response(auth_ctx=limited, contract="a", **kw),
    ]
    for call in calls:
        with pytest.raises(ToolError, match="limited to projects"):
            await call
    assert rest.requests == []


@_sync
async def test_a_key_scoped_away_from_its_own_workspace_is_refused() -> None:
    other = _auth(Scope(tenants=[OTHER_TENANT]))
    with pytest.raises(ToolError, match="scope does not include"):
        await build_contract_list_response(auth_ctx=other, settings=_settings(), transport=_Rest().transport)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"exchange": None}, "exactly one of exchange"),
        ({"input": "x"}, "exactly one of exchange"),
        ({"exchange": "not json"}, "object or a list"),
        ({"exchange": None, "input": "x", "source": "xml"}, "source must be one of"),
        ({"source": "json"}, "leave it out with exchange"),
        ({"profile": "paranoid"}, "profile must be one of"),
        ({"mode": "both"}, "mode must be one of"),
        ({"max_entries": 0}, "from 1 to 100"),
        ({"max_entries": MAX_ENTRIES + 1}, "from 1 to 100"),
        ({"max_entries": True}, "whole number"),
        ({"spec": "  "}, "spec is required"),
        ({"spec": 4}, "spec must be a string"),
        ({"ignore": "everything"}, "list of rule objects"),
        ({"ignore": ["x"]}, r"ignore\[0\] must be an object"),
        ({"ignore": [{"code": "a"}]}, "reason is required"),
    ],
)
@_sync
async def test_contract_check_refuses_bad_arguments_before_sending(kwargs: dict[str, Any], message: str) -> None:
    rest = _Rest()
    with pytest.raises(ToolError, match=message):
        await _check(rest, **kwargs)
    assert rest.requests == []


@_sync
async def test_other_tools_refuse_bad_arguments() -> None:
    kw: dict[str, Any] = {"auth_ctx": _auth(), "settings": _settings(), "transport": _Rest().transport}
    with pytest.raises(ToolError, match="exactly one of trace"):
        await build_contract_trace_check_response(workflow=SPEC, **kw)
    with pytest.raises(ToolError, match="trace must be an object"):
        await build_contract_trace_check_response(workflow=SPEC, trace=[1], **kw)  # type: ignore[arg-type]
    with pytest.raises(ToolError, match="verdict must be one of"):
        await build_contract_list_response(verdict="great", **kw)
    with pytest.raises(ToolError, match="contract is required"):
        await build_contract_get_response(contract=" ", **kw)
    with pytest.raises(ToolError, match="run must be a whole number"):
        await build_contract_run_get_response(contract="a", run=0, **kw)
    with pytest.raises(ToolError, match="cases must be a list"):
        await build_contract_run_start_response(contract="a", cases="all", **kw)  # type: ignore[arg-type]
    with pytest.raises(ToolError, match="profile must be one of"):
        await build_contract_run_start_response(contract="a", profile="x", **kw)


@_sync
async def test_the_agent_switch_refusal_reaches_the_agent_with_its_code() -> None:
    rest = _Rest(
        status=403,
        payload={"detail": {"code": "mcp-contract-agent-action-off", "message": "agents may not start runs"}},
    )
    with pytest.raises(ToolError, match=r"\[mcp-contract-agent-action-off\] agents may not start runs"):
        await build_contract_run_start_response(
            auth_ctx=_auth(), contract="orders", settings=_settings(), transport=rest.transport
        )


@_sync
async def test_a_rest_refusal_names_its_code() -> None:
    rest = _Rest(
        status=404, payload={"detail": {"code": "contracts-check-reference-not-found", "message": "no version"}}
    )
    with pytest.raises(ToolError, match=r"\(404\): \[contracts-check-reference-not-found\] no version"):
        await _check(rest)


@_sync
async def test_an_unconfigured_server_says_so() -> None:
    with pytest.raises(ToolError, match="not configured"):
        await build_contract_list_response(
            auth_ctx=_auth(), settings=_settings(rest_internal_url=None), transport=_Rest().transport
        )


# ---------------------------------------------------------------------------------------------
# On the server
# ---------------------------------------------------------------------------------------------

NAMES = {
    "contract_check",
    "contract_trace_check",
    "contract_schema_check",
    "contract_list",
    "contract_get",
    "contract_run_get",
    "contract_run_start",
}


@_sync
async def test_the_tools_are_live_annotated_registered_and_never_say_pact() -> None:
    from app.mcp_tool_registry import is_registered_mcp_tool, mcp_tools_by_toolset

    from apiome_mcp.server import mcp

    tools = {tool.name: tool for tool in await mcp.list_tools()}
    assert NAMES <= set(tools)
    assert all(is_registered_mcp_tool(name) for name in NAMES)
    assert {d.id for d in mcp_tools_by_toolset("contract")} == NAMES
    for name in NAMES:
        assert "pact" not in (tools[name].description or "").lower(), name
        assert tools[name].annotations is not None
    for name in NAMES - {"contract_run_start"}:
        assert tools[name].annotations.readOnlyHint is True
    write = tools["contract_run_start"].annotations
    assert write.readOnlyHint is False and write.destructiveHint is False
