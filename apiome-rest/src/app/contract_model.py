"""Saved contracts: the shapes a contract and its cases take before they are stored — SCT-3.1 (#7385).

A **contract** names a project, the versions of it the cases must hold against (its *version
policy*), how the check engine reads them (``profile``, ``mode``, ignore rules) and who it belongs
to (an owner team, a consumer of the CTG-4.1 registry, labels). Its **cases** are SCT-1.3 exchanges
with a name, an expectation, an optional operation hint, tags and an enabled flag — or, since SCT-4.3,
**traces**: a recorded run of an Arazzo workflow (``apiome.contract.trace/v1``, ``kind: trace``),
checked step by step — or, since SCT-9.6, **schema cases**: a bare payload checked against a schema of
the version (``apiome.contract.payload/v1``, ``kind: schema``). Every change to the cases is kept as a
write-once **revision** whose content hash names exactly those cases.

This module is pure (no I/O): it validates what a caller asks to store and builds the rows and the
revision snapshot. :mod:`app.contract_store` writes them (apiome-db V468).

Before a case is stored its exchange goes through a **redactor** (SCT-3.7): a callable that takes the
canonical exchange and returns the exchange to store plus the JSON pointers whose values it replaced.
For a trace case it gets the whole canonical trace, and redacts each step's exchange
(:func:`redact_trace` builds that from an exchange redactor). For a schema case it gets the canonical
payload document and redacts its body (pointers under ``/body``). The store requires one on every case
write, so no caller can save a case without it.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .contract_check_findings import DEFAULT_PROFILE, PROFILES
from .contract_check_policy import PolicyError, parse_ignore_rules
from .contract_check_response import MODES, PROVIDER
from .contract_exchange import MAX_BODY_BYTES, ExchangeParseError, normalize_exchange
from .contract_payload import FORMAT as PAYLOAD_FORMAT
from .contract_payload import MAX_NAME as MAX_PAYLOAD_NAME
from .contract_payload import parse_payload
from .contract_trace import parse_trace

__all__ = [
    "CODE_CONTRACT_INVALID",
    "CODE_CONTRACT_TOO_LARGE",
    "CASE_KINDS",
    "KIND_EXCHANGE",
    "KIND_SCHEMA",
    "KIND_TRACE",
    "MAX_TRACE_STEPS",
    "ContractFields",
    "ContractInvalidError",
    "ContractTooLargeError",
    "MAX_BODY_BYTES",
    "MAX_CASES",
    "MAX_LABELS",
    "POLICY_EVERY_VERSION",
    "POLICY_LATEST_PUBLISHED",
    "POLICY_PINNED_PREFIX",
    "RESERVED_SLUGS",
    "Redactor",
    "StoredCase",
    "cases_hash",
    "check_slug",
    "parse_version_policy",
    "pinned_version",
    "prepare_case",
    "prepare_cases",
    "redact_trace",
    "validate_fields",
]

#: The most cases one contract holds (the database also keeps it: ``position`` is 0–499).
MAX_CASES = 500

#: The most labels on a contract, and tags on a case.
MAX_LABELS = 50

#: A case that is one SCT-1.3 exchange.
KIND_EXCHANGE = "exchange"
#: A case that is a trace: a recorded run of an Arazzo workflow (SCT-4.3).
KIND_TRACE = "trace"
#: A case that is a bare payload checked against a schema of the version (SCT-9.6).
KIND_SCHEMA = "schema"
#: Every case kind (apiome-db V479 keeps the same list).
CASE_KINDS = (KIND_EXCHANGE, KIND_TRACE, KIND_SCHEMA)
#: The most calls one trace case holds. A trace check reads up to 5,000; a saved case is kept
#: smaller, as its 500 siblings are, so one contract stays a size a run can check in one go.
MAX_TRACE_STEPS = 500

#: Handles that are routes beside ``/contracts/{slug}`` (SCT-1.4 reserves them; ``runs`` since SCT-6.5, V473).
RESERVED_SLUGS = ("check", "check-trace", "settings", "runs")

#: Version policy: the latest published version of the bound project.
POLICY_LATEST_PUBLISHED = "latest-published"
#: Version policy: every version of the bound project, drafts included.
POLICY_EVERY_VERSION = "every-version"
#: Version policy prefix: ``pinned:<version label or revision id>``.
POLICY_PINNED_PREFIX = "pinned:"

#: ``contracts-contract-invalid``: a field, a case or a binding cannot be stored.
CODE_CONTRACT_INVALID = "contracts-contract-invalid"
#: ``contracts-contract-too-large``: over 500 cases (a body over 2 MiB is reported by its exchange).
CODE_CONTRACT_TOO_LARGE = "contracts-contract-too-large"

_SLUG = re.compile(r"^[a-z0-9]([a-z0-9-]{0,126}[a-z0-9])?$")
_PINNED = re.compile(r"^[^\s\x00-\x1f\x7f]([^\x00-\x1f\x7f]{0,253}[^\s\x00-\x1f\x7f])?$")
_MAX_NAME = 255
_MAX_DESCRIPTION = 5000
_MAX_LABEL = 100
_CASE_KEYS = frozenset({"tags", "enabled"})
_TRACE_CASE_KEYS = frozenset({"kind", "name", "expect", "trace", "tags", "enabled", "id"})
_SCHEMA_CASE_KEYS = frozenset({"kind", "payload", "tags", "enabled", "id"})

Json = Dict[str, Any]

#: Redaction (SCT-3.7): takes the canonical exchange, returns the exchange to store and the JSON
#: pointers of the values it replaced.
Redactor = Callable[[Json], Tuple[Json, List[str]]]


class ContractInvalidError(ValueError):
    """``contracts-contract-invalid``: what was asked cannot be stored.

    Attributes:
        code: :data:`CODE_CONTRACT_INVALID`.
        location: Where the problem is (``cases[3].request.headers[1]``, ``version_policy``), when known.
    """

    code = CODE_CONTRACT_INVALID

    def __init__(self, message: str, *, location: Optional[str] = None) -> None:
        super().__init__(message)
        self.location = location


class ContractTooLargeError(ContractInvalidError):
    """``contracts-contract-too-large``: more cases than :data:`MAX_CASES`, or a body over 2 MiB."""

    code = CODE_CONTRACT_TOO_LARGE


@dataclass(frozen=True)
class ContractFields:
    """The settings of a contract (everything but its handle and its cases).

    Attributes:
        name: Display name.
        project_id: The bound project (a project of the same workspace).
        version_policy: ``pinned:<version>``, ``latest-published`` or ``every-version``.
        profile: Check strictness profile (``strict`` / ``balanced`` / ``lenient``).
        mode: How responses are read (``provider`` / ``consumer``).
        ignore: Ignore rules as the check request takes them.
        description: Optional free text.
        owner_team_id: Optional owner team.
        consumer_id: Optional consumer of the CTG-4.1 registry.
        labels: Free-form labels.
    """

    name: str
    project_id: str
    version_policy: str = POLICY_LATEST_PUBLISHED
    profile: str = DEFAULT_PROFILE
    mode: str = PROVIDER
    ignore: Tuple[Json, ...] = ()
    description: Optional[str] = None
    owner_team_id: Optional[str] = None
    consumer_id: Optional[str] = None
    labels: Tuple[str, ...] = ()


@dataclass(frozen=True)
class StoredCase:
    """One case as it is stored: the redacted exchange (or trace, or payload) and the columns beside it.

    Attributes:
        name: The case's name.
        exchange: The redacted SCT-1.3 exchange without ``name``, ``expect`` and ``operation`` — or,
            for a trace case, the redacted canonical trace document — or, for a schema case, the
            redacted payload document without ``name`` and ``expect`` (``format``, ``schema``, ``body``).
        expect: ``valid`` or ``invalid`` (a trace case is always ``valid``).
        operation: The operation hint, or ``None`` (always ``None`` for a trace or a schema case).
        tags: Free-form tags.
        enabled: Whether a run checks the case.
        redactions: JSON pointers into ``exchange`` whose values redaction replaced.
        id: The case id to keep when the caller edits an existing case; ``None`` for a new one.
        kind: :data:`KIND_EXCHANGE`, :data:`KIND_TRACE` or :data:`KIND_SCHEMA`.
    """

    name: str
    exchange: Json
    expect: str = "valid"
    operation: Optional[Json] = None
    tags: Tuple[str, ...] = ()
    enabled: bool = True
    redactions: Tuple[str, ...] = ()
    id: Optional[str] = field(default=None, compare=False)
    kind: str = KIND_EXCHANGE

    @property
    def is_trace(self) -> bool:
        """Whether the case is a trace."""
        return self.kind == KIND_TRACE

    @property
    def is_schema(self) -> bool:
        """Whether the case is a payload checked against a schema."""
        return self.kind == KIND_SCHEMA

    def snapshot(self) -> Json:
        """The case as a revision keeps it (no id: a revision names content, not rows).

        Returns:
            ``{name, expect, operation, tags, enabled, exchange, redactions}``, plus
            ``kind: "trace"`` for a trace case and ``kind: "schema"`` for a schema case. An exchange
            case carries no ``kind``, so the hash of every revision saved before the other kinds
            existed is unchanged.
        """
        out: Json = {
            "name": self.name,
            "expect": self.expect,
            "operation": self.operation,
            "tags": list(self.tags),
            "enabled": self.enabled,
            "exchange": self.exchange,
            "redactions": list(self.redactions),
        }
        if self.kind != KIND_EXCHANGE:
            out["kind"] = self.kind
        return out

    def as_input(self) -> Json:
        """The case as a caller sends it: an exchange, ``{kind: "trace", name, trace}`` or
        ``{kind: "schema", payload}``.

        Returns:
            :meth:`as_exchange` for an exchange case; for a trace case its kind, name and trace; for a
            schema case its kind and :meth:`as_payload`.
        """
        if self.is_trace:
            return {"kind": KIND_TRACE, "name": self.name, "trace": self.exchange}
        if self.is_schema:
            return {"kind": KIND_SCHEMA, "payload": self.as_payload()}
        return self.as_exchange()

    def as_payload(self) -> Json:
        """A schema case as one ``apiome.contract.payload/v1`` document again (what a run checks).

        Returns:
            ``format``, ``name``, ``schema``, ``body`` and ``expect``: the stored document with the
            case's name and expectation put back.
        """
        return {
            "format": PAYLOAD_FORMAT,
            "name": self.name,
            "schema": self.exchange.get("schema"),
            "body": self.exchange.get("body"),
            "expect": self.expect,
        }

    def as_exchange(self) -> Json:
        """The case as one SCT-1.3 exchange again (what the check engine reads).

        Returns:
            The exchange with its ``name``, ``expect`` and ``operation`` put back (for a trace or a
            schema case, :meth:`as_input`).
        """
        if self.is_trace or self.is_schema:
            return self.as_input()
        out: Json = {"name": self.name, "protocol": self.exchange.get("protocol", "http")}
        if self.operation is not None:
            out["operation"] = self.operation
        out["expect"] = self.expect
        for side in ("request", "response", "message"):
            if side in self.exchange:
                out[side] = self.exchange[side]
        return out


def check_slug(slug: Any) -> str:
    """Validate a contract handle.

    Args:
        slug: The candidate handle.

    Returns:
        The handle.

    Raises:
        ContractInvalidError: Not lowercase letters, digits and inner hyphens (1–128), or reserved.
    """
    if not isinstance(slug, str) or not _SLUG.match(slug):
        raise ContractInvalidError(
            "a contract handle is 1-128 lowercase letters, digits and inner hyphens", location="slug"
        )
    if slug in RESERVED_SLUGS:
        raise ContractInvalidError(f"`{slug}` is reserved; choose another handle", location="slug")
    return slug


def parse_version_policy(value: Any) -> str:
    """Validate a version policy.

    Args:
        value: ``latest-published``, ``every-version`` or ``pinned:<version>`` where ``<version>``
            is a version label or a revision id (no control characters, no surrounding spaces).

    Returns:
        The policy, unchanged.

    Raises:
        ContractInvalidError: For anything else.
    """
    if value in (POLICY_LATEST_PUBLISHED, POLICY_EVERY_VERSION):
        return str(value)
    if isinstance(value, str) and value.startswith(POLICY_PINNED_PREFIX):
        if _PINNED.match(value[len(POLICY_PINNED_PREFIX) :]):
            return value
    raise ContractInvalidError(
        "the version policy is `pinned:<version>`, `latest-published` or `every-version`",
        location="version_policy",
    )


def pinned_version(policy: str) -> Optional[str]:
    """The version a ``pinned:`` policy names.

    Args:
        policy: A valid version policy.

    Returns:
        The version label or revision id, or ``None`` for the other policies.
    """
    return policy[len(POLICY_PINNED_PREFIX) :] if policy.startswith(POLICY_PINNED_PREFIX) else None


def _text(value: Any, location: str, *, limit: int, required: bool) -> Optional[str]:
    """A trimmed string of at most ``limit`` characters (``None`` when optional and blank)."""
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise ContractInvalidError("must be a string", location=location)
    text = value.strip()
    if not text:
        if required:
            raise ContractInvalidError("must not be blank", location=location)
        return None
    if len(text) > limit:
        raise ContractInvalidError(f"is over {limit} characters", location=location)
    return text


def _names(values: Any, location: str) -> Tuple[str, ...]:
    """Labels or tags: short trimmed strings, duplicates dropped, order kept, at most 50."""
    if values is None:
        return ()
    if not isinstance(values, (list, tuple)):
        raise ContractInvalidError("must be a list of strings", location=location)
    out: List[str] = []
    for index, value in enumerate(values):
        text = _text(value, f"{location}[{index}]", limit=_MAX_LABEL, required=True)
        if text not in out:
            out.append(str(text))
    if len(out) > MAX_LABELS:
        raise ContractInvalidError(f"holds at most {MAX_LABELS} names", location=location)
    return tuple(out)


def validate_fields(fields: ContractFields) -> ContractFields:
    """Validate and normalize a contract's settings.

    Ignore rules are read with the check engine's own parser
    (:func:`app.contract_check_policy.parse_ignore_rules`) and stored in its JSON form, so a saved
    contract accepts exactly what a check request does.

    Args:
        fields: The settings as the caller gave them.

    Returns:
        The settings with trimmed text, deduplicated labels and canonical ignore rules.

    Raises:
        ContractInvalidError: Naming the first field that cannot be stored.
    """
    if not isinstance(fields.project_id, str) or not fields.project_id:
        raise ContractInvalidError("a contract is bound to a project", location="project")
    if fields.profile not in PROFILES:
        raise ContractInvalidError(f"the profile is one of {', '.join(PROFILES)}", location="profile")
    if fields.mode not in MODES:
        raise ContractInvalidError(f"the mode is one of {', '.join(MODES)}", location="mode")
    try:
        rules = parse_ignore_rules(list(fields.ignore or ()))
    except PolicyError as exc:
        raise ContractInvalidError(str(exc), location="ignore") from exc
    if len(rules) > MAX_CASES:
        raise ContractInvalidError(f"at most {MAX_CASES} ignore rules", location="ignore")
    ignore = []
    for rule in rules:
        data = rule.to_dict()
        data.pop("rule", None)
        ignore.append(data)
    return ContractFields(
        name=str(_text(fields.name, "name", limit=_MAX_NAME, required=True)),
        project_id=fields.project_id,
        version_policy=parse_version_policy(fields.version_policy),
        profile=fields.profile,
        mode=fields.mode,
        ignore=tuple(ignore),
        description=_text(fields.description, "description", limit=_MAX_DESCRIPTION, required=False),
        owner_team_id=fields.owner_team_id or None,
        consumer_id=fields.consumer_id or None,
        labels=_names(list(fields.labels or ()), "labels"),
    )


def _default_name(exchange: Mapping[str, Any], index: int) -> str:
    """A case name when none was given: ``GET /pets/1``, ``MESSAGE orders.created``,
    ``GRAPHQL GetUser`` (the operation name), ``GRPC Orders/GetOrder``, else ``Case 4``."""
    message = exchange.get("message")
    if isinstance(message, Mapping) and (message.get("channel") or message.get("messageId")):
        return f"MESSAGE {message.get('channel') or message.get('messageId')}"[:_MAX_NAME]
    if exchange.get("protocol") == "grpc":
        called = exchange.get("operation") or {}
        return f"GRPC {str(called.get('service')).rsplit('.', 1)[-1]}/{called.get('method')}"[:_MAX_NAME]
    request = exchange.get("request")
    if exchange.get("protocol") == "graphql" and isinstance(request, Mapping):
        body = (request.get("body") or {}).get("json")
        name = body.get("operationName") if isinstance(body, Mapping) else None
        return f"GRAPHQL {name}"[:_MAX_NAME] if isinstance(name, str) and name.strip() else f"Case {index + 1}"
    if isinstance(request, Mapping) and request.get("method"):
        target = request.get("path") or request.get("url") or ""
        name = f"{request['method']} {target}".strip()
        return name[:_MAX_NAME]
    return f"Case {index + 1}"


def prepare_case(raw: Any, *, redact: Redactor, index: int = 0) -> StoredCase:
    """Validate one case, redact it, and split it into the stored columns.

    Args:
        raw: An SCT-1.3 exchange (``name``, ``protocol``, ``operation``, ``expect``, ``request``,
            ``response`` — or ``message`` for an event message, SCT-8.1) plus the case keys ``tags``
            and ``enabled``, and ``id`` to keep an existing case's id — or a trace case,
            ``{kind: "trace", trace, name, tags, enabled, id}`` — or a schema case,
            ``{kind: "schema", payload, tags, enabled, id}``.
        redact: The SCT-3.7 redactor every stored exchange goes through.
        index: The case's position, for messages and the default name.

    Returns:
        The case to store.

    Raises:
        ContractTooLargeError: A body over 2 MiB, before or after redaction.
        ContractInvalidError: Not an exchange, or a redactor that returned something that is not one.
    """
    where = f"cases[{index}]"
    if not isinstance(raw, Mapping):
        raise ContractInvalidError("a case is a JSON object", location=where)
    kind = raw.get("kind", KIND_EXCHANGE)
    if kind not in CASE_KINDS:
        raise ContractInvalidError(f"`kind` is one of {', '.join(CASE_KINDS)}", location=f"{where}.kind")
    if kind == KIND_TRACE:
        return _prepare_trace_case(raw, redact=redact, index=index)
    if kind == KIND_SCHEMA:
        return _prepare_schema_case(raw, redact=redact, index=index)
    case_id = raw.get("id")
    if case_id is not None and not isinstance(case_id, str):
        raise ContractInvalidError("must be a string", location=f"{where}.id")
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ContractInvalidError("must be true or false", location=f"{where}.enabled")
    tags = _names(raw.get("tags"), f"{where}.tags")
    exchange_in = {key: value for key, value in raw.items() if key not in _CASE_KEYS and key not in ("id", "kind")}
    exchange = _exchange(exchange_in, where=where, index=index)
    redacted, pointers = redact(exchange)
    stored = _exchange(redacted, where=where, index=index)
    if not isinstance(pointers, (list, tuple)) or not all(isinstance(p, str) for p in pointers):
        raise ContractInvalidError("redaction returned an unreadable list of pointers", location=where)
    name = stored.get("name") or _default_name(stored, index)
    return StoredCase(
        name=str(_text(name, f"{where}.name", limit=_MAX_NAME, required=True)),
        exchange={
            key: value for key, value in stored.items() if key in ("protocol", "request", "response", "message")
        },
        expect=stored["expect"],
        operation=stored.get("operation"),
        tags=tags,
        enabled=enabled,
        redactions=tuple(pointers),
        id=case_id,
    )


def redact_trace(redact: Redactor, trace: Json) -> Tuple[Json, List[str]]:
    """Redact every step of a trace with an exchange redactor.

    Args:
        redact: An SCT-3.7 exchange redactor.
        trace: A canonical trace (:func:`app.contract_trace.parse_trace`).

    Returns:
        ``(trace, pointers)``: the trace with each step's exchange redacted (its ``stepId`` kept), and
        the replaced values' pointers into the trace (``/steps/2/request/headers/0/value``).
    """
    steps: List[Json] = []
    pointers: List[str] = []
    for position, step in enumerate(trace.get("steps") or []):
        exchange = {key: value for key, value in step.items() if key != "stepId"}
        redacted, replaced = redact(exchange)
        out: Json = {"stepId": step["stepId"]} if "stepId" in step else {}
        out.update(redacted)
        steps.append(out)
        pointers.extend(f"/steps/{position}{pointer}" for pointer in replaced)
    return {**trace, "steps": steps}, pointers


def _trace(value: Any, *, where: str) -> Json:
    """:func:`parse_trace`, its errors turned into contract errors located under ``where``."""
    try:
        trace = parse_trace(value)
    except ExchangeParseError as exc:
        error_type = ContractTooLargeError if exc.code == "LIMIT_EXCEEDED" else ContractInvalidError
        location = f"{where}.{exc.location}" if exc.location and exc.location != "trace" else where
        raise error_type(str(exc), location=location) from exc
    if len(trace["steps"]) > MAX_TRACE_STEPS:
        raise ContractTooLargeError(
            f"a trace case holds at most {MAX_TRACE_STEPS} calls; this one has {len(trace['steps']):,}",
            location=f"{where}.steps",
        )
    return trace


def _prepare_trace_case(raw: Mapping[str, Any], *, redact: Redactor, index: int) -> StoredCase:
    """Validate one trace case, redact its steps, and split it into the stored columns.

    Args:
        raw: ``{kind: "trace", trace, name?, tags?, enabled?, id?}``; ``expect`` may only be ``valid``.
        redact: The redactor; it is handed the whole canonical trace.
        index: The case's position.

    Returns:
        The case to store (``kind`` :data:`KIND_TRACE`).

    Raises:
        ContractInvalidError: An unknown key, a missing or invalid trace, ``expect: invalid``.
        ContractTooLargeError: Over :data:`MAX_TRACE_STEPS` calls, or a body over 2 MiB.
    """
    where = f"cases[{index}]"
    unknown = sorted(set(raw) - _TRACE_CASE_KEYS)
    if unknown:
        raise ContractInvalidError(
            f"a trace case takes `trace`, `name`, `tags` and `enabled`, not `{unknown[0]}`",
            location=f"{where}.{unknown[0]}",
        )
    if raw.get("expect", "valid") != "valid":
        raise ContractInvalidError("a trace case is always `valid`", location=f"{where}.expect")
    case_id = raw.get("id")
    if case_id is not None and not isinstance(case_id, str):
        raise ContractInvalidError("must be a string", location=f"{where}.id")
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ContractInvalidError("must be true or false", location=f"{where}.enabled")
    if "trace" not in raw:
        raise ContractInvalidError("a trace case holds a `trace`", location=f"{where}.trace")
    trace = _trace(raw["trace"], where=f"{where}.trace")
    redacted, pointers = redact(trace)
    if not isinstance(pointers, (list, tuple)) or not all(isinstance(p, str) for p in pointers):
        raise ContractInvalidError("redaction returned an unreadable list of pointers", location=where)
    stored = _trace(redacted, where=f"{where}.trace")
    name = raw.get("name") or f"Trace of {stored['workflow']['id']}"
    return StoredCase(
        name=str(_text(name, f"{where}.name", limit=_MAX_NAME, required=True)),
        exchange=stored,
        tags=_names(raw.get("tags"), f"{where}.tags"),
        enabled=enabled,
        redactions=tuple(pointers),
        id=case_id,
        kind=KIND_TRACE,
    )


def _payload(value: Any, *, where: str) -> Json:
    """:func:`parse_payload`, its errors turned into contract errors located under ``where``."""
    try:
        return parse_payload(value)
    except ExchangeParseError as exc:
        error_type = ContractTooLargeError if exc.code == "LIMIT_EXCEEDED" else ContractInvalidError
        location = f"{where}.{exc.location}" if exc.location and exc.location != "payload" else where
        raise error_type(str(exc), location=location) from exc


def _prepare_schema_case(raw: Mapping[str, Any], *, redact: Redactor, index: int) -> StoredCase:
    """Validate one schema case, redact its body, and split it into the stored columns.

    Args:
        raw: ``{kind: "schema", payload, tags?, enabled?, id?}``; ``payload`` is an
            ``apiome.contract.payload/v1`` document, which holds the case's ``name`` and ``expect``.
        redact: The redactor; it is handed the whole canonical payload document and answers pointers
            into it (``/body/json/card/number``).
        index: The case's position.

    Returns:
        The case to store (``kind`` :data:`KIND_SCHEMA`); its name is the document's, else
        ``Payload for <schema>``.

    Raises:
        ContractInvalidError: An unknown key, a missing or invalid payload document.
        ContractTooLargeError: A body over 2 MiB, before or after redaction.
    """
    where = f"cases[{index}]"
    unknown = sorted(set(raw) - _SCHEMA_CASE_KEYS)
    if unknown:
        raise ContractInvalidError(
            f"a schema case takes `payload`, `tags` and `enabled`, not `{unknown[0]}`; "
            "its name and `expect` are part of the payload document",
            location=f"{where}.{unknown[0]}",
        )
    case_id = raw.get("id")
    if case_id is not None and not isinstance(case_id, str):
        raise ContractInvalidError("must be a string", location=f"{where}.id")
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ContractInvalidError("must be true or false", location=f"{where}.enabled")
    if "payload" not in raw:
        raise ContractInvalidError("a schema case holds a `payload`", location=f"{where}.payload")
    payload = _payload(raw["payload"], where=f"{where}.payload")
    redacted, pointers = redact(payload)
    if not isinstance(pointers, (list, tuple)) or not all(isinstance(p, str) for p in pointers):
        raise ContractInvalidError("redaction returned an unreadable list of pointers", location=where)
    stored = _payload(redacted, where=f"{where}.payload")
    name = stored.get("name") or f"Payload for {stored['schema']}"[:MAX_PAYLOAD_NAME]
    return StoredCase(
        name=str(_text(name, f"{where}.payload.name", limit=_MAX_NAME, required=True)),
        exchange={"format": PAYLOAD_FORMAT, "schema": stored["schema"], "body": stored["body"]},
        expect=stored["expect"],
        tags=_names(raw.get("tags"), f"{where}.tags"),
        enabled=enabled,
        redactions=tuple(pointers),
        id=case_id,
        kind=KIND_SCHEMA,
    )


def _exchange(value: Any, *, where: str, index: int) -> Json:
    """:func:`normalize_exchange`, its errors turned into contract errors."""
    try:
        return normalize_exchange(value, where=where, index=index)
    except ExchangeParseError as exc:
        error_type = ContractTooLargeError if exc.code == "LIMIT_EXCEEDED" else ContractInvalidError
        raise error_type(str(exc), location=exc.location or where) from exc


def prepare_cases(raws: Sequence[Any], *, redact: Redactor) -> List[StoredCase]:
    """Validate and redact a contract's cases, in order.

    Args:
        raws: The cases (see :func:`prepare_case`).
        redact: The SCT-3.7 redactor.

    Returns:
        The cases to store.

    Raises:
        ContractTooLargeError: More than :data:`MAX_CASES` cases, or a body over 2 MiB.
        ContractInvalidError: A case that cannot be stored, or an id given twice.
    """
    if not isinstance(raws, (list, tuple)):
        raise ContractInvalidError("cases must be a list", location="cases")
    if len(raws) > MAX_CASES:
        raise ContractTooLargeError(
            f"a contract holds at most {MAX_CASES} cases; {len(raws):,} were sent", location="cases"
        )
    cases = [prepare_case(raw, redact=redact, index=index) for index, raw in enumerate(raws)]
    ids = [case.id for case in cases if case.id]
    if len(ids) != len(set(ids)):
        raise ContractInvalidError("a case id is given twice", location="cases")
    return cases


def cases_hash(cases: Sequence[StoredCase]) -> str:
    """The content hash of a revision: SHA-256 of the canonical JSON of its snapshot.

    Canonical JSON: keys sorted, no whitespace, UTF-8. The same cases in the same order always give
    the same hash; ids and timestamps are not part of it.

    Args:
        cases: The cases, in order.

    Returns:
        64 lowercase hex characters.
    """
    snapshot = [case.snapshot() for case in cases]
    data = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()
