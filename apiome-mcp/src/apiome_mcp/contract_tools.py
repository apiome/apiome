"""MCP contract tools — SCT-5.6 (#7401), SCT-9.11 (#7486).

Seven tools over the workspace's Contracts, for agents that write client code against Apiome specs and want
to prove a request they built fits the operation before suggesting it:

* ``contract_check`` — one or more recorded exchanges (a request, a response or both) against a version of a
  spec: the verdict and the findings. Stores nothing.
* ``contract_trace_check`` — a recorded run of an Arazzo workflow, step by step. Stores nothing.
* ``contract_schema_check`` — one payload against one schema, with no request or response around it (the
  validate route of apiome-rest). Stores nothing.
* ``contract_list`` — the workspace's saved contracts with their latest verdict, cursor-paginated.
* ``contract_get`` — one saved contract and a payload-free summary of its cases.
* ``contract_run_get`` — one run of a saved contract and a bounded view of its report.
* ``contract_run_start`` — start a run of a saved contract (a **write**). Refused unless the workspace lets
  agents start runs (Contracts → Settings; off by default); every refusal is audited.

**Tool-quality rules.** Output is bounded: lists page, reports carry at most ``max_entries`` entries (≤ 100,
failures first) and say ``entriesTotal`` / ``entriesTruncated``; the verdict always reads every entry. Errors
are explicit: every refusal is a ``ToolError`` that names the problem and, for a REST refusal, its stable
code in brackets (``[contracts-check-reference-not-found] …``). Unsupported input is never ignored — a wrong
type, an out-of-range number, both or neither of two exclusive inputs is refused with the reason before
anything is sent.

**Access.** Contracts are workspace-wide, so the key's own tenant must be in its scope and the key must not be
limited to projects. apiome-rest then applies the role of the person who created the key: the checks need what a
check over REST needs (``versions:view``; ``types:view`` for the schema check), the reads ``contracts:view`` and
starting a run ``contracts:create``. The work happens in apiome-rest's internal ``/v1/internal/mcp/contracts``
routes (``APIOME_MCP_REST_INTERNAL_URL``, ``APIOME_MCP_REST_INTERNAL_SERVICE_TOKEN``).
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

import httpx
from fastmcp.exceptions import ToolError

from apiome_mcp.mcp_auth import McpAuthContext
from apiome_mcp.rest_internal import post_internal
from apiome_mcp.settings import Settings, get_settings

__all__ = [
    "MAX_ENTRIES",
    "MAX_LIST_LIMIT",
    "build_contract_check_response",
    "build_contract_get_response",
    "build_contract_list_response",
    "build_contract_run_get_response",
    "build_contract_run_start_response",
    "build_contract_schema_check_response",
    "build_contract_trace_check_response",
]

#: Report entries returned by default, and at most.
DEFAULT_MAX_ENTRIES = 25
MAX_ENTRIES = 100
#: Contracts per ``contract_list`` page by default, and at most.
DEFAULT_LIST_LIMIT = 25
MAX_LIST_LIMIT = 100
#: Read timeout of one call to apiome-rest, in seconds (a check runs inside the call).
_TIMEOUT_SECONDS = 60.0

_BASE = "/v1/internal/mcp/contracts"

_PROFILES = ("strict", "balanced", "lenient")
_MODES = ("provider", "consumer")
_MEDIA_TYPES = {"json": "application/json", "xml": "application/xml"}
_SOURCES = ("json", "har", "http", "curl")
_VERDICTS = ("passed", "failed", "unchecked", "never-run")


# ---------------------------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------------------------


def _require_workspace_scope(auth_ctx: McpAuthContext) -> None:
    """Refuse a key whose scope does not cover its whole workspace (contracts are workspace-wide)."""
    if auth_ctx.scope.projects:
        raise ToolError(
            "This MCP API key is limited to projects; contracts belong to the whole workspace, so the contract "
            "tools need a key without a project limit."
        )
    if not auth_ctx.scope.allows(str(auth_ctx.tenant_id)):
        raise ToolError("This MCP API key's scope does not include its own workspace, so it cannot use contracts.")


def _text(name: str, value: Any, *, required: bool = False) -> str | None:
    """A trimmed string argument, ``None`` when absent; refuse a non-string or a blank required one."""
    if value is None:
        if required:
            raise ToolError(f"{name} is required.")
        return None
    if not isinstance(value, str):
        raise ToolError(f"{name} must be a string, not {type(value).__name__}.")
    text = value.strip()
    if required and not text:
        raise ToolError(f"{name} is required.")
    return text or None


def _choice(name: str, value: Any, allowed: Sequence[str]) -> str | None:
    """A string from ``allowed``; ``None`` when absent."""
    text = _text(name, value)
    if text is not None and text not in allowed:
        raise ToolError(f"{name} must be one of {', '.join(allowed)} (got {text!r}).")
    return text


def _bounded(name: str, value: Any, default: int, maximum: int) -> int:
    """A whole-number argument from 1 to ``maximum``; refuse anything else (never clamp silently)."""
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolError(f"{name} must be a whole number from 1 to {maximum}.")
    if value < 1 or value > maximum:
        raise ToolError(f"{name} must be from 1 to {maximum} (got {value}).")
    return int(value)


def _ignore_rules(value: Any) -> list[dict[str, Any]] | None:
    """Ignore rules: a list of objects (``code`` / ``pointer`` / ``operation``, a ``reason``, an ``expires``)."""
    if value is None:
        return None
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise ToolError("ignore must be a list of rule objects.")
    rules: list[dict[str, Any]] = []
    for index, rule in enumerate(value):
        if not isinstance(rule, Mapping):
            raise ToolError(f"ignore[{index}] must be an object with a reason.")
        if not _text(f"ignore[{index}].reason", rule.get("reason")):
            raise ToolError(f"ignore[{index}].reason is required: say why the finding is acceptable.")
        rules.append(dict(rule))
    return rules


def _put(target: dict[str, Any], key: str, value: Any) -> None:
    """Set ``target[key]`` unless the value was not given."""
    if value is not None:
        target[key] = value


def _base(auth_ctx: McpAuthContext) -> dict[str, Any]:
    """What every request carries: the key's tenant and id."""
    return {"tenantId": str(auth_ctx.tenant_id), "keyId": str(auth_ctx.key_id)}


