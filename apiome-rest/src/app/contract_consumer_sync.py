"""What a saved contract's run says its consumer uses — SCT-7.4 (#7415).

A saved contract (Contracts, SCT-3.1) that names a consumer is evidence of what that consumer uses.
When a run of it finishes, the surface its cases touch is declared in the consumer registry (CTG-4.1)
with the source ``contract``, the way :mod:`app.pact_consumer_sync` declares a published pact's. The
consumer-aware diff, the breaking-publish guardrail and the usage views then count it.

**What a case declares** (:func:`surface_of_run`):

* its operation, as the check resolved it;
* the query, path, header and cookie parameters it sends that the operation declares. A query parameter
  the operation does not declare is kept as unresolved; an undeclared header or cookie is ordinary
  traffic and is left out;
* the keys of its JSON request body;
* the keys of its JSON response body, when the contract reads as a **consumer**. In provider reading the
  response says what the provider answers, not what the consumer reads.

A case that expects a violation (``expect: invalid``) says nothing about use and declares nothing. Each
step of a trace case counts as a case, superseded attempts excepted.

**A schema case declares nothing, and the surface says so** (SCT-9.11, #7486). It names a schema and no
operation, and a declared surface (:class:`app.consumer_contract.ConsumerContractSurface`) holds operations
only: a field is one of an operation's, and change analysis matches through them. So the case is left out
and its schema is kept as unresolved, with the reason ``schema-without-operation``. A contract of schema
cases only therefore declares no use (:func:`app.consumer_contract.declares_use`).

**Which run declares** (:func:`declare_run_surface`): one that checked every enabled case of its revision.
A passed run replaces the contract's surface. A failed or unchecked run declares only while no passed run
has — otherwise the run that fails against a breaking draft would erase the very use it breaks.

**It lives beside the consumer's own surface.** Each saved contract has its own current revision (V476), so
it neither replaces nor is replaced by a pact or a declared selection. It goes when the contract is deleted
or names another consumer (:meth:`app.database.Database.sync_saved_contract_surface`).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from .consumer_contract import (
    REASON_SCHEMA_WITHOUT_OPERATION,
    SOURCE_CONTRACT,
    ConsumerContractField,
    ConsumerContractOperation,
    ConsumerContractSurface,
    UnresolvedInteraction,
    contract_pointers,
    count_fields,
    sort_operations,
)
from .consumer_surface import SpecIndex
from .contract_case_schema import case_schema, schema_label
from .contract_check_styles import parse_cookie_header, split_query_string
from .contract_exchange import media_type
from .contract_model import KIND_SCHEMA, KIND_TRACE
from .pact_contract_import import _body_paths

__all__ = ["MODE_CONSUMER", "declare_run_surface", "surface_of_run"]

#: The reading mode in which a response body says what the consumer reads (SCT-2.3).
MODE_CONSUMER = "consumer"

#: Unresolved entries kept per run, so a contract of 500 large bodies stays a readable row.
MAX_UNRESOLVED = 500

Json = Dict[str, Any]

#: The run to declare: complete, of every enabled case of its revision, of a live contract naming a live
#: consumer of its own project.
_RUN_SQL = """
SELECT r.number, r.verdict, r.version_id::text AS version_id, r.version_label, r.mode, r.actor_label,
       r.contract_id::text AS contract_id, k.project_id::text AS project_id, k.consumer_id::text AS consumer_id
FROM apiome.contract_run r
JOIN apiome.contract_revision rev ON rev.id = r.revision_id AND rev.tenant_id = r.tenant_id
JOIN apiome.contract k ON k.id = r.contract_id AND k.tenant_id = r.tenant_id AND k.deleted_at IS NULL
JOIN apiome.consumer c ON c.id = k.consumer_id AND c.tenant_id = k.tenant_id
                      AND c.project_id = k.project_id AND c.deleted_at IS NULL
WHERE r.id = %s::uuid AND r.tenant_id = %s::uuid AND r.state = 'complete'
  AND r.case_count + COALESCE((r.counts->>'disabled')::int, 0) = rev.case_count
