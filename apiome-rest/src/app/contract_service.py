"""What the saved-contract routes do besides storing — SCT-3.2 (#7386).

:mod:`app.contract_routes` exposes the SCT-3.1 store (:mod:`app.contract_store`) over REST. This
module holds the steps between a request and the store:

* **The bound version** (:func:`load_bound_version`): the version a contract's version policy names
  today — ``pinned:<version>`` that version, ``latest-published`` the project's newest published
  revision, ``every-version`` its newest revision. Its OpenAPI document and its mock settings feed
  the redactor and the advice. A contract whose project is deleted, or that has no such version
  yet, still saves: the advice says why it could not be read.
* **The redactor** (:func:`build_case_redactor`): SCT-3.7's
  :func:`app.contract_redaction.build_redactor` for the bound version, wrapped so a case that is
  saved again unchanged (reorder, enable, another case edited) keeps its stored redaction list
  instead of being redacted a second time, and an edited case keeps the pointers whose value it did
  not change.
* **Advice** (:func:`case_advice`): each case resolved against the bound version's operations. A case
  that resolves to no operation is saved and flagged, never refused.
* **Case list edits** (:func:`add_cases`, :func:`update_case`, :func:`reorder_cases`,
  :func:`remove_case`): every case change is a new whole list for
  :func:`app.contract_store.save_cases`, built from the current cases.
* **Optimistic concurrency** (:func:`parse_if_match`): ``If-Match`` names the content hash of the
  revision the caller edited (the ``ETag`` of a read).
* **References** (:func:`resolve_project_id`, :func:`resolve_team_id`): a project or owner team by
  id or by slug, within the caller's workspace.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .contract_check_graphql import (
    NO_GRAPHQL_SCHEMA,
    OUTCOME_NO_SCHEMA,
    GraphqlChecker,
    graphql_checker,
    is_graphql_exchange,
)
from .contract_check_grpc import OUTCOME_NO_DESCRIPTORS, GrpcChecker, grpc_checker, is_grpc_exchange
from .contract_check_message import OUTCOME_NO_CHANNEL, MessageChecker, is_message_exchange
from .contract_check_resolve import OperationIndex, Resolution, resolve_exchange
from .contract_check_service import OUTCOME_NO_OPERATIONS, CheckError, CheckSpec, load_spec
from .contract_exchange import ExchangeParseError, normalize_exchange
from .contract_model import (
    KIND_SCHEMA,
    KIND_TRACE,
    POLICY_EVERY_VERSION,
    POLICY_LATEST_PUBLISHED,
    ContractInvalidError,
    Redactor,
    pinned_version,
    redact_trace,
)
from .contract_payload import parse_payload
from .contract_redaction import build_redactor
from .contract_trace import parse_trace
from .openapi_spec_schema import SpecSchemas
from .revision_deprecation import is_uuid_string

__all__ = [
    "ADVICE_RESOLVED",
    "ADVICE_UNAVAILABLE",
    "BoundVersion",
    "CODE_PRECONDITION_FAILED",
    "CASE_EDITABLE",
    "SCHEMA_CASE_EDITABLE",
    "TRACE_CASE_EDITABLE",
    "add_cases",
    "build_case_redactor",
    "case_advice",
    "case_input",
    "etag",
    "load_bound_version",
    "parse_if_match",
    "policy_reference",
    "remove_case",
    "reorder_cases",
    "resolve_project_id",
    "resolve_team_id",
    "update_case",
    "version_mock_settings",
]

#: ``contracts-contract-precondition-failed``: ``If-Match`` is not the latest revision's hash.
CODE_PRECONDITION_FAILED = "contracts-contract-precondition-failed"

#: Advice status: the cases were resolved against the bound version.
ADVICE_RESOLVED = "resolved"
#: Advice status: the bound version could not be read, so nothing was resolved.
ADVICE_UNAVAILABLE = "unavailable"

#: Fields of a case a ``PATCH`` may change (the exchange fields and the case keys).
CASE_EDITABLE = frozenset(
    {"name", "expect", "operation", "protocol", "request", "response", "event", "tags", "enabled"}
)
#: What ``PATCH …/cases/{case_id}`` may change on a trace case (SCT-4.3).
TRACE_CASE_EDITABLE = frozenset({"name", "trace", "tags", "enabled"})
#: What ``PATCH …/cases/{case_id}`` may change on a schema case (SCT-9.6).
SCHEMA_CASE_EDITABLE = frozenset({"name", "expect", "payload", "tags", "enabled"})
#: ``case_advice`` outcome of a schema case: the version has its schema, or does not.
OUTCOME_SCHEMA = "schema"
OUTCOME_SCHEMA_MISSING = "schema-missing"

Json = Dict[str, Any]
ExecuteQuery = Callable[..., Any]


@dataclass(frozen=True)
class BoundVersion:
    """The version a contract's policy names today, or why there is none.

    Attributes:
        reference: The ``project/{slug}/{version}`` reference the policy maps to (``None`` when the
            project is deleted).
        document: The version's OpenAPI document, or ``None`` when it could not be read.
        mock_settings: The version's raw ``versions.mock_settings`` (its capture redaction rules).
        version: ``{revision_id, version_label}`` of the version read, or ``None``.
        problem: Why no document was read (one sentence), or ``None``.
        spec: The version as the check engine reads it (SCT-3.6 checks candidate cases against
            it), or ``None`` when it could not be read.
        schemas: The document a schema case's schema is looked up in (SCT-9.6): ``document``, or —
            for a version with nothing to check an exchange against, where ``document`` is ``None``
            and ``problem`` says so — the version's document all the same, as its schemas can still
            be checked. ``None`` when the version could not be read at all.
    """

    reference: Optional[str]
    document: Optional[Mapping[str, Any]] = None
    mock_settings: Any = None
    version: Optional[Json] = None
    problem: Optional[str] = None
    spec: Optional[CheckSpec] = field(default=None, compare=False, repr=False)
    schemas: Optional[Mapping[str, Any]] = field(default=None, compare=False, repr=False)
    _schema_names: List[SpecSchemas] = field(default_factory=list, compare=False, repr=False)
    _index: List[OperationIndex] = field(default_factory=list, compare=False, repr=False)
    _messages: List[Optional[MessageChecker]] = field(default_factory=list, compare=False, repr=False)
    _graphql: List[Optional[GraphqlChecker]] = field(default_factory=list, compare=False, repr=False)
    _grpc: List[Tuple[Optional[GrpcChecker], str]] = field(default_factory=list, compare=False, repr=False)

    def index(self) -> Optional[OperationIndex]:
        """The document's operation index, built once (``None`` without a document)."""
        if self.document is None:
            return None
        if not self._index:
            self._index.append(OperationIndex.from_document(self.document))
        return self._index[0]

    def has_schema(self, schema: str) -> Optional[bool]:
        """Whether the version has the schema a schema case names (SCT-9.6).

        Args:
            schema: A component schema's name, or a JSON Pointer (it starts with ``/``).

        Returns:
            ``None`` when the version could not be read; else whether it has the schema.
        """
        if self.schemas is None:
            return None
        if not self._schema_names:
            self._schema_names.append(SpecSchemas(self.schemas))
        found = self._schema_names[0]
        return (found.at(schema) if schema.startswith("/") else found.named(schema)) is not None

    def resolve(self, exchange: Mapping[str, Any]) -> Resolution:
        """Where a stored exchange lands in the version: an operation, or — for an event message
        (SCT-8.1) — a message of its AsyncAPI document, or — for a GraphQL call (SCT-8.2) — a root
        field of its GraphQL schema, or — for a gRPC call (SCT-8.3) — a method of its protobuf
        descriptors. Each is read on the first case that needs it.

        Args:
            exchange: The stored exchange.

        Returns:
            The resolution.
        """
        if is_graphql_exchange(exchange):
            if not self._graphql:
                self._graphql.append(graphql_checker(self.spec.graphql_sdl() if self.spec is not None else None))
            if self._graphql[0] is None:
                return Resolution(OUTCOME_NO_SCHEMA, NO_GRAPHQL_SCHEMA)
            return self._graphql[0].resolve(exchange)
        if is_grpc_exchange(exchange):
            if not self._grpc:
                self._grpc.append(grpc_checker(self.spec.grpc_source() if self.spec is not None else None))
            checker, reason = self._grpc[0]
            return checker.resolve(exchange) if checker else Resolution(OUTCOME_NO_DESCRIPTORS, reason)
        if not is_message_exchange(exchange):
            return resolve_exchange(self.index() or OperationIndex(), exchange)
        if not self._messages:
            asyncapi = self.spec.asyncapi_document() if self.spec is not None else None
            self._messages.append(MessageChecker(asyncapi) if asyncapi is not None else None)
        if self._messages[0] is None:
            return Resolution(
                OUTCOME_NO_CHANNEL,
                "This version declares no AsyncAPI channels, so a message cannot be checked against it.",
            )
        return self._messages[0].resolve(exchange)


