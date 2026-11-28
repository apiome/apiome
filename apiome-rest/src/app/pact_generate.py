"""Turn captured mock calls into a Pact v4 document — the pact generation engine, PFX-9.2 (#7320).

A consumer that ran against the hosted mock with ``X-Mock-Capture`` (PFX-9.1) left a capture
session: every call, as stored after redaction, with the spec's path template, the status and
where the answer came from. Raw calls are not a contract — ids vary, values are examples, and the
mock answered several times for the same thing — so this module derives one:

1. **Grouping.** Calls are grouped by operation (method + spec path), status and provider state;
   each group becomes one interaction. Calls injected by chaos mode, calls nothing in the spec
   matched, and calls the mock refused are left out — each one listed in the report with its
   reason, never dropped silently.
2. **Provider states** come from what produced the answer: the ``X-Mock-Scenario`` behind a
   scenario answer (the state is named after the scenario), or the stateful ``X-Mock-Session``
   behind a session answer ("a resource exists at /invoices/{id}"). Path parameter values are the
   state's ``params``.
3. **Matching.** ``exact`` keeps the first call's values; ``type`` widens every response value to
   "any value of this type" (Pact ``type`` on ``$``, cascading); ``spec`` does the same and adds the
   spec's formats and patterns (``uuid``, ``date-time``, ``date``, ``pattern``; integers stay
   integers). The request path is matched by the spec's parameter shapes in ``type`` and ``spec``
   modes. A matcher is only written when every captured value satisfies it.
4. **Response fields.** All returned: a field is expected when it appears in *every* response of
   the group; one that some responses lack, or whose type varies, is left out with the reason.
   Only what was read (PFX-9.8): of those, only the fields the consumer's field-usage reports
   (:mod:`app.pact_field_usage`) say it read — reading an object or array keeps everything under
   it. An operation no report covers keeps every field, and its report row says so.
5. **Redaction.** A response field the mock's redaction rules removed is restored from the spec's
   example (with a ``type`` matcher, so the placeholder is never an exact expectation), or left out
   when the spec gives none — reported either way.
6. **Overrides** set one field's matcher (``uuid``, ``datetime``, ``regex``, …) or leave it out
   (``omit``). An override that matches nothing, or whose matcher a captured value does not
   satisfy, is reported as not applied with the reason.
7. **Protocols** (PFX-9.8). Each captured call names its ``protocol``. REST calls become
   ``Synchronous/HTTP`` interactions as above; GraphQL operations become GraphQL-over-HTTP
   interactions (the ``POST`` of ``{query, variables, operationName}`` PFX-3.7 verifies), grouped
   by operation rather than by path; gRPC calls become protobuf-plugin ``Synchronous/Messages``
   interactions with the version's descriptors filed in ``metadata.plugins``
   (:mod:`app.pact_generate_grpc`); event-channel messages become ``Asynchronous/Messages``
   interactions. A call whose protocol cannot be expressed (a streaming gRPC method, no
   descriptors) is excluded with the reason.

Pure and deterministic: equal inputs give byte-equal pacts, so republishing a session that did not
change keeps the pact's content address. No I/O; :mod:`app.pact_generate_store` reads the inputs.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

from .pact_field_usage import PROTOCOLS, path_text, protocol_of_operation
from .pact_generate_grpc import GrpcDescriptors
from .pact_generate_spec import DATE_REGEX, DATETIME_REGEX, FORMAT_REGEXES, UUID_REGEX, SpecView, anchored_pattern
from .pact_matching_rules import parse_path, select_path
from .pact_plugin_grpc import GRPC_STATUS_NAMES
from .pact_value_match import matcher_problem

__all__ = [
    "EXCLUSION_REASONS",
    "FIELD_MODES",
    "NO_USAGE_REASON",
    "NOT_READ_REASON",
    "MATCHING_MODES",
    "MAX_OVERRIDES",
    "OVERRIDE_MATCHERS",
    "PACT_SPECIFICATION",
    "FieldOverride",
    "GenerateOptions",
    "Generation",
    "generate_pact",
    "override_problem",
    "rule_path_text",
]

#: The specification version every generated pact declares.
PACT_SPECIFICATION = "4.0"

#: ``matching``: how far response values are widened.
MATCHING_MODES = ("exact", "type", "spec")

#: ``fields``: which response fields are expected. ``read`` needs field-usage reports (PFX-9.8).
FIELD_MODES = ("all", "read")

#: Why an operation keeps every field under ``fields: read``.
NO_USAGE_REASON = "No field-usage report covers this operation, so every returned field is kept."

#: Why a field is left out under ``fields: read``.
NOT_READ_REASON = "Not read by the consumer (field-usage report)."

#: Most "not read" rows listed per interaction (the count of the rest is said).
_MAX_NOT_READ = 100

#: What an override may set a field to.
OVERRIDE_MATCHERS = (
    "exact",
    "type",
    "integer",
    "number",
    "decimal",
    "boolean",
    "uuid",
    "datetime",
    "date",
    "regex",
    "omit",
)

#: At most this many overrides in one request.
MAX_OVERRIDES = 200

#: Why a call is left out, by stored ``origin``.
EXCLUSION_REASONS: Dict[str, str] = {
    "chaos": "Injected by chaos mode, so not something the provider promises; left out.",
    "off-spec": "Nothing in the spec matched this call, so a pact cannot be checked against it; left out.",
    "rejected": "The mock refused the request itself, so the request does not satisfy the spec; left out.",
}

#: Most notes kept per interaction (the count of the rest is said).
_MAX_NOTES = 20

#: Most call ids listed per interaction.
_MAX_CALL_IDS = 50

#: Matchers by override name.
_OVERRIDE_RULES: Dict[str, Dict[str, Any]] = {
    "exact": {"match": "equality"},
    "type": {"match": "type"},
    "integer": {"match": "integer"},
    "number": {"match": "number"},
    "decimal": {"match": "decimal"},
    "boolean": {"match": "boolean"},
    "uuid": {"match": "regex", "regex": UUID_REGEX},
    "datetime": {"match": "regex", "regex": DATETIME_REGEX},
    "date": {"match": "regex", "regex": DATE_REGEX},
}

_TYPE = {"match": "type"}
_NULL = {"match": "null"}

#: Steps of a rule path: ``str`` keys, and ``None`` for "every item of an array".
Steps = Tuple[Optional[str], ...]


# =================================================================================================
# Inputs
# =================================================================================================


@dataclass(frozen=True)
class FieldOverride:
    """One per-field override of the generated response matching.

    Attributes:
        interaction: The operation, ``"<METHOD> <spec path>"`` (``"POST /invoices"``).
        path: The response body field as a Pact path (``$.id``, ``$.items[*].issued_at``).
        match: One of :data:`OVERRIDE_MATCHERS`.
        status: Only the interaction with this status.
        state: Only the interaction with this provider state.
        regex: The expression, for ``match: regex``.
    """

    interaction: str
    path: str
    match: str
    status: Optional[int] = None
    state: Optional[str] = None
    regex: Optional[str] = None


@dataclass(frozen=True)
class GenerateOptions:
    """How to derive the pact.

    Attributes:
        matching: One of :data:`MATCHING_MODES`.
        overrides: Per-field overrides, applied in order.
        leave_out: Descriptions of interactions to keep out of the pact (PFX-9.3); each is
            reported in ``Generation.left_out_interactions``, never dropped silently.
        fields: One of :data:`FIELD_MODES`.
        field_usage: For ``fields: read``: per operation key (``GET /invoices/{id}``,
            ``graphql query GetInvoice`` …), the steps of every path the consumer read
            (:func:`app.pact_field_usage.read_steps`).
    """

    matching: str = "type"
    overrides: Tuple[FieldOverride, ...] = ()
    leave_out: Tuple[str, ...] = ()
    fields: str = "all"
    field_usage: Mapping[str, Any] = field(default_factory=dict)


def override_problem(override: FieldOverride) -> Optional[str]:
    """Why an override cannot be used at all, or ``None``.

    Args:
        override: The override as requested.

    Returns:
        The reason (an unknown matcher, an unreadable path, a regex that does not compile, …).
    """
    if override.match not in OVERRIDE_MATCHERS:
        return f"match must be one of {', '.join(OVERRIDE_MATCHERS)}"
    method, _, template = override.interaction.strip().partition(" ")
    if protocol_of_operation(override.interaction.strip()) != "http":
        if not template.strip():
            return "interaction must name the operation, e.g. 'graphql query GetInvoice'"
    elif not method or not template.startswith("/"):
        return "interaction must read '<METHOD> <spec path>', e.g. 'POST /invoices'"
    steps = parse_path(override.path)
    if steps is None:
        return f"'{override.path}' is not a Pact path such as $.id or $.items[*].id"
    if not steps and override.match == "omit":
        return "the whole body cannot be omitted; leave the interaction out instead"
    if override.match == "regex":
        if not override.regex:
            return "match 'regex' needs a regex"
        try:
            re.compile(override.regex)
        except re.error as exc:
            return f"the regex does not compile: {exc}"
    elif override.regex is not None:
        return "regex is only read with match 'regex'"
    return None


# =================================================================================================
# Small helpers
# =================================================================================================


def rule_path_text(steps: Sequence[Any]) -> str:
    """Rule-path steps as a Pact path: ``$.items[*].id``, ``$['a-b']``.

    Args:
        steps: ``str`` keys, ``int`` indexes and ``None`` for ``[*]``.

    Returns:
        The path text.
    """
    out = ["$"]
    for step in steps:
        if step is None:
            out.append("[*]")
        elif isinstance(step, int):
            out.append(f"[{step}]")
        elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", step):
            out.append(f".{step}")
        else:
            escaped = step.replace("\\", "\\\\").replace("'", "\\'")
            out.append(f"['{escaped}']")
    return "".join(out)


def _kind(value: Any) -> str:
    """A value's JSON type, integers and decimals both ``number`` (as Pact's ``type`` compares them)."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "unknown"