"""

#: The surface the contract declares for that consumer now.
_CURRENT_SQL = """
SELECT source_digest, version_id::text AS version_id, source_metadata
FROM apiome.consumer_contract
WHERE saved_contract_id = %s::uuid AND tenant_id = %s::uuid AND consumer_id = %s::uuid AND is_current
"""


# ----------------------------------------------------------------------------------- reading cases


def _checked_exchanges(
    cases: Sequence[Any], entries: Sequence[Mapping[str, Any]]
) -> Iterator[Tuple[Mapping[str, Any], Mapping[str, Any]]]:
    """Every exchange a run checked, with its report entry.

    Args:
        cases: The run's cases (:class:`app.contract_run_service.RunCase`).
        entries: Their report entries, in the same order.

    Yields:
        ``(exchange, entry)`` per exchange case and per counting step of a trace case. A schema case
        (SCT-9.6) is left out: it names a schema and no operation (see :func:`_left_out_schemas`).
    """
    for case, entry in zip(cases, entries):
        if case.kind == KIND_SCHEMA:
            continue
        if case.kind != KIND_TRACE:
            yield case.exchange, entry
            continue
        steps = case.exchange.get("steps") or []
        for step in entry.get("steps") or []:
            position = step.get("exchange")
            if step.get("superseded") or not isinstance(position, int) or not 0 <= position < len(steps):
                continue
            yield steps[position], step


def _left_out_schemas(cases: Sequence[Any], entries: Sequence[Mapping[str, Any]]) -> List[str]:
    """The schemas of the cases a surface cannot hold, in order and once each.

    Args:
        cases: The run's cases.
        entries: Their report entries, in the same order.

    Returns:
        Schema names, or pointers for schemas without one. A case that expects a violation says nothing
        about use, so its schema is not left out of anything.
    """
    labels = [
        schema_label(case_schema(entry)) or str(case.exchange.get("schema") or "")
        for case, entry in zip(cases, entries)
        if case.kind == KIND_SCHEMA and entry.get("expect") != "invalid"
    ]
    return [label for label in dict.fromkeys(labels) if label]


def _query_names(request: Mapping[str, Any]) -> List[str]:
    """The query parameter names a request sends, in order and once each."""
    names = [str(pair.get("name")) for pair in request.get("query") or []]
    target = str(request.get("url") or request.get("path") or "")
    names.extend(pair.name for pair in split_query_string(urlsplit(target).query))
    return list(dict.fromkeys(names))


def _parameters(operation: Any, entry: Mapping[str, Any], request: Mapping[str, Any]) -> Tuple[List[str], List[str]]:
    """The declared parameters a request sends, and the query names the operation does not declare.

    Args:
        operation: The operation's index entry.
        entry: The exchange's report entry (its path parameters).
        request: The exchange's request.

    Returns:
        ``(declared parameter names, undeclared query names)``.
    """
    headers = request.get("headers") or []
    cookies = [
        name
        for header in headers
        if str(header.get("name", "")).lower() == "cookie"
        for name, _ in parse_cookie_header(str(header.get("value", "")))
    ]
    query = _query_names(request)
    sent = {
        "query": set(query) | {name.split("[", 1)[0] for name in query},  # filter[name]=… sends `filter`
        "header": {str(header.get("name", "")).lower() for header in headers},
        "cookie": set(cookies),
        "path": set((entry.get("resolution") or {}).get("pathParameters") or {}),
    }
    declared: List[str] = []
    in_query: set = set()
    spread = False
    for parameter in operation.parameters:
        name, where = str(parameter.get("name", "")), str(parameter.get("in", ""))
        if where == "query":
            in_query.add(name)
            spread = spread or _spreads(parameter)
        if (name.lower() if where == "header" else name) in sent.get(where, ()):
            declared.append(name)
    unknown = [] if spread else [n for n in query if n not in in_query and n.split("[", 1)[0] not in in_query]
    return declared, unknown


def _spreads(parameter: Mapping[str, Any]) -> bool:
    """Whether a query parameter is sent under other names: an exploded ``form`` object's keys."""
    schema = parameter.get("schema")
    if not isinstance(schema, Mapping):
        return False
    may_be_object = schema.get("type") not in ("string", "integer", "number", "boolean", "array")
    return may_be_object and parameter.get("style", "form") == "form" and parameter.get("explode", True) is not False