# ----------------------------------------------------------------------------- the bound version


def policy_reference(contract: Mapping[str, Any]) -> Optional[str]:
    """The ``project/{slug}/{version}`` reference a contract's version policy names.

    Args:
        contract: A contract as :func:`app.contract_store.read_contract` reads it.

    Returns:
        ``project/<slug>/<pinned version>``, ``project/<slug>/latest-published`` or
        ``project/<slug>/latest`` (``every-version`` is advised against the newest version); ``None``
        when the project is deleted.
    """
    project = contract.get("project") or {}
    if project.get("deleted") or not project.get("slug"):
        return None
    policy = str(contract.get("version_policy") or POLICY_LATEST_PUBLISHED)
    pinned = pinned_version(policy)
    if pinned is not None:
        version = pinned
    elif policy == POLICY_EVERY_VERSION:
        version = "latest"
    else:
        version = POLICY_LATEST_PUBLISHED
    return f"project/{project['slug']}/{version}"


def version_mock_settings(execute_query: ExecuteQuery, tenant_id: str, revision_id: str) -> Any:
    """A version's raw ``mock_settings``: its capture redaction rules, for a redactor.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        revision_id: The version (a UUID).

    Returns:
        The stored value, or ``None`` when the version has none or is not the tenant's.
    """
    rows = execute_query(
        """
        SELECT v.mock_settings FROM apiome.versions v
        INNER JOIN apiome.projects p ON p.id = v.project_id
        WHERE v.id = %s::uuid AND p.tenant_id = %s::uuid
        """,
        (revision_id, tenant_id),
    )
    return dict(rows[0]).get("mock_settings") if rows else None