async def _call(path: str, body: dict[str, Any], settings: Settings | None, transport: Any) -> dict[str, Any]:
    """Send one contract request to apiome-rest."""
    return await post_internal(
        f"{_BASE}{path}",
        body,
        settings=settings or get_settings(),
        what="contract request",
        timeout_seconds=_TIMEOUT_SECONDS,
        transport=transport,
        with_code=True,
    )


def _common_check_fields(
    profile: Any, mode: Any, ignore: Any, base_path: Any, *, spec: Any = None, spec_name: str = "spec"
) -> dict[str, Any]:
    """The fields ``check`` and ``check-trace`` share, validated and named as REST reads them."""
    fields: dict[str, Any] = {}
    _put(fields, spec_name, _text(spec_name, spec))
    _put(fields, "profile", _choice("profile", profile, _PROFILES))
    _put(fields, "mode", _choice("mode", mode, _MODES))
    _put(fields, "ignore", _ignore_rules(ignore))
    _put(fields, "base_path", _text("base_path", base_path))
    return fields


# ---------------------------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------------------------


async def build_contract_check_response(
    *,
    auth_ctx: McpAuthContext,
    spec: str,
    exchange: Any = None,
    input: str | None = None,  # noqa: A002 - the tool's argument name
    source: str | None = None,
    profile: str | None = None,
    mode: str | None = None,
    ignore: Any = None,
    base_path: str | None = None,
    max_entries: int | None = None,
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Check recorded exchanges against one version of a spec.

    Args:
        auth_ctx: The authenticated MCP key.
        spec: The version to check against: ``project/{slug}/{version}`` or ``catalog/{item}/{version}``;
            ``{version}`` is a version label, a revision id, ``latest`` or ``latest-published``.
        exchange: An ``apiome.contract.exchange/v1`` document, one exchange object
            (``{request: {method, url|path, headers?, body?}, response?: {status, headers?, body?}}``) or a
            list of them (at most 5,000). Give this or ``input``.
        input: Raw text to read the exchanges from: exchange JSON, a HAR capture, HTTP messages or a curl
            command.
        source: How to read ``input`` (``json``, ``har``, ``http``, ``curl``); detected when left out.
        profile: ``strict``, ``balanced`` (default) or ``lenient``.
        mode: ``provider`` (a response must satisfy the schema; default) or ``consumer`` (fields relied on).
        ignore: Ignore rules: ``[{code?, pointer?, operation?, reason, expires?}]``.
        base_path: A base path to remove from every request path instead of the spec's servers.
        max_entries: Entries returned (1–100, default 25), failures first.
        settings: Overrides the process settings (tests).
        transport: An ``httpx`` transport (tests).

    Returns:
        The check report: ``verdict``, ``summary``, ``exchanges`` (bounded), ``entriesTotal``,
        ``entriesTruncated`` and ``coverage`` (the operations no exchange reached).

    Raises:
        ToolError: A key limited to projects, a bad argument, both or neither of ``exchange`` / ``input``, or a
            REST refusal (unknown spec reference, unreadable input, over the budget).
    """
    _require_workspace_scope(auth_ctx)
    if (exchange is None) == (input is None):
        raise ToolError("Give exactly one of exchange (a document, an object or a list) and input (raw text).")
    if exchange is not None and not isinstance(exchange, (Mapping, list)):
        raise ToolError("exchange must be an object or a list of objects.")
    if source is not None and input is None:
        raise ToolError("source says how to read input; leave it out with exchange.")
    check = _common_check_fields(profile, mode, ignore, base_path, spec=_text("spec", spec, required=True))
    _put(check, "exchanges", exchange)
    _put(check, "input", _text("input", input) if input is not None else None)
    _put(check, "source", _choice("source", source, _SOURCES))
    body = {
        **_base(auth_ctx),
        "check": check,
        "maxEntries": _bounded("max_entries", max_entries, DEFAULT_MAX_ENTRIES, MAX_ENTRIES),
    }
    return await _call("/check", body, settings, transport)


async def build_contract_trace_check_response(
    *,
    auth_ctx: McpAuthContext,
    workflow: str,
    trace: Mapping[str, Any] | None = None,
    input: str | None = None,  # noqa: A002 - the tool's argument name
    workflow_id: str | None = None,
    inputs: Mapping[str, Any] | None = None,
    spec: str | None = None,
    profile: str | None = None,
    mode: str | None = None,
    ignore: Any = None,
    base_path: str | None = None,
    max_entries: int | None = None,
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Check a recorded run of an Arazzo workflow, step by step.

    Args:
        auth_ctx: The authenticated MCP key.
        workflow: The version that stores the Arazzo workflow: ``project/{slug}/{version}`` or
            ``catalog/{item}/{version}``.
        trace: An ``apiome.contract.trace/v1`` document (the workflow it ran, its inputs and its calls in
            order). Give this or ``input``.
        input: Raw text: trace JSON, or a HAR capture (its entries in order).
        workflow_id: The workflow's ``workflowId``; required with a HAR, a trace document names its own.
        inputs: The workflow's inputs for a HAR.
        spec: The OpenAPI version the steps are checked against; left out, the one the workflow's steps
            resolved to.
        profile: ``strict``, ``balanced`` (default) or ``lenient``.
        mode: ``provider`` (default) or ``consumer``.
        ignore: Ignore rules: ``[{code?, pointer?, operation?, reason, expires?}]``.
        base_path: A base path to remove from every request path.
        max_entries: Steps returned (1–100, default 25), failures first.
        settings: Overrides the process settings (tests).
        transport: An ``httpx`` transport (tests).

    Returns:
        The trace report: ``verdict``, ``summary``, ``steps`` (bounded), ``order``, ``entriesTotal`` and
        ``entriesTruncated``.

    Raises:
        ToolError: A key limited to projects, a bad argument, both or neither of ``trace`` / ``input``, or a
            REST refusal.
    """
    _require_workspace_scope(auth_ctx)
    if (trace is None) == (input is None):
        raise ToolError("Give exactly one of trace (a document) and input (raw text).")
    if trace is not None and not isinstance(trace, Mapping):
        raise ToolError("trace must be an object.")
    if inputs is not None and not isinstance(inputs, Mapping):
        raise ToolError("inputs must be an object.")
    check = _common_check_fields(profile, mode, ignore, base_path, spec=spec)
    check["workflow"] = _text("workflow", workflow, required=True)
    _put(check, "trace", dict(trace) if trace is not None else None)
    _put(check, "input", _text("input", input) if input is not None else None)
    _put(check, "workflow_id", _text("workflow_id", workflow_id))
    _put(check, "inputs", dict(inputs) if inputs is not None else None)
    body = {
        **_base(auth_ctx),
        "check": check,
        "maxEntries": _bounded("max_entries", max_entries, DEFAULT_MAX_ENTRIES, MAX_ENTRIES),
    }
    return await _call("/check-trace", body, settings, transport)


async def build_contract_schema_check_response(
    *,
    auth_ctx: McpAuthContext,
    schema: str,
    payload: Any = None,
    payload_text: str | None = None,
    media_type: str | None = None,
    pointer: str | None = None,
    profile: str | None = None,
    mode: str | None = None,
    ignore: Any = None,
    max_findings: int | None = None,
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Check one payload against one schema.

    Args:
        auth_ctx: The authenticated MCP key.
        schema: ``project/{slug}/{version}/{Schema}``, ``catalog/{item}/{version}/{Schema}`` or
            ``registry/{namespace}/{name}``; with ``pointer``, the version without the schema segment.
        payload: The payload as a JSON value. Give this or ``payload_text``.
        payload_text: The payload as raw text. The JSON value ``null`` is written this way, and so is XML.
        media_type: How to read ``payload_text``: ``json`` (default) or ``xml``.
        pointer: The JSON Pointer of a schema without a name, inside the version's OpenAPI document.
        profile: ``strict``, ``balanced`` (default) or ``lenient``.
        mode: ``provider`` (the schema as written; default) or ``consumer`` (the fields relied on).
        ignore: Ignore rules: ``[{code?, pointer?, schema?, reason, expires?}]``.
        max_findings: Findings returned (1–100, default 25), errors first.
        settings: Overrides the process settings (tests).
        transport: An ``httpx`` transport (tests).

    Returns:
        ``valid``, ``source`` (what the reference resolved to) and ``report``: ``verdict``, ``target``,
        ``findings`` (bounded), ``findingsTotal``, ``findingsTruncated``, ``unchecked``, ``counts`` and
        ``reason``.

    Raises:
        ToolError: A key limited to projects, a bad argument, both or neither of ``payload`` /
            ``payload_text``, or a REST refusal (unknown schema, an ignore rule that cannot be used).
    """
    _require_workspace_scope(auth_ctx)
    if (payload is None) == (payload_text is None):
        raise ToolError(
            "Give exactly one of payload (a JSON value) and payload_text "
            "(raw text; write the JSON value null this way)."
        )
    if payload_text is not None and not isinstance(payload_text, str):
        raise ToolError(f"payload_text must be a string, not {type(payload_text).__name__}.")
    kind = _choice("media_type", media_type, tuple(_MEDIA_TYPES))
    if kind is not None and payload_text is None:
        raise ToolError("media_type says how to read payload_text; leave it out with payload.")
    check: dict[str, Any] = {"instance": payload} if payload_text is None else {"instance_text": payload_text}
    _put(check, "media_type", _MEDIA_TYPES[kind] if kind else None)
    _put(check, "pointer", _text("pointer", pointer))
    check.update(_common_check_fields(profile, mode, ignore, None))
    body = {
        **_base(auth_ctx),
        "schemaRef": _text("schema", schema, required=True),
        "check": check,
        "maxFindings": _bounded("max_findings", max_findings, DEFAULT_MAX_ENTRIES, MAX_ENTRIES),
    }
    return await _call("/check-schema", body, settings, transport)


async def build_contract_list_response(
    *,
    auth_ctx: McpAuthContext,
    q: str | None = None,
    project: str | None = None,
    label: str | None = None,
    verdict: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """List the workspace's saved contracts, one page.

    Args:
        auth_ctx: The authenticated MCP key.
        q: A substring of the handle, name or description.
        project: Only contracts bound to this project (id or slug).
        label: Only contracts carrying this label.
        verdict: Only contracts whose latest run has this verdict (``passed``, ``failed``, ``unchecked``,
            ``never-run``).
        limit: Contracts per page (1–100, default 25).
        cursor: ``next_cursor`` of the previous page.
        settings: Overrides the process settings (tests).
        transport: An ``httpx`` transport (tests).

    Returns:
        ``{items: [{slug, name, project, versionPolicy, profile, latest_verdict, …}], next_cursor}``.

    Raises:
        ToolError: A key limited to projects, a bad argument, or a REST refusal.
    """
    _require_workspace_scope(auth_ctx)
    body = {
        **_base(auth_ctx),
        "q": _text("q", q),
        "project": _text("project", project),
        "label": _text("label", label),
        "verdict": _choice("verdict", verdict, _VERDICTS),
        "limit": _bounded("limit", limit, DEFAULT_LIST_LIMIT, MAX_LIST_LIMIT),
        "cursor": _text("cursor", cursor),
    }
    return await _call("/list", body, settings, transport)


async def build_contract_get_response(
    *,
    auth_ctx: McpAuthContext,
    contract: str,
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Read one saved contract.

    Args:
        auth_ctx: The authenticated MCP key.
        contract: The contract's handle (its ``slug`` from ``contract_list``).
        settings: Overrides the process settings (tests).
        transport: An ``httpx`` transport (tests).

    Returns:
        The contract (settings, binding, latest revision, latest run) and ``cases``: ``id``, ``position``,
        ``kind``, ``name``, ``expect``, ``operation``, ``tags``, ``enabled`` — never a case's payload.

    Raises:
        ToolError: A key limited to projects, a missing handle, or a REST refusal (unknown contract).
    """
    _require_workspace_scope(auth_ctx)
    body = {**_base(auth_ctx), "contract": _text("contract", contract, required=True)}
    return await _call("/get", body, settings, transport)


async def build_contract_run_get_response(
    *,
    auth_ctx: McpAuthContext,
    contract: str,
    run: int,
    max_entries: int | None = None,
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Read one run of a saved contract.

    Args:
        auth_ctx: The authenticated MCP key.
        contract: The contract's handle.
        run: The run's number (from ``contract_get`` / ``contract_run_start``).
        max_entries: Case entries returned (1–100, default 25), failures first.
        settings: Overrides the process settings (tests).
        transport: An ``httpx`` transport (tests).

    Returns:
        ``{run, report}``; ``report`` is ``null`` while ``run.state`` is ``running`` (ask again), otherwise the
        stored report with bounded ``exchanges``.

    Raises:
        ToolError: A key limited to projects, a bad argument, or a REST refusal (unknown or pruned run).
    """
    _require_workspace_scope(auth_ctx)
    if isinstance(run, bool) or not isinstance(run, int) or run < 1:
        raise ToolError("run must be a whole number from 1.")
    body = {
        **_base(auth_ctx),
        "contract": _text("contract", contract, required=True),
        "run": run,
        "maxEntries": _bounded("max_entries", max_entries, DEFAULT_MAX_ENTRIES, MAX_ENTRIES),
    }
    return await _call("/run-get", body, settings, transport)


async def build_contract_run_start_response(
    *,
    auth_ctx: McpAuthContext,
    contract: str,
    version: str | None = None,
    profile: str | None = None,
    cases: Sequence[str] | None = None,
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Start a run of a saved contract.

    Args:
        auth_ctx: The authenticated MCP key.
        contract: The contract's handle.
        version: Check this version instead of the one the contract's policy names.
        profile: ``strict``, ``balanced`` or ``lenient`` for this run only.
        cases: Check only these cases (ids or names); every enabled case when left out.
        settings: Overrides the process settings (tests).
        transport: An ``httpx`` transport (tests).

    Returns:
        The run: ``number``, ``state`` (``complete``, or ``running`` for a large contract: read it again with
        ``contract_run_get``), ``verdict``, counts.

    Raises:
        ToolError: A key limited to projects, a bad argument, or a REST refusal — ``[mcp-contract-agent-action-off]``
            when the workspace has not allowed agents to start runs.
    """
    _require_workspace_scope(auth_ctx)
    chosen: list[str] | None = None
    if cases is not None:
        if not isinstance(cases, Sequence) or isinstance(cases, (str, bytes)):
            raise ToolError("cases must be a list of case ids or names.")
        chosen = [_text(f"cases[{index}]", item, required=True) or "" for index, item in enumerate(cases)]
    body = {
        **_base(auth_ctx),
        "contract": _text("contract", contract, required=True),
        "version": _text("version", version),
        "profile": _choice("profile", profile, _PROFILES),
        "cases": chosen,
    }
    return await _call("/run-start", body, settings, transport)