def _json_paths(side: Mapping[str, Any]) -> Tuple[List[str], Optional[str]]:
    """The dotted keys of a message's JSON body and the body's media type."""
    body = side.get("body")
    if not isinstance(body, Mapping) or "json" not in body:
        return [], None
    return _body_paths(body["json"]), media_type(body.get("contentType"))


# -------------------------------------------------------------------------------------- the surface


class _Collector:
    """Accumulates operations, their fields and what could not be placed."""

    def __init__(self, index: SpecIndex) -> None:
        self.index = index
        self.operations: Dict[str, ConsumerContractOperation] = {}
        self._fields: Dict[str, set] = {}
        self._unresolved: Dict[Tuple[Any, ...], UnresolvedInteraction] = {}

    @property
    def unresolved(self) -> List[UnresolvedInteraction]:
        """What could not be placed, each thing once (no case is named: the reader may not see contracts)."""
        return list(self._unresolved.values())[:MAX_UNRESOLVED]

    def fail(
        self,
        reason: str,
        message: str,
        method: str,
        path: str,
        status: Optional[str] = None,
        field: Optional[str] = None,
    ) -> None:
        """Keep something that could not be placed."""
        self._unresolved.setdefault(
            (reason, method, path, status, field, message),
            UnresolvedInteraction(
                reason=reason,
                message=message,
                method=method.lower() or None,
                path=path or None,
                status=status,
                field_path=field,
            ),
        )

    def operation(self, entry: Any) -> ConsumerContractOperation:
        """The surface's operation for an index entry, added when it is new."""
        known = self.operations.get(entry.pointer)
        if known is None:
            operation_id, summary = entry.operation.get("operationId"), entry.operation.get("summary")
            known = ConsumerContractOperation(
                method=entry.method,
                path=entry.path,
                pointer=entry.pointer,
                operation_id=operation_id if isinstance(operation_id, str) else None,
                summary=summary if isinstance(summary, str) else None,
            )
            self.operations[entry.pointer] = known
            self._fields[entry.pointer] = set()
        return known

    def fields(
        self,
        entry: Any,
        location: str,
        paths: Iterable[str],
        *,
        status: Optional[str] = None,
        content_type: Optional[str] = None,
    ) -> None:
        """Resolve data paths (or parameter names) and add the fields they name."""
        target = self.operation(entry)
        for path in paths:
            found, reason = self._resolve(entry, location, path, status, content_type)
            if found is None:
                where = f" at status {status}" if status else ""
                message = f"{entry.method.upper()} {entry.path} does not declare {location} field '{path}'{where}"
                self.fail(reason or "field-not-found", message, entry.method, entry.path, status, path)
                continue
            key = (found.location, found.status, found.pointer)
            if key not in self._fields[entry.pointer]:
                self._fields[entry.pointer].add(key)
                target.fields.append(found)

    def _resolve(
        self, entry: Any, location: str, path: str, status: Optional[str], content_type: Optional[str]
    ) -> Tuple[Optional[ConsumerContractField], Optional[str]]:
        """One field under its own media type, else (a range such as ``application/*``) the default one."""
        found, reason = self.index.resolve_field(
            entry, location=location, path=path, status=status, media_type=content_type
        )
        if found is None and reason == "media-type-not-declared" and content_type is not None:
            return self.index.resolve_field(entry, location=location, path=path, status=status)
        return found, reason