def load_bound_version(contract: Mapping[str, Any], tenant_id: str, database: Any) -> BoundVersion:
    """Read the version a contract is bound to today.

    Never raises for a version that cannot be read: a contract is saved whatever its binding, and
    the advice reports the problem.

    Args:
        contract: The contract (see :func:`policy_reference`).
        tenant_id: The caller's tenant.
        database: The database layer (``db``).

    Returns:
        The :class:`BoundVersion`.
    """
    reference = policy_reference(contract)
    if reference is None:
        return BoundVersion(reference=None, problem="The contract's project was deleted.")
    try:
        # A version with no operations is still read: its schemas can be checked (SCT-9.6).
        spec = load_spec(reference, tenant_id=tenant_id, database=database, require_operations=False)
    except CheckError as exc:
        return BoundVersion(reference=reference, problem=exc.message)
    revision_id = str(spec.coordinates.get("revisionId") or "")
    version = {"revision_id": revision_id or None, "version_label": spec.coordinates.get("versionLabel")}
    settings = version_mock_settings(database.execute_query, tenant_id, revision_id) if revision_id else None
    if spec.unreadable is not None:
        # Nothing to check an exchange against: exchanges read the version as they always did
        # (no document, the problem), and only schema cases look into it.
        return BoundVersion(
            reference=reference, mock_settings=settings, version=version, problem=spec.unreadable, schemas=spec.document
        )
    return BoundVersion(
        reference=reference,
        document=spec.document,
        mock_settings=settings,
        version=version,
        spec=spec,
        schemas=spec.document,
    )