def _media_type(section: Mapping[str, Any]) -> Optional[str]:
    """The media type of a stored request or response, parameters removed."""
    declared = section.get("mediaType")
    if not isinstance(declared, str) or not declared:
        headers = section.get("headers") if isinstance(section.get("headers"), Mapping) else {}
        declared = next((str(v) for k, v in headers.items() if str(k).lower() == "content-type"), "")
    kind = declared.split(";", 1)[0].strip().lower()
    return kind or None


def _is_json(media_type: Optional[str]) -> bool:
    return bool(media_type) and ("json" in media_type)  # application/json, application/problem+json, …


def _redacted_steps(call: Mapping[str, Any], prefix: str) -> Dict[Steps, str]:
    """The fields redaction removed from one part of a call, as rule-path steps.

    Args:
        call: The stored call.
        prefix: ``/response/body`` or ``/request/body`` (or a header / query prefix).

    Returns:
        Steps (array indexes as ``None``) → the reason the mock gave. The part's own root, when the
        whole body was dropped, is ``()``.
    """
    found: Dict[Steps, str] = {}
    for decision in call.get("redactions") or []:
        pointer = str(decision.get("pointer") or "")
        if pointer != prefix and not pointer.startswith(prefix + "/"):
            continue
        tokens = [t.replace("~1", "/").replace("~0", "~") for t in pointer[len(prefix) :].split("/")[1:]]
        steps: Steps = tuple(None if t.isdigit() else t for t in tokens)
        found.setdefault(steps, str(decision.get("reason") or decision.get("rule") or "removed by redaction"))
    return found


def _query_map(call: Mapping[str, Any]) -> Dict[str, List[str]]:
    """The stored query as Pact 4's ``{name: [values]}``, in the order sent."""
    out: Dict[str, List[str]] = {}
    for item in (call.get("request") or {}).get("query") or []:
        if isinstance(item, Mapping) and isinstance(item.get("name"), str):
            out.setdefault(item["name"], []).append(str(item.get("value", "")))
    return out


def _body(content: Any, media_type: Optional[str]) -> Dict[str, Any]:
    """A Pact 4 body."""
    return {"content": content, "contentType": media_type or "application/json", "encoded": False}