def surface_of_run(
    document: Mapping[str, Any],
    cases: Sequence[Any],
    entries: Sequence[Mapping[str, Any]],
    *,
    mode: str,
) -> Tuple[ConsumerContractSurface, List[UnresolvedInteraction]]:
    """The surface a run's cases touch in the specification it checked.

    Args:
        document: The specification's OpenAPI document.
        cases: The run's checked cases (:class:`app.contract_run_service.RunCase`).
        entries: Their report entries, in the same order.
        mode: ``provider`` or ``consumer``; response fields are read only as a consumer.

    Returns:
        ``(surface, what could not be placed)``.
    """
    collector = _Collector(SpecIndex(document))
    for exchange, entry in _checked_exchanges(cases, entries):
        if exchange.get("expect") == "invalid":
            continue
        if exchange.get("protocol", "http") != "http":
            continue  # Event messages and GraphQL and gRPC calls (SCT-8.1 – 8.3) are no HTTP surface.
        request, response = exchange.get("request") or {}, exchange.get("response") or {}
        resolved = (entry.get("resolution") or {}).get("operation")
        operation = (
            collector.index.get_operation(str(resolved.get("method")), str(resolved.get("path"))) if resolved else None
        )
        if operation is None:
            method = str(request.get("method") or "")
            path = urlsplit(str(request.get("url") or request.get("path") or "")).path
            collector.fail(
                "operation-not-found",
                "the specification declares no operation for this case",
                method,
                path,
            )
            continue
        collector.operation(operation)
        declared, unknown = _parameters(operation, entry, request)
        collector.fields(operation, "parameter", declared + unknown)
        paths, content_type = _json_paths(request)
        collector.fields(operation, "request", paths, content_type=content_type)
        if mode == MODE_CONSUMER and response:
            paths, content_type = _json_paths(response)
            status = str(entry.get("responseKey") or response.get("status") or "") or None
            collector.fields(operation, "response", paths, status=status, content_type=content_type)
    for schema in _left_out_schemas(cases, entries):
        message = f"payloads checked against schema '{schema}' reach no operation, so they are not part of the surface"
        collector.fail(REASON_SCHEMA_WITHOUT_OPERATION, message, "", "")
    surface = ConsumerContractSurface(operations=sort_operations(list(collector.operations.values())))
    return surface, collector.unresolved


def _digest(surface: ConsumerContractSurface, unresolved: Sequence[UnresolvedInteraction]) -> str:
    """The identity of what a run declares, so an unchanged surface adds no revision."""
    content = {"surface": surface.model_dump(), "unresolved": [entry.model_dump() for entry in unresolved]}
    return "sha256:" + hashlib.sha256(json.dumps(content, sort_keys=True).encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------------------ declaring it


def declare_run_surface(
    db: Any,
    tenant_id: str,
    run_id: str,
    document: Mapping[str, Any],
    cases: Sequence[Any],
    entries: Sequence[Mapping[str, Any]],
) -> Optional[int]:
    """Declare a finished run's surface for the consumer its contract names.

    Args:
        db: The database.
        tenant_id: The run's tenant.
        run_id: The run that just finished.
        document: The specification it checked.
        cases: The cases it checked.
        entries: Their report entries, in the same order.

    Returns:
        The registry revision written, or ``None`` when there is nothing to declare: the contract names no
        live consumer of its project, the run checked only some cases, a passed run already declared the
        surface and this one did not pass, a newer run did, or nothing changed.
    """
    rows = db.execute_query(_RUN_SQL, (run_id, tenant_id))
    if not rows:
        return None
    run = dict(rows[0])
    found = db.execute_query(_CURRENT_SQL, (run["contract_id"], tenant_id, run["consumer_id"]))
    current = dict(found[0]) if found else None
    if current is not None:
        previous = current.get("source_metadata") or {}
        if int(previous.get("run") or 0) > int(run["number"]):
            return None
        if run["verdict"] != "passed" and previous.get("verdict") == "passed":
            return None
    surface, unresolved = surface_of_run(document, cases, entries, mode=str(run["mode"]))
    if current is None and not surface.operations and not unresolved:
        return None
    digest = _digest(surface, unresolved)
    if (
        current is not None
        and current.get("source_digest") == digest
        and current.get("version_id") == run["version_id"]
        and (current.get("source_metadata") or {}).get("verdict") == run["verdict"]
    ):
        return None
    stored = db.insert_consumer_contract(
        tenant_id=tenant_id,
        project_id=run["project_id"],
        consumer_id=run["consumer_id"],
        surface=surface.model_dump(),
        surface_pointers=contract_pointers(surface),
        operation_count=len(surface.operations),
        field_count=count_fields(surface),
        source=SOURCE_CONTRACT,
        version_id=run["version_id"],
        version_label=run["version_label"],
        unresolved=[entry.model_dump() for entry in unresolved],
        # The contract's handle and name are joined when read, so a reader who may not see contracts
        # does not find them here.
        source_metadata={"run": int(run["number"]), "verdict": run["verdict"], "mode": run["mode"]},
        source_digest=digest,
        actor_label=run["actor_label"],
        saved_contract_id=run["contract_id"],
    )
    return int(stored["revision"]) if stored else None