# --------------------------------------------------------------------------------- redaction


def _key(exchange: Mapping[str, Any]) -> str:
    """A canonical text of an exchange, to recognise one saved again unchanged."""
    return json.dumps(exchange, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _canonical(case: Mapping[str, Any]) -> Optional[Json]:
    """A stored case's exchange (or trace, or payload) in the canonical form :func:`prepare_case` hands the redactor."""
    try:
        if case.get("kind") == KIND_TRACE:
            return parse_trace(case.get("trace") or {})
        if case.get("kind") == KIND_SCHEMA:
            return parse_payload(case.get("payload") or {})
        return normalize_exchange(case.get("exchange") or {})
    except ExchangeParseError:
        return None


def _stored_payload(case: Mapping[str, Any]) -> Any:
    """What a stored case's redaction pointers point into: its trace, its payload, or its exchange."""
    if case.get("kind") == KIND_SCHEMA:
        return case.get("payload")
    return case.get("trace") if case.get("kind") == KIND_TRACE else case.get("exchange")


def _at(data: Any, pointer: str) -> Tuple[bool, Any]:
    """The value at an RFC 6901 pointer: ``(found, value)``."""
    node = data
    for raw in pointer.split("/")[1:]:
        token = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(node, Mapping) and token in node:
            node = node[token]
        elif isinstance(node, list) and token.isdigit() and int(token) < len(node):
            node = node[int(token)]
        else:
            return False, None
    return True, node


def build_case_redactor(
    bound: BoundVersion,
    *,
    entropy_detection: bool = True,
    previous: Sequence[Optional[Mapping[str, Any]]] = (),
) -> Redactor:
    """The redactor for one save of a contract's cases.

    The SCT-3.7 redactor (built from the bound version's document and mock settings) runs on every
    new or edited exchange. Two things keep a save that does not touch a case from changing it:

    * an exchange identical to one already stored is returned as stored, with its stored
      redaction list (it was redacted when it was saved);
    * an edited case keeps each stored pointer whose value is still the stored (replaced) value —
      a value restored from the spec is not recognisable as redacted on a second pass.

    A trace case (SCT-4.3) is handed over whole: each of its steps is redacted
    (:func:`app.contract_model.redact_trace`) and the pointers point into the trace. A schema case
    (SCT-9.6) is handed over as its payload document: its body is redacted, a replaced value is
    restored from the schema it names, and the pointers point into the document (``/body/…``).

    :func:`app.contract_model.prepare_cases` calls the redactor once per case, in order, so
    ``previous[i]`` is matched to the ``i``-th call.

    Args:
        bound: The contract's bound version.
        entropy_detection: Whether the secret scanner's high-entropy heuristic runs.
        previous: For each case of the new list, in order, the stored case it edits or keeps
            (``None`` for a new case).

    Returns:
        ``(exchange) -> (redacted exchange, pointers)``.
    """
    redact = build_redactor(
        document=bound.document if bound.document is not None else bound.schemas,
        mock_settings=bound.mock_settings,
        entropy_detection=entropy_detection,
    )
    stored: Dict[str, Tuple[Json, List[str]]] = {}
    for case in previous:
        if case is None:
            continue
        canonical = _canonical(case)
        if canonical is not None:
            stored[_key(canonical)] = (canonical, list(case.get("redactions") or []))
    calls = [0]

    def run(exchange: Json) -> Tuple[Json, List[str]]:
        position = calls[0]
        calls[0] += 1
        kept = stored.get(_key(exchange))
        if kept is not None:
            return json.loads(json.dumps(kept[0])), list(kept[1])
        if "steps" in exchange and "workflow" in exchange:
            redacted, pointers = redact_trace(redact, exchange)
        else:
            redacted, pointers = redact(exchange)
        before = previous[position] if position < len(previous) else None
        if before is not None:
            old = _stored_payload(before) or {}
            for pointer in before.get("redactions") or []:
                found_old, old_value = _at(old, pointer)
                found_new, new_value = _at(redacted, pointer)
                if found_old and found_new and old_value == new_value and pointer not in pointers:
                    pointers = [*pointers, pointer]
        return redacted, pointers

    return run


# ------------------------------------------------------------------------------------ advice


def case_advice(bound: BoundVersion, cases: Sequence[Mapping[str, Any]]) -> Json:
    """Resolve each case against the bound version: what a run would check it against.

    Args:
        bound: The contract's bound version.
        cases: The stored cases (see :func:`app.contract_store.list_cases`).

    Returns:
        ``{status, reference, version, reason, unresolved, cases}``: ``status`` is
        :data:`ADVICE_RESOLVED` or :data:`ADVICE_UNAVAILABLE` (``reason`` says why); each case entry
        is ``{id, position, name, resolved, outcome, reason, operation}`` (``operation`` is
        ``{operationId, method, path, pointer}`` or ``None``); ``unresolved`` counts the cases that
        resolve to no operation.
    """
    index = bound.index()
    schema_cases = any(case.get("kind") == KIND_SCHEMA for case in cases)
    if index is None and not (schema_cases and bound.schemas is not None):
        return {
            "status": ADVICE_UNAVAILABLE,
            "reference": bound.reference,
            "version": None,
            "reason": bound.problem,
            "unresolved": 0,
            "cases": [],
        }
    entries: List[Json] = []
    for case in cases:
        if case.get("kind") == KIND_SCHEMA:
            entries.append(_schema_advice(bound, case))
            continue
        if index is None:
            # The version has schemas and no operations: only its schema cases can be placed.
            entries.append(
                {
                    "id": case.get("id"),
                    "position": case.get("position"),
                    "name": case.get("name"),
                    "resolved": False,
                    "outcome": OUTCOME_NO_OPERATIONS,
                    "reason": bound.problem,
                    "operation": None,
                }
            )
            continue
        if case.get("kind") == KIND_TRACE:
            entries.append(_trace_advice(index, case))
            continue
        resolution = bound.resolve(case.get("exchange") or {})
        entries.append(
            {
                "id": case.get("id"),
                "position": case.get("position"),
                "name": case.get("name"),
                "resolved": resolution.resolved,
                "outcome": resolution.outcome,
                "reason": resolution.reason,
                "operation": resolution.operation.to_dict() if resolution.operation is not None else None,
            }
        )
    return {
        "status": ADVICE_RESOLVED,
        "reference": bound.reference,
        "version": bound.version,
        "reason": None,
        "unresolved": sum(1 for entry in entries if not entry["resolved"]),
        "cases": entries,
    }


def _trace_advice(index: OperationIndex, case: Mapping[str, Any]) -> Json:
    """The advice of a trace case: whether every call lands on an operation of the bound version.

    Which workflow step each call is, and whether it holds, is a run's work (SCT-4.2); a save only
    says whether the calls can be placed at all.

    Args:
        index: The bound version's operation index.
        case: The stored trace case.

    Returns:
        ``{id, position, name, resolved, outcome: "trace", reason, operation: None}``.
    """
    steps = list((case.get("trace") or {}).get("steps") or [])
    landed = sum(1 for step in steps if resolve_exchange(index, step).resolved)
    return {
        "id": case.get("id"),
        "position": case.get("position"),
        "name": case.get("name"),
        "resolved": landed == len(steps),
        "outcome": "trace",
        "reason": f"{landed} of {len(steps)} calls land on an operation of this version",
        "operation": None,
    }


def _schema_advice(bound: BoundVersion, case: Mapping[str, Any]) -> Json:
    """The advice of a schema case: whether the bound version has the schema it names.

    Whether the payload satisfies the schema is a run's work; a save only says whether there is a
    schema to check it against.

    Args:
        bound: The contract's bound version (``schemas`` is set).
        case: The stored schema case.

    Returns:
        ``{id, position, name, resolved, outcome: "schema" | "schema-missing", reason, operation: None}``.
    """
    schema = str((case.get("payload") or {}).get("schema") or "")
    found = bool(bound.has_schema(schema))
    return {
        "id": case.get("id"),
        "position": case.get("position"),
        "name": case.get("name"),
        "resolved": found,
        "outcome": OUTCOME_SCHEMA if found else OUTCOME_SCHEMA_MISSING,
        "reason": (
            f"Checked against the schema '{schema}' of this version."
            if found
            else f"This version has no schema '{schema}'; a run fails the case with payload.target."
        ),
        "operation": None,
    }


# ---------------------------------------------------------------------------- case list edits


def case_input(case: Mapping[str, Any]) -> Json:
    """A stored case as :func:`app.contract_model.prepare_case` takes it back (keeping its id).

    Args:
        case: A case as :func:`app.contract_store.list_cases` reads it.

    Returns:
        The exchange with ``id``, ``tags`` and ``enabled`` — for a trace case, ``{kind, name,
        trace, id, tags, enabled}``; for a schema case, ``{kind, payload, id, tags, enabled}``.
    """
    if case.get("kind") == KIND_SCHEMA:
        return {
            "kind": KIND_SCHEMA,
            "payload": dict(case.get("payload") or {}),
            "id": case["id"],
            "tags": list(case.get("tags") or []),
            "enabled": case.get("enabled", True),
        }
    if case.get("kind") == KIND_TRACE:
        return {
            "kind": KIND_TRACE,
            "name": case.get("name"),
            "trace": case.get("trace"),
            "id": case["id"],
            "tags": list(case.get("tags") or []),
            "enabled": case.get("enabled", True),
        }
    return {
        **dict(case.get("exchange") or {}),
        "id": case["id"],
        "tags": list(case.get("tags") or []),
        "enabled": case.get("enabled", True),
    }


def _find(cases: Sequence[Mapping[str, Any]], case_id: str) -> int:
    """The position of a case in the list.

    Raises:
        LookupError: Not a case of this contract.
    """
    for position, case in enumerate(cases):
        if case.get("id") == case_id:
            return position
    raise LookupError(f"No case '{case_id}' in this contract.")


def add_cases(
    current: Sequence[Mapping[str, Any]], new: Sequence[Any], *, position: Optional[int] = None
) -> Tuple[List[Any], List[Optional[Mapping[str, Any]]]]:
    """Insert new cases into the list.

    Args:
        current: The stored cases, in order.
        new: The cases to add (exchanges, with optional ``tags`` and ``enabled``; no ``id``).
        position: Where the first new case goes (0-based); the end when ``None`` or past it.

    Returns:
        ``(cases, previous)``: the whole new list for :func:`app.contract_store.save_cases`, and for
        each entry the stored case it keeps (``None`` for an added one).

    Raises:
        ContractInvalidError: A new case that carries an id, or a negative position.
    """
    if position is not None and position < 0:
        raise ContractInvalidError("the position is 0 or more", location="position")
    for index, raw in enumerate(new):
        if isinstance(raw, Mapping) and raw.get("id") is not None:
            raise ContractInvalidError("a new case has no id yet", location=f"cases[{index}].id")
    at = len(current) if position is None else min(position, len(current))
    kept = [case_input(case) for case in current]
    cases: List[Any] = kept[:at] + list(new) + kept[at:]
    previous: List[Optional[Mapping[str, Any]]] = list(current[:at]) + [None] * len(new) + list(current[at:])
    return cases, previous


def update_case(
    current: Sequence[Mapping[str, Any]], case_id: str, changes: Mapping[str, Any]
) -> Tuple[List[Any], List[Optional[Mapping[str, Any]]]]:
    """Change one case: its name, expectation, operation hint, exchange, tags or enabled flag.

    Args:
        current: The stored cases, in order.
        case_id: The case to change.
        changes: Any of :data:`CASE_EDITABLE` (of :data:`TRACE_CASE_EDITABLE` for a trace case, of
            :data:`SCHEMA_CASE_EDITABLE` for a schema case); ``operation: null`` removes the hint. On
            a schema case ``payload`` replaces the whole document, then ``name`` and ``expect`` are
            written into it.

    Returns:
        ``(cases, previous)`` (see :func:`add_cases`).

    Raises:
        LookupError: Not a case of this contract.
        ContractInvalidError: A field that cannot be changed, or no change at all.
    """
    if not changes:
        raise ContractInvalidError("name at least one field to change", location="body")
    at = _find(current, case_id)
    kind = current[at].get("kind")
    editable, what = {
        KIND_TRACE: (TRACE_CASE_EDITABLE, "a trace case"),
        KIND_SCHEMA: (SCHEMA_CASE_EDITABLE, "a schema case"),
    }.get(str(kind), (CASE_EDITABLE, "an exchange case"))
    unknown = sorted(set(changes) - editable)
    if unknown:
        raise ContractInvalidError(f"`{unknown[0]}` cannot be changed on {what}", location=unknown[0])
    cases: List[Any] = [case_input(case) for case in current]
    edited = dict(cases[at])
    if kind == KIND_SCHEMA:
        cases[at] = _edited_schema_case(edited, changes)
        return cases, list(current)
    for key, value in changes.items():
        if key == "operation" and value is None:
            edited.pop("operation", None)
        elif key == "response" and value is None:
            edited.pop("response", None)
        elif key == "request" and value is None:
            edited.pop("request", None)
        elif key == "event":
            edited["message"] = value  # The route's name for a message case's `message` (SCT-8.1).
        else:
            edited[key] = value
    cases[at] = edited
    return cases, list(current)


def _edited_schema_case(case: Json, changes: Mapping[str, Any]) -> Json:
    """A schema case with a ``PATCH`` applied.

    Args:
        case: The case as :func:`case_input` gives it.
        changes: Fields of :data:`SCHEMA_CASE_EDITABLE`.

    Returns:
        The case: ``payload`` replaced when sent, then ``name`` and ``expect`` written into the
        payload document (which is where a schema case keeps them), ``tags`` and ``enabled`` set.

    Raises:
        ContractInvalidError: A ``payload`` that is not an object.
    """
    edited = dict(case)
    if "payload" in changes:
        if not isinstance(changes["payload"], Mapping):
            raise ContractInvalidError("a schema case's `payload` is an object", location="payload")
        # A new document says its own name and expectation; left out, the case keeps the ones it has.
        kept = {key: case["payload"][key] for key in ("name", "expect") if key in case["payload"]}
        edited["payload"] = {**kept, **dict(changes["payload"])}
    payload = dict(edited["payload"])
    for key in ("name", "expect"):
        if key in changes:
            payload[key] = changes[key]
    edited["payload"] = payload
    for key in ("tags", "enabled"):
        if key in changes:
            edited[key] = changes[key]
    return edited


def reorder_cases(
    current: Sequence[Mapping[str, Any]], order: Sequence[str]
) -> Tuple[List[Any], List[Optional[Mapping[str, Any]]]]:
    """Put the cases in a new order.

    Args:
        current: The stored cases, in order.
        order: Every case id of the contract, once each, in the new order.

    Returns:
        ``(cases, previous)`` (see :func:`add_cases`).

    Raises:
        ContractInvalidError: ``order`` is not exactly the contract's case ids.
    """
    by_id = {case["id"]: case for case in current}
    if len(order) != len(set(order)) or set(order) != set(by_id):
        raise ContractInvalidError("the order names every case of the contract exactly once", location="order")
    ordered = [by_id[case_id] for case_id in order]
    return [case_input(case) for case in ordered], list(ordered)


def remove_case(
    current: Sequence[Mapping[str, Any]], case_id: str
) -> Tuple[List[Any], List[Optional[Mapping[str, Any]]]]:
    """Remove one case (earlier revisions keep it).

    Args:
        current: The stored cases, in order.
        case_id: The case to remove.

    Returns:
        ``(cases, previous)`` (see :func:`add_cases`).

    Raises:
        LookupError: Not a case of this contract.
    """
    at = _find(current, case_id)
    kept = [case for position, case in enumerate(current) if position != at]
    return [case_input(case) for case in kept], list(kept)


# --------------------------------------------------------------------------------- concurrency


def etag(content_hash: Optional[str]) -> Optional[str]:
    """The ``ETag`` of a contract's cases: its latest revision's content hash, quoted."""
    return f'"{content_hash}"' if content_hash else None


def parse_if_match(value: Optional[str]) -> Optional[str]:
    """The revision hash an ``If-Match`` header names.

    Args:
        value: The header (``"<hash>"``, ``<hash>``, ``W/"<hash>"`` or ``*``).

    Returns:
        The hash, or ``None`` when the header is absent or ``*`` (any revision).

    Raises:
        ContractInvalidError: More than one tag (a contract has one current revision).
    """
    if value is None:
        return None
    text = value.strip()
    if not text or text == "*":
        return None
    if "," in text:
        raise ContractInvalidError("If-Match names one revision hash", location="If-Match")
    if text.startswith("W/"):
        text = text[2:]
    return text.strip('"') or None


# -------------------------------------------------------------------------------- references


def _resolve(execute_query: ExecuteQuery, table: str, tenant_id: str, value: Any, location: str) -> str:
    """A live row of the workspace by id or slug; its id.

    Args:
        execute_query: ``db.execute_query``.
        table: ``projects`` or ``teams``.
        tenant_id: The caller's tenant.
        value: An id or a slug.
        location: The request field, for the message.

    Returns:
        The row id. An id is returned as given (the store checks that it is live and the tenant's).

    Raises:
        ContractInvalidError: Not a string, or a slug that names nothing live in the workspace.
    """
    if not isinstance(value, str) or not value.strip():
        raise ContractInvalidError("must be an id or a slug", location=location)
    text = value.strip()
    if is_uuid_string(text):
        return text
    rows = execute_query(
        f"SELECT id::text AS id FROM apiome.{table} WHERE tenant_id = %s::uuid AND slug = %s AND deleted_at IS NULL",
        (tenant_id, text),
    )
    if not rows:
        raise ContractInvalidError(f"no such {location.replace('_', ' ')} in this workspace", location=location)
    return str(dict(rows[0])["id"])


def resolve_project_id(execute_query: ExecuteQuery, tenant_id: str, value: Any) -> str:
    """A project of the workspace by id or slug (see :func:`_resolve`)."""
    return _resolve(execute_query, "projects", tenant_id, value, "project")


def resolve_team_id(execute_query: ExecuteQuery, tenant_id: str, value: Any) -> str:
    """A team of the workspace by id or slug (see :func:`_resolve`)."""
    return _resolve(execute_query, "teams", tenant_id, value, "owner_team")