def _rules_section(rules: Mapping[Steps, Tuple[str, List[Dict[str, Any]]]]) -> Dict[str, Any]:
    """Rules as Pact 4 ``matchingRules.body``, ``$`` first, then by path."""
    ordered = sorted(rules.items(), key=lambda item: (len(item[0]) > 0, rule_path_text(item[0])))
    return {rule_path_text(steps): {"combine": combine, "matchers": matchers} for steps, (combine, matchers) in ordered}


# =================================================================================================
# Grouping and provider states
# =================================================================================================


@dataclass
class _Group:
    """The calls that become one interaction."""

    method: str
    template: str
    status: int
    state: Optional[str]
    state_source: Optional[str]
    calls: List[Dict[str, Any]] = field(default_factory=list)
    protocol: str = "http"
    key: str = ""

    @property
    def operation(self) -> str:
        """The operation key: ``GET /invoices/{id}``, ``graphql query GetInvoice``, ``grpc /a.B/C`` …"""
        return self.key or f"{self.method} {self.template}"


def _state(call: Mapping[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """The provider state behind a call's answer, and where it came from.

    Returns:
        ``(name, source)``: a scenario answer is in state ``<scenario>``; a stateful session answer
        to a path with parameters is in state ``a resource exists at <path>`` (``no resource exists
        at <path>`` for a 404), and to a collection
        ``resources created earlier exist at <path>`` — except a ``POST`` to a collection, which
        creates rather than depends on anything; every other answer has no state.
    """
    origin = call.get("origin")
    template = str(call.get("path_template") or "")
    if origin == "scenario" and call.get("scenario"):
        return str(call["scenario"]), "scenario"
    if origin == "session":
        if "{" in template:
            if int(call.get("status") or 0) == 404:
                return f"no resource exists at {template}", "session"
            return f"a resource exists at {template}", "session"
        if str(call.get("method", "")).upper() == "POST":
            return None, None
        return f"resources created earlier exist at {template}", "session"
    return None, None


def _protocol(call: Mapping[str, Any]) -> str:
    """A stored call's protocol (``http`` for rows captured before PFX-9.8)."""
    protocol = str(call.get("protocol") or "http")
    return protocol if protocol in PROTOCOLS else "http"


def _operation_key(call: Mapping[str, Any], protocol: str) -> str:
    """The key a call is grouped by: the method and spec path, or the stored operation key."""
    if protocol == "http":
        return f"{str(call.get('method', '')).upper()} {call.get('path_template')}"
    stored = call.get("operation_key")
    if isinstance(stored, str) and stored.strip():
        return stored.strip()
    fallback = {"graphql": "graphql operation", "grpc": "grpc", "message": "message"}[protocol]
    return f"{fallback} {call.get('path_template')}"


def _exclusion(call: Mapping[str, Any]) -> Optional[str]:
    """Why a call cannot be part of the pact, or ``None``."""
    origin = str(call.get("origin") or "")
    if origin in EXCLUSION_REASONS:
        reason = EXCLUSION_REASONS[origin]
        detail = call.get("origin_detail")
        return f"{reason} ({detail})" if detail and origin == "rejected" else reason
    if not call.get("path_template"):
        return EXCLUSION_REASONS["off-spec"]
    return None


_METHOD_ORDER = {m: i for i, m in enumerate(("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE"))}


def _group_calls(calls: Sequence[Mapping[str, Any]]) -> Tuple[List[_Group], List[Dict[str, Any]]]:
    """Split calls into interaction groups and exclusions.

    Args:
        calls: Stored calls, in the order they were made.

    Returns:
        ``(groups, excluded)``: groups sorted by spec path, method, status and state; one exclusion
        row per left-out call, in call order.
    """
    groups: Dict[Tuple[str, str, int, str], _Group] = {}
    excluded: List[Dict[str, Any]] = []
    for call in calls:
        reason = _exclusion(call)
        if reason:
            excluded.append(
                {
                    "call_id": str(call.get("id")),
                    "method": str(call.get("method", "")).upper(),
                    "path": call.get("path"),
                    "status": call.get("status"),
                    "origin": call.get("origin"),
                    "reason": reason,
                }
            )
            continue
        protocol = _protocol(call)
        state, source = _state(call) if protocol == "http" else _protocol_state(call)
        operation = _operation_key(call, protocol)
        key = (
            _PROTOCOL_ORDER[protocol],
            str(call["path_template"]) if protocol == "http" else operation,
            str(call["method"]).upper(),
            int(call["status"]),
            state or "",
        )
        if key not in groups:
            groups[key] = _Group(
                key[2], str(call["path_template"]), key[3], state, source, protocol=protocol,
                key="" if protocol == "http" else operation,
            )
        groups[key].calls.append(dict(call))
    ordered = sorted(
        groups.items(), key=lambda item: (item[0][0], item[0][1], _METHOD_ORDER.get(item[0][2], 99), item[0][2:])
    )
    return [group for _, group in ordered], excluded


#: REST interactions first, then GraphQL, gRPC and messages.
_PROTOCOL_ORDER = {protocol: index for index, protocol in enumerate(PROTOCOLS)}


def _protocol_state(call: Mapping[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """The provider state behind a GraphQL, gRPC or message capture: its scenario, if any."""
    if call.get("origin") == "scenario" and call.get("scenario"):
        return str(call["scenario"]), "scenario"
    return None, None


# =================================================================================================
# Response bodies
# =================================================================================================


class _Body:
    """The response body of one interaction being derived: example, rules and what was left out."""

    def __init__(self, spec: SpecView, schema: Optional[Dict[str, Any]], redacted: List[Dict[Steps, str]]) -> None:
        self.spec = spec
        self.schema = schema
        self.redacted = redacted
        self.rules: Dict[Steps, Tuple[str, List[Dict[str, Any]]]] = {}
        self.values: Dict[Steps, List[Any]] = {}
        self.left_out: List[Dict[str, str]] = []
        self.restored: List[Dict[str, str]] = []

    # -- redaction ------------------------------------------------------------------------------

    def restore(self, steps: Steps, reason: str) -> Tuple[bool, Any]:
        """A redacted field's value from the spec, with a ``type`` matcher; or record it left out.

        Args:
            steps: Where the field is.
            reason: The redaction's reason.

        Returns:
            ``(kept, example)``.
        """
        concrete = [0 if step is None else step for step in steps]
        found, example = self.spec.example_for(self.spec.schema_at(self.schema, concrete))
        path = rule_path_text(steps)
        if not found:
            self.left_out.append(
                {"path": path, "reason": f"Removed by redaction ({reason}) and the spec gives no example."}
            )
            return False, None
        self.rules[steps] = ("AND", [dict(_TYPE)])
        self.restored.append({"path": path, "handling": "example", "reason": reason})
        return True, example

    # -- merging (type and spec modes) ------------------------------------------------------------

    def merge(self, items: List[Tuple[int, Any]], steps: Steps) -> Tuple[bool, Any]:
        """Merge the values found at one location across calls into one example.

        Args:
            items: ``(call index, value)`` for every value at this location.
            steps: The location.

        Returns:
            ``(kept, example)``; a location that cannot be expected is recorded in ``left_out``.
        """
        kinds = {_kind(value) for _, value in items}
        path = rule_path_text(steps)
        if "null" in kinds and len(kinds) == 2:
            other = next(kind for kind in kinds if kind != "null")
            if other in ("object", "array"):
                self.left_out.append({"path": path, "reason": f"null in some responses, an {other} in others."})
                return False, None
            example = next(value for _, value in items if value is not None)
            self.rules[steps] = ("OR", [dict(_TYPE), dict(_NULL)])
            self.values[steps] = [value for _, value in items]
            return True, example
        if len(kinds) > 1:
            self.left_out.append(
                {"path": path, "reason": f"Its type varied between responses ({', '.join(sorted(kinds))})."}
            )
            return False, None
        kind = next(iter(kinds))
        if kind == "object":
            return True, self._merge_object(items, steps)
        if kind == "array":
            elements = [(index, element) for index, value in items for element in value]
            if not elements:
                return True, []
            kept, example = self.merge(elements, steps + (None,))
            return True, [example] if kept else []
        self.values[steps] = [value for _, value in items]
        return True, items[0][1]

    def _merge_object(self, items: List[Tuple[int, Any]], steps: Steps) -> Dict[str, Any]:
        keys: List[str] = []
        for _, value in items:
            keys.extend(key for key in value if key not in keys)
        # A field redaction removed from every response is not in any value; it is still expected.
        for index, _ in items:
            for redacted in sorted(self.redacted[index], key=lambda found: rule_path_text(found)):
                if len(redacted) == len(steps) + 1 and redacted[: len(steps)] == steps and redacted[-1] is not None:
                    if redacted[-1] not in keys:
                        keys.append(str(redacted[-1]))
        merged: Dict[str, Any] = {}
        for key in keys:
            child = steps + (key,)
            present = [(index, value[key]) for index, value in items if key in value]
            missing = [index for index, value in items if key not in value]
            redacted = [index for index in missing if child in self.redacted[index]]
            if len(redacted) < len(missing):
                reason = f"Not in every response (in {len(items) - len(missing)} of {len(items)}"
                reason += f"; removed by redaction in {len(redacted)})." if redacted else ")."
                self.left_out.append({"path": rule_path_text(child), "reason": reason})
                continue
            if not present:
                kept, example = self.restore(child, self.redacted[redacted[0]][child])
            else:
                kept, example = self.merge(present, child)
            if kept:
                merged[key] = example
        return merged

    # -- spec mode ----------------------------------------------------------------------------------

    def add_spec_rules(self, notes: List[str]) -> None:
        """Add the spec's formats, patterns and integer types at each scalar location.

        A rule is only added when every captured value at the location satisfies it; otherwise
        the location keeps its ``type`` rule and a note says why.

        Args:
            notes: The interaction's notes, appended to.
        """
        for steps, values in sorted(self.values.items(), key=lambda item: rule_path_text(item[0])):
            if steps in self.rules:
                continue
            concrete = [0 if step is None else step for step in steps]
            schema = self.spec.schema_at(self.schema, concrete) if self.schema else None
            if not schema:
                continue
            matcher = _spec_matcher(schema, values)
            if matcher is None:
                continue
            failing = _first_failing(matcher, values)
            if failing is not _MISSING:
                notes.append(
                    f"{rule_path_text(steps)} keeps a type match: the captured value {json.dumps(failing)} "
                    f"does not satisfy the spec's {_matcher_label(matcher)}."
                )
                continue
            self.rules[steps] = ("AND", [matcher])


_MISSING = object()


def _first_failing(matcher: Mapping[str, Any], values: Sequence[Any]) -> Any:
    """The first value that does not satisfy a matcher, or ``_MISSING`` when all do.

    Each distinct value is judged once: a session of thousands of calls repeats values, and a
    tenant-supplied override ``regex`` is run by the verifier's engine under its own timeout.
    """
    seen: set = set()
    for value in values:
        key = json.dumps(value, sort_keys=True)
        if key in seen:
            continue
        seen.add(key)
        if matcher_problem(matcher, value) is not None:
            return value
    return _MISSING


def _spec_matcher(schema: Mapping[str, Any], values: Sequence[Any]) -> Optional[Dict[str, Any]]:
    """The matcher the spec implies for a scalar, or ``None`` when ``type`` says it all."""
    sample = next((value for value in values if value is not None), None)
    raw_types = schema.get("type")
    types = {raw_types} if isinstance(raw_types, str) else set(raw_types or [])
    if isinstance(sample, str):
        fmt = schema.get("format")
        if isinstance(fmt, str) and fmt in FORMAT_REGEXES:
            return {"match": "regex", "regex": FORMAT_REGEXES[fmt]}
        pattern = schema.get("pattern")
        if isinstance(pattern, str) and pattern:
            return {"match": "regex", "regex": anchored_pattern(pattern)}
        return None
    if isinstance(sample, bool):
        return None
    if isinstance(sample, (int, float)) and "integer" in types:
        return {"match": "integer"}
    return None


def _matcher_label(matcher: Mapping[str, Any]) -> str:
    if matcher.get("match") == "regex":
        return f"pattern /{matcher.get('regex')}/"
    return str(matcher.get("match"))


# =================================================================================================
# Interactions
# =================================================================================================


@dataclass
class _Interaction:
    """One interaction and its report row."""

    pact: Dict[str, Any]
    report: Dict[str, Any]
    group: _Group
    body: Optional[Dict[str, Any]] = None
    output_type: Optional[str] = None


def _note(notes: List[str], text: str) -> None:
    if text not in notes:
        notes.append(text)


def _path_rule(spec: SpecView, group: _Group, notes: List[str]) -> Optional[Dict[str, Any]]:
    """The regex the request path is matched by, checked against every captured path."""
    if "{" not in group.template:
        return None
    paths = [str(call.get("path") or "") for call in group.calls]
    for pattern in (spec.path_regex(group.method, group.template), spec.generic_path_regex(group.template)):
        if all(re.fullmatch(pattern, path) for path in paths):
            return {"combine": "AND", "matchers": [{"match": "regex", "regex": pattern}]}
    _note(notes, "The request path is matched exactly: a captured path does not fit the spec's path template.")
    return None


def _request(
    spec: SpecView, group: _Group, mode: str, notes: List[str], left_out: List[Dict[str, str]]
) -> Dict[str, Any]:
    """The interaction's request, from the first call of the group.

    Only the headers the spec declares as parameters (and ``Content-Type`` for a body) are kept:
    the rest are the client's, not the contract's. The request is the first call's — a provider
    replays exactly one request — and the notes say when the other calls differed.
    """
    first = group.calls[0]
    stored = first.get("request") or {}
    request: Dict[str, Any] = {"method": group.method, "path": str(first.get("path") or "")}
    query = _query_map(first)
    if query:
        request["query"] = query
    if any(_query_map(call) != query for call in group.calls[1:]):
        _note(notes, "The query differed between calls; the first call's is kept.")
    redacted_headers = _redacted_steps(first, "/request/headers")
    declared = spec.parameter_schemas(group.method, group.template, "header")
    headers: Dict[str, List[str]] = {}
    undeclared: List[str] = []
    for name, value in sorted((stored.get("headers") or {}).items(), key=lambda item: str(item[0]).lower()):
        lowered = str(name).lower()
        if lowered in declared and lowered != "content-type":
            headers[str(name)] = [str(value)]
        elif lowered != "content-type":
            undeclared.append(lowered)
    if undeclared:
        _note(notes, f"Request headers the spec does not declare are left out: {', '.join(undeclared)}.")
    for name in sorted(declared):
        if (name,) in redacted_headers:
            left_out.append(
                {"path": f"request header {name}", "reason": f"Removed by redaction ({redacted_headers[(name,)]})."}
            )
    media_type = _media_type(stored)
    body = stored.get("body")
    if body is not None:
        headers["Content-Type"] = [media_type or "application/json"]
        request["body"] = _body(body, media_type)
        if any((call.get("request") or {}).get("body") != body for call in group.calls[1:]):
            _note(notes, "Request bodies differed between calls; the first call's is kept.")
        for steps, reason in sorted(
            _redacted_steps(first, "/request/body").items(), key=lambda i: rule_path_text(i[0])
        ):
            left_out.append({"path": f"request {rule_path_text(steps)}", "reason": f"Removed by redaction ({reason})."})
    if headers:
        request["headers"] = dict(sorted(headers.items(), key=lambda item: item[0].lower()))
    if mode != "exact":
        rule = _path_rule(spec, group, notes)
        if rule:
            request["matchingRules"] = {"path": rule}
    return request


def _response(spec: SpecView, group: _Group, mode: str, notes: List[str]) -> Tuple[Dict[str, Any], Optional[_Body]]:
    """The interaction's response: status, ``Content-Type``, and the derived body and rules."""
    first = group.calls[0]
    stored = first.get("response") or {}
    response: Dict[str, Any] = {"status": group.status}
    media_type = _media_type(stored)
    bodies = [(call.get("response") or {}).get("body") for call in group.calls]
    whole = [_redacted_steps(call, "/response/body").get(()) for call in group.calls]
    if all(body is None for body in bodies):
        if any(whole):
            _note(notes, f"The response body was not stored ({next(r for r in whole if r)}); any body is accepted.")
        return response, None
    if media_type:
        response["headers"] = {"Content-Type": [media_type]}
    if not _is_json(media_type) or not all(isinstance(body, (dict, list)) for body in bodies if body is not None):
        response["body"] = _body(bodies[0], media_type)
        _note(notes, "The response body is not JSON; it is expected exactly as the first call returned it.")
        return response, None
    present = [(index, body) for index, body in enumerate(bodies) if body is not None]
    if len(present) < len(bodies):
        _note(notes, "Some responses had no body; the body is taken from those that had one.")
    schema = spec.response_schema(group.method, group.template, group.status, media_type)
    derived = _Body(spec, schema, [_redacted_steps(call, "/response/body") for call in group.calls])
    if mode == "exact":
        example = copy.deepcopy(present[0][1])
        for steps, reason in sorted(derived.redacted[present[0][0]].items(), key=lambda i: rule_path_text(i[0])):
            if steps:
                _restore_exact(derived, example, steps, reason)
        if any(body != present[0][1] for _, body in present[1:]):
            _note(notes, f"{len(present) - 1} other call(s) returned different values; exact matching keeps the first.")
    else:
        _kept, example = derived.merge(present, ())
        derived.rules.setdefault((), ("AND", [dict(_TYPE)]))
        if mode == "spec":
            derived.add_spec_rules(notes)
    response["body"] = _body(example, media_type)
    return response, derived


def _restore_exact(derived: _Body, example: Any, steps: Steps, reason: str) -> None:
    """Put a redacted field back into an exact example (the field's parent must still be there)."""
    parent: Any = example
    for step in steps[:-1]:
        if step is None:
            parent = parent[0] if isinstance(parent, list) and parent else None
        else:
            parent = parent.get(step) if isinstance(parent, dict) else None
    last = steps[-1]
    if not isinstance(parent, dict) or last is None:
        derived.left_out.append({"path": rule_path_text(steps), "reason": f"Removed by redaction ({reason})."})
        return
    kept, value = derived.restore(steps, reason)
    if kept:
        parent[last] = value


def _description(group: _Group) -> str:
    """An interaction's description: ``GET /invoices/{id} returns 200 given …`` and the like."""
    if group.protocol == "http":
        text = f"{group.method} {group.template} returns {group.status}"
    elif group.protocol == "grpc":
        text = f"{group.operation} returns {GRPC_STATUS_NAMES.get(group.status, str(group.status)).upper()}"
    elif group.protocol == "message":
        text = group.operation
    else:
        text = f"{group.operation} returns {group.status}"
    return f"{text} given {group.state}" if group.state else text


def _read_only(derived: _Body, body: Dict[str, Any], read: FrozenSet[Steps], notes: List[str]) -> List[Dict[str, str]]:
    """Keep only the fields the consumer read in a derived response body (``fields: read``).

    A read path keeps its field and everything under it; the fields on the way to a read path are
    kept as containers. Every other field is removed, with its rules and captured values.

    Args:
        derived: The derived body (its rules and values are pruned too).
        body: The Pact body ``{"content": …}``; its content is replaced.
        read: The steps the consumer read.
        notes: The interaction's notes, appended to.

    Returns:
        One ``left_out`` row per removed field (at most :data:`_MAX_NOT_READ`, then a count).
    """
    if () in read:
        return []
    prefixes = {path[:size] for path in read for size in range(len(path))}
    removed: List[Steps] = []

    def walk(value: Any, steps: Steps) -> Any:
        if isinstance(value, dict):
            kept: Dict[str, Any] = {}
            for key, child_value in value.items():
                child = steps + (key,)
                if child in read:
                    kept[key] = child_value
                elif child in prefixes:
                    kept[key] = walk(child_value, child)
                else:
                    removed.append(child)
            return kept
        if isinstance(value, list):
            child = steps + (None,)
            if child in read:
                return value
            if child in prefixes:
                return [walk(item, child) for item in value]
            if value:
                removed.append(child)
            return []
        return value

    body["content"] = walk(body.get("content"), ())
    for steps in list(derived.rules):
        if any(steps[: len(gone)] == gone for gone in removed):
            del derived.rules[steps]
    for steps in list(derived.values):
        if any(steps[: len(gone)] == gone for gone in removed):
            del derived.values[steps]
    present = _present_steps(body["content"], ())
    missing = sorted(path_text(path) for path in read if path not in present)
    if missing:
        shown = ", ".join(missing[:10]) + (f" and {len(missing) - 10} more" if len(missing) > 10 else "")
        _note(notes, f"The consumer read {shown}, which no kept response field holds (see left out).")
    rows = [{"path": rule_path_text(steps), "reason": NOT_READ_REASON} for steps in removed[:_MAX_NOT_READ]]
    if len(removed) > _MAX_NOT_READ:
        rows.append({"path": "…", "reason": f"{len(removed) - _MAX_NOT_READ} more fields not read by the consumer."})
    return rows


def _present_steps(value: Any, steps: Steps) -> set:
    """Every location in a value, as steps (array items as ``None``)."""
    found = {steps}
    if isinstance(value, dict):
        for key, child in value.items():
            found |= _present_steps(child, steps + (key,))
    elif isinstance(value, list):
        for item in value:
            found |= _present_steps(item, steps + (None,))
    return found


def _excluded_rows(group: _Group, reason: str) -> List[Dict[str, Any]]:
    """One exclusion row per call of a group that cannot become an interaction."""
    return [
        {
            "call_id": str(call.get("id")),
            "method": str(call.get("method", "")).upper(),
            "path": call.get("path"),
            "status": call.get("status"),
            "origin": call.get("origin"),
            "reason": reason,
        }
        for call in group.calls
    ]


def _interaction(
    spec: SpecView, group: _Group, options: GenerateOptions, grpc: Optional[GrpcDescriptors] = None
) -> Tuple[Optional[_Interaction], Optional[str]]:
    """Build one interaction and its report row.

    Args:
        spec: The mocked spec revision (OpenAPI; REST only).
        group: The calls.
        options: Matching mode, fields and field usage.
        grpc: The version's descriptors, for a gRPC group.

    Returns:
        ``(interaction, None)``, or ``(None, why)`` when the group's protocol cannot be expressed.
    """
    mode = options.matching
    notes: List[str] = []
    left_out: List[Dict[str, str]] = []
    method_info = None
    if group.protocol == "grpc":
        if grpc is None:
            return None, "The mocked version's protobuf descriptors could not be built, so a gRPC pact cannot carry it."
        method_info = grpc.method(group.template)
        if method_info is None:
            return None, f"The mocked version's descriptors declare no method {group.template}."
        if method_info.streaming:
            return None, f"{group.template} streams; a protobuf-plugin pact replays one unary call, so it is left out."
    description = _description(group)
    first = group.calls[0]
    pact: Dict[str, Any] = {"type": "Synchronous/HTTP", "description": description}
    if group.state:
        state: Dict[str, Any] = {"name": group.state}
        params = spec.path_parameters(group.template, str(first.get("path") or "")) if group.protocol == "http" else {}
        if params:
            state["params"] = params
        pact["providerStates"] = [state]
    if any(call.get("origin") == "forced" for call in group.calls):
        _note(notes, "The status was forced with Prefer: code=; the provider must be able to return it.")
    if group.protocol != "http" and mode == "spec":
        _note(notes, "The spec gives no JSON Schema for this protocol's responses, so values are matched by type.")
    request = _request(spec, group, mode, notes, left_out) if group.protocol in ("http", "graphql") else None
    response, derived = _response(spec, group, mode, notes)
    if derived is not None:
        left_out.extend(derived.left_out)
    body = response.get("body") if isinstance(response.get("body"), dict) else None
    fields_used = "all"
    if options.fields == "read" and body is not None and derived is not None:
        read = options.field_usage.get(group.operation)
        if read is None:
            _note(notes, NO_USAGE_REASON)
        else:
            fields_used = "read"
            left_out.extend(_read_only(derived, body, read, notes))
    if group.protocol in ("http", "graphql"):
        pact["request"] = request
        pact["response"] = response
    elif group.protocol == "message":
        pact["type"] = "Asynchronous/Messages"
        media_type = (body or {}).get("contentType") or "application/json"
        pact["contents"] = body or _body(None, media_type)
        pact["metadata"] = {"contentType": media_type, "channel": str(first.get("path") or group.template)}
    else:
        assert grpc is not None and method_info is not None
        pact = _grpc_shell(pact, group, grpc, method_info, first, notes)
        if pact.get("_problem"):
            return None, pact["_problem"]
    report = {
        "description": description,
        "operation": group.operation,
        "protocol": group.protocol,
        "status": group.status,
        "state": group.state,
        "state_source": group.state_source,
        "calls": len(group.calls),
        "call_ids": [str(call.get("id")) for call in group.calls[:_MAX_CALL_IDS]],
        "distinct_paths": len({call.get("path") for call in group.calls}),
        "fields": fields_used,
        "notes": notes,
        "left_out": left_out,
        "redacted": derived.restored if derived is not None else [],
    }
    interaction = _Interaction(
        pact=pact,
        report=report,
        group=group,
        body=body,
        output_type=method_info.output_type if method_info is not None else None,
    )
    interaction.report["_body"] = derived  # removed before the report is returned
    return interaction, None


def _grpc_shell(
    pact: Dict[str, Any], group: _Group, grpc: GrpcDescriptors, method: Any, first: Mapping[str, Any], notes: List[str]
) -> Dict[str, Any]:
    """A protobuf-plugin interaction with its request encoded; the reply is encoded by :func:`_finish`."""
    contents, problem = grpc.contents(method.input_type, (first.get("request") or {}).get("body"))
    if contents is None:
        return {"_problem": f"The request cannot be encoded: {problem}."}
    sent = (first.get("request") or {}).get("body")
    if any((call.get("request") or {}).get("body") != sent for call in group.calls[1:]):
        _note(notes, "Request messages differed between calls; the first call's is kept.")
    shell: Dict[str, Any] = {
        "type": "Synchronous/Messages",
        "transport": "grpc",
        "description": pact["description"],
        "pluginConfiguration": {"protobuf": {"descriptorKey": grpc.key, "service": method.plugin_service}},
        "request": {"contents": contents},
        "response": [{}],
    }
    if "providerStates" in pact:
        shell["providerStates"] = pact["providerStates"]
    if group.status != 0:
        name = GRPC_STATUS_NAMES.get(group.status, str(group.status)).upper()
        shell["response"][0]["metadata"] = {"grpc-status": name}
    return shell


def _finish(item: _Interaction, derived: Optional[_Body], grpc: Optional[GrpcDescriptors]) -> Optional[str]:
    """Place the derived rules where the interaction's kind files them, and encode a gRPC reply.

    Returns:
        Why the interaction cannot be kept, or ``None``.
    """
    rules = {"body": _rules_section(derived.rules)} if derived is not None and derived.rules else None
    protocol = item.group.protocol
    if protocol in ("http", "graphql"):
        if rules:
            item.pact["response"]["matchingRules"] = rules
    elif protocol == "message":
        if rules:
            item.pact["matchingRules"] = {"content": rules["body"]}
    elif item.group.status == 0 and item.body is not None and grpc is not None and item.output_type:
        contents, problem = grpc.contents(item.output_type, item.body.get("content"))
        if contents is None:
            return f"The reply cannot be encoded: {problem}."
        reply = item.pact["response"][0]
        reply["contents"] = contents
        if rules:
            reply["matchingRules"] = rules
    return None


# =================================================================================================
# Overrides
# =================================================================================================


def _apply_override(interactions: Sequence[_Interaction], override: FieldOverride) -> Dict[str, Any]:
    """Apply one override; return its report row."""
    row: Dict[str, Any] = {
        "interaction": override.interaction,
        "path": override.path,
        "match": override.match,
        "status": override.status,
        "state": override.state,
        "applied_to": [],
        "not_applied": [],
        "reason": None,
    }
    problem = override_problem(override)
    if problem:
        row["reason"] = problem
        return row
    wanted = override.interaction.strip()
    if protocol_of_operation(wanted) == "http":
        method, _, template = wanted.partition(" ")
        wanted = f"{method.upper()} {template.strip()}"
    steps = parse_path(override.path) or []
    targets = [
        item
        for item in interactions
        if item.group.operation == wanted
        and (override.status is None or item.group.status == override.status)
        and (override.state is None or item.group.state == override.state)
    ]
    if not targets:
        row["reason"] = "No interaction of the pact matches this operation, status and state."
        return row
    problems: List[Dict[str, str]] = []

    def skip(item: _Interaction, why: str) -> None:
        problems.append({"interaction": item.report["description"], "reason": why})

    for item in targets:
        body = item.body
        derived: Optional[_Body] = item.report.get("_body")
        if not isinstance(body, dict) or derived is None:
            skip(item, "The response has no JSON body.")
            continue
        located = select_path(body["content"], steps)
        if not located:
            skip(item, f"No field at {override.path} in the response.")
            continue
        key: Steps = tuple(None if step is None or isinstance(step, int) else step for step in steps)
        if override.match == "omit":
            _omit(body["content"], steps)
            for existing in [s for s in derived.rules if s[: len(key)] == key]:
                del derived.rules[existing]
            item.report["left_out"].append({"path": override.path, "reason": "Left out by an override."})
            item.report["redacted"] = [r for r in item.report["redacted"] if not r["path"].startswith(override.path)]
            row["applied_to"].append(item.report["description"])
            continue
        matcher = (
            {"match": "regex", "regex": override.regex}
            if override.match == "regex"
            else dict(_OVERRIDE_RULES[override.match])
        )
        values = derived.values.get(key) or [value for _, value in located]
        if override.match not in ("exact", "type"):
            failing = _first_failing(matcher, values)
            if failing is not _MISSING:
                skip(item, f"The captured value {json.dumps(failing)} does not satisfy {_matcher_label(matcher)}.")
                continue
        if override.match == "exact" and len({json.dumps(v, sort_keys=True) for v in values}) > 1:
            skip(item, f"The calls returned different values at {override.path}.")
            continue
        derived.rules[key] = ("AND", [matcher])
        row["applied_to"].append(item.report["description"])
    row["not_applied"] = problems
    if not row["applied_to"]:
        row["reason"] = "It applied to no interaction; see not_applied."
    return row


def _omit(content: Any, steps: Sequence[Any]) -> None:
    """Remove every value a path selects from an example."""
    *parents, last = steps
    for _tokens, parent in select_path(content, parents):
        if last is None:
            if isinstance(parent, dict):
                parent.clear()
            elif isinstance(parent, list):
                parent.clear()
        elif isinstance(parent, dict):
            parent.pop(last, None)
        elif isinstance(parent, list) and isinstance(last, int) and last < len(parent):
            parent.pop(last)


# =================================================================================================
# The pact
# =================================================================================================


@dataclass
class Generation:
    """A generated pact and how it was derived.

    Attributes:
        pact: The Pact v4 document, or ``None`` when no call could become an interaction.
        interactions: One report row per interaction, in pact order.
        excluded: One row per call left out, with the reason.
        overrides: One row per override: what it applied to, or why it did not apply.
        empty_reason: Why there is no pact, when ``pact`` is ``None``.
        left_out_interactions: One row per interaction ``GenerateOptions.leave_out`` named: the
            interaction's report row with ``reason``, or ``description`` and ``reason`` alone when
            the session has no such interaction.
    """

    pact: Optional[Dict[str, Any]]
    interactions: List[Dict[str, Any]]
    excluded: List[Dict[str, Any]]
    overrides: List[Dict[str, Any]]
    empty_reason: Optional[str] = None
    left_out_interactions: List[Dict[str, Any]] = field(default_factory=list)


def generate_pact(
    calls: Sequence[Mapping[str, Any]],
    *,
    spec: SpecView,
    consumer: str,
    provider: str,
    options: GenerateOptions,
    metadata: Optional[Mapping[str, Any]] = None,
    grpc: Optional[GrpcDescriptors] = None,
) -> Generation:
    """Derive a Pact v4 document from captured calls.

    Args:
        calls: The session's stored calls, in the order they were made (``mock_consumer_capture_call``
            rows: ``id``, ``method``, ``path``, ``path_template``, ``status``, ``origin``,
            ``origin_detail``, ``scenario``, ``request``, ``response``, ``redactions``).
        spec: The mocked spec revision.
        consumer: The consumer's name.
        provider: The provider's name.
        options: Matching mode and overrides.
        metadata: Written under ``metadata.apiome`` (it does not change the content address).
        grpc: The mocked version's protobuf descriptors, for gRPC calls (PFX-9.8); without them a
            gRPC call is excluded with the reason.

    Returns:
        The :class:`Generation`.

    Raises:
        ValueError: For a matching mode outside :data:`MATCHING_MODES` or a fields mode outside
            :data:`FIELD_MODES`.
    """
    if options.matching not in MATCHING_MODES:
        raise ValueError(f"matching must be one of {', '.join(MATCHING_MODES)}")
    if options.fields not in FIELD_MODES:
        raise ValueError(f"fields must be one of {', '.join(FIELD_MODES)}")
    groups, excluded = _group_calls(calls)
    interactions: List[_Interaction] = []
    for group in groups:
        built, reason = _interaction(spec, group, options, grpc)
        if built is None:
            excluded.extend(_excluded_rows(group, reason or "It cannot be expressed in a pact."))
        else:
            interactions.append(built)
    overrides = [_apply_override(interactions, override) for override in options.overrides]
    finished: List[_Interaction] = []
    for item in interactions:
        derived: Optional[_Body] = item.report.pop("_body", None)
        problem = _finish(item, derived, grpc)
        if problem:
            excluded.extend(_excluded_rows(item.group, problem))
            continue
        finished.append(item)
        item.report["rules"] = len(derived.rules) if derived is not None else 0
        if len(item.report["notes"]) > _MAX_NOTES:
            more = len(item.report["notes"]) - _MAX_NOTES
            item.report["notes"] = item.report["notes"][:_MAX_NOTES] + [f"…and {more} more."]
    interactions, left_out = _leave_out(finished, options.leave_out)
    if not interactions:
        if not calls:
            reason = "The session holds no calls."
        elif any(row.get("calls") for row in left_out):
            reason = "Every interaction was left out, so there is nothing to put in a pact."
        else:
            reason = "Nothing here matches the spec, so there is nothing to put in a pact."
        return Generation(None, [], excluded, overrides, empty_reason=reason, left_out_interactions=left_out)
    document: Dict[str, Any] = {
        "consumer": {"name": consumer},
        "provider": {"name": provider},
        "interactions": [item.pact for item in interactions],
        "metadata": {"pactSpecification": {"version": PACT_SPECIFICATION}},
    }
    if grpc is not None and any(item.group.protocol == "grpc" for item in interactions):
        document["metadata"]["plugins"] = [grpc.plugin_metadata()]
    if metadata:
        document["metadata"]["apiome"] = dict(metadata)
    return Generation(
        document, [item.report for item in interactions], excluded, overrides, left_out_interactions=left_out
    )


def _leave_out(
    interactions: Sequence[_Interaction], names: Sequence[str]
) -> Tuple[List[_Interaction], List[Dict[str, Any]]]:
    """Take the named interactions out of the pact.

    Args:
        interactions: Every interaction the session gave.
        names: Interaction descriptions (``GET /invoices/{id} returns 200``) to leave out.

    Returns:
        The interactions kept, and one report row per name: the interaction's own row with
        ``reason``, or — for a name no interaction has — its ``description``, ``calls: 0`` and why.
    """
    wanted = list(dict.fromkeys(names))
    if not wanted:
        return list(interactions), []
    by_name = {item.report["description"]: item for item in interactions}
    rows: List[Dict[str, Any]] = []
    for name in wanted:
        item = by_name.get(name)
        if item is None:
            rows.append(
                {"description": name, "calls": 0, "reason": "No interaction by this name in the session; ignored."}
            )
        else:
            rows.append({**item.report, "reason": "Left out by request."})
    left = set(wanted)
    kept = [item for item in interactions if item.report["description"] not in left]
    return kept, rows
