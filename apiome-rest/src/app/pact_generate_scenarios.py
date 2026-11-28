"""Operations × mock scenarios → interactions, with no traffic at all — PFX-9.5 (#7323).

A team that wants a contract before any consumer code exists can still say what it relies on:
"``GET /invoices/{id}`` when the invoice exists, and when it does not". On the hosted mock those
are scenarios (``X-Mock-Scenario``), stored in ``versions.mock_settings["scenarios"]`` and
topped up by the four built-ins every mock defines. This module answers, for each operation of
the mocked spec and each scenario, **what the mock would answer** — and turns each ticked pair
into one synthetic captured call, so the pact generation engine (:mod:`app.pact_generate`)
derives the interaction exactly as it does for a recorded session. Each interaction's provider
state is the scenario's name, which round-trips with ``X-Mock-Scenario``.

The answer is read from the stored definitions and the spec, never by calling the mock:

* the default scenario (``happy-path``) answers with the operation's lowest declared ``2xx``
  response, its body built from the spec's examples (else from the schema's types);
* a scenario entry with canned ``responses`` answers with the first one (a sequence says so);
  a status pin (``status``) answers that status with a body built from the spec;
* the wildcard ``*`` entry applies to every operation the scenario does not name.

A pair the mock **cannot serve as one fixed answer** is disabled with the reason, never dropped:
a scenario that does not change the operation (it answers as ``happy-path``), answers chosen by
rules over the request, templated bodies, answers marked off-spec, a status the spec does not
declare for the operation, or an operation the spec declares no success response for.

Pure: no I/O. :mod:`app.pact_generate_store` reads the version and its spec.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import quote

try:  # the regular-expression parser the standard library compiles with (3.11+ name first)
    import re._parser as _sre  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - older interpreters
    import sre_parse as _sre  # type: ignore[no-redef]

from .mock_scenario_settings import normalize_operation_key, scenarios_from_storage
from .mock_schema_validation import validate_value
from .mock_template import value_contains_template
from .pact_generate_spec import SpecView

__all__ = [
    "BUILTIN_SCENARIOS",
    "DEFAULT_SCENARIO",
    "MAX_MATRIX_OPERATIONS",
    "MAX_PAIRS",
    "Answer",
    "Cell",
    "example_value",
    "pattern_example",
    "resolve_cell",
    "scenario_calls",
    "scenario_definitions",
    "scenario_matrix",
]

#: The scenario a request without ``X-Mock-Scenario`` is answered in: the spec's own answer.
DEFAULT_SCENARIO = "happy-path"

#: The operation key that applies to every operation a scenario does not name.
WILDCARD = "*"

#: Most operation × scenario pairs one generation takes.
MAX_PAIRS = 500

#: Most operations the matrix lists (the count of the rest is said).
MAX_MATRIX_OPERATIONS = 300

#: Deepest a built example goes (a recursive schema stops here).
_MAX_EXAMPLE_DEPTH = 8

#: The scenarios every mock defines, mirrored from ``apiome_mock.builtin_scenarios`` (this package
#: cannot import apiome-mock, which depends on it). apiome-mock's ``test_builtin_scenarios.py``
#: asserts the two agree. A stored scenario of the same name replaces the built-in outright.
BUILTIN_SCENARIOS: Mapping[str, Mapping[str, Any]] = {
    DEFAULT_SCENARIO: {
        "description": "Default: every operation returns its generated success response.",
        "operations": {},
    },
    "server-error": {
        "description": "Every endpoint returns HTTP 500.",
        "operations": {
            WILDCARD: {
                "responses": [
                    {
                        "status": 500,
                        "body": {"error": {"code": "internal_error", "message": "Simulated server error."}},
                    }
                ]
            }
        },
    },
    "not-found": {
        "description": "Every endpoint returns HTTP 404.",
        "operations": {
            WILDCARD: {
                "responses": [
                    {
                        "status": 404,
                        "body": {"error": {"code": "not_found", "message": "Simulated not-found."}},
                    }
                ]
            }
        },
    },
    "slow": {
        "description": "Every endpoint responds normally but with 1500ms of added latency.",
        "operations": {},
        "chaos": {"default": {"delayMs": 1500}},
    },
}


# =================================================================================================
# What the mock answers
# =================================================================================================


@dataclass(frozen=True)
class Answer:
    """The one answer the mock gives to an operation in a scenario.

    Attributes:
        status: The response status.
        body: The body (``None`` for none).
        media_type: The body's media type, or ``None`` without a body.
        headers: Response headers the scenario sets.
        note: Something the reader should know about how the answer was chosen, or ``None``.
    """

    status: int
    body: Any
    media_type: Optional[str]
    headers: Dict[str, str] = field(default_factory=dict)
    note: Optional[str] = None


@dataclass(frozen=True)
class Cell:
    """One operation × scenario pair of the matrix.

    Attributes:
        operation: ``<METHOD> <spec path>``.
        scenario: The scenario's name.
        answer: What the mock answers, or ``None`` when the pair cannot be served.
        reason: Why the pair is disabled (set exactly when ``answer`` is ``None``).
    """

    operation: str
    scenario: str
    answer: Optional[Answer]
    reason: Optional[str] = None

    @property
    def servable(self) -> bool:
        """Whether the pair can become an interaction."""
        return self.answer is not None

    def as_dict(self) -> Dict[str, Any]:
        """The matrix row of this pair."""
        return {
            "operation": self.operation,
            "scenario": self.scenario,
            "servable": self.servable,
            "status": self.answer.status if self.answer else None,
            "note": self.answer.note if self.answer else None,
            "reason": self.reason,
        }


def scenario_definitions(mock_settings: Any) -> Tuple[Dict[str, Dict[str, Any]], Optional[str]]:
    """Every scenario a version resolves: the built-ins, then the stored ones.

    Args:
        mock_settings: The raw ``versions.mock_settings`` value.

    Returns:
        ``(definitions, problem)``: name → definition in listing order (built-ins first, a stored
        definition replacing the built-in of the same name in place), and why the stored
        scenarios could not be read, when they could not.
    """
    stored, valid = scenarios_from_storage(mock_settings)
    merged: Dict[str, Dict[str, Any]] = {name: dict(entry) for name, entry in BUILTIN_SCENARIOS.items()}
    skipped: List[str] = []
    for name, entry in stored.items():
        if isinstance(name, str) and isinstance(entry, Mapping):
            merged[name] = dict(entry)
        else:
            skipped.append(str(name))
    problem = None
    if not valid:
        problem = "The version's stored mock scenarios could not be read; only the built-in ones are listed."
    elif skipped:
        problem = f"Stored scenarios that are not objects are not listed: {', '.join(sorted(skipped))}."
    return merged, problem


def _types(schema: Mapping[str, Any]) -> List[str]:
    raw = schema.get("type")
    return [raw] if isinstance(raw, str) else [str(item) for item in raw] if isinstance(raw, list) else []


def example_value(spec: SpecView, schema: Any, *, skip: str = "writeOnly", depth: int = 0) -> Tuple[bool, Any]:
    """An example instance of a schema: its own example, else one built from its properties and types.

    Args:
        spec: The mocked spec.
        schema: The schema (``$ref``s and ``allOf`` are followed; ``oneOf``/``anyOf`` take the first).
        skip: ``writeOnly`` for a response body, ``readOnly`` for a request body: properties
            flagged so are not part of that direction.
        depth: Levels built so far.

    Returns:
        ``(found, value)``; ``found`` is false when the schema gives nothing to build from.
    """
    if depth > _MAX_EXAMPLE_DEPTH:
        return False, None
    node = spec.schema_at(schema, [])
    if node is None:
        resolved = spec.resolve(schema)
        if isinstance(resolved, Mapping):
            for key in ("oneOf", "anyOf"):
                members = resolved.get(key)
                if isinstance(members, list) and members:
                    return example_value(spec, members[0], skip=skip, depth=depth + 1)
        return False, None
    for key in ("example", "default", "const"):
        if key in node:
            return True, node[key]
    examples = node.get("examples")
    if isinstance(examples, list) and examples:
        return True, examples[0]
    enum = node.get("enum")
    if isinstance(enum, list) and enum:
        return True, enum[0]
    types = _types(node)
    if "object" in types or isinstance(node.get("properties"), Mapping):
        built: Dict[str, Any] = {}
        for name, child in (node.get("properties") or {}).items():
            resolved_child = spec.resolve(child)
            if isinstance(resolved_child, Mapping) and resolved_child.get(skip) is True:
                continue
            found, value = example_value(spec, child, skip=skip, depth=depth + 1)
            if found:
                built[str(name)] = value
        return True, built
    if "array" in types or "items" in node:
        found, value = example_value(spec, node.get("items"), skip=skip, depth=depth + 1)
        return True, [value] if found else []
    return _scalar_example(spec, node)


#: Characters tried, in order, for one position of a character class.
_CLASS_CANDIDATES = "a0A_-. x9Z"


def _sample(parsed: Any, depth: int = 0) -> Optional[str]:
    """A string the parsed expression matches: the shortest readable one, or ``None`` when unsure."""
    if depth > 20:
        return None
    out: List[str] = []
    for op, av in parsed:
        name = str(op)
        if name == "LITERAL":
            out.append(chr(av))
        elif name == "NOT_LITERAL":
            out.append("a" if chr(av) != "a" else "b")
        elif name == "ANY":
            out.append("a")
        elif name == "IN":
            items = list(av)
            if any(str(item_op) == "NEGATE" for item_op, _ in items):
                out.append("\x00")  # verified below; a negated class rarely refuses a control character
                continue
            first_op, first = items[0] if items else (None, None)
            kind = str(first_op)
            if kind == "LITERAL":
                out.append(chr(first))
            elif kind == "RANGE":
                out.append(chr(first[0]))
            elif kind == "CATEGORY":
                out.append({"CATEGORY_DIGIT": "0", "CATEGORY_SPACE": " "}.get(str(first), "a"))
            else:
                return None
        elif name in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
            low, high, sub = av
            times = max(int(low), min(1, int(high)))
            piece = _sample(sub, depth + 1)
            if piece is None:
                return None
            out.append(piece * times)
        elif name == "SUBPATTERN":
            piece = _sample(av[-1], depth + 1)
            if piece is None:
                return None
            out.append(piece)
        elif name == "BRANCH":
            piece = _sample(av[1][0], depth + 1)
            if piece is None:
                return None
            out.append(piece)
        elif name == "AT":
            continue
        else:  # back-references, look-arounds, conditionals: too clever to guess
            return None
    return "".join(out)


def pattern_example(pattern: str) -> Optional[str]:
    """A short string a JSON Schema ``pattern`` matches, or ``None`` when one cannot be told.

    Args:
        pattern: The expression (searched, as JSON Schema does, not anchored).

    Returns:
        The string, verified against the expression.
    """
    try:
        candidate = _sample(_sre.parse(pattern))
        return candidate if candidate is not None and re.search(pattern, candidate) else None
    except (re.error, TypeError, ValueError, IndexError, OverflowError, RecursionError):
        return None


def _scalar_example(spec: SpecView, node: Mapping[str, Any]) -> Tuple[bool, Any]:
    """A scalar's example from its format or type, kept within its pattern, length and range."""
    found, value = spec.example_for(node)
    if not found:
        return False, None
    if isinstance(value, str):
        pattern = node.get("pattern")
        if isinstance(pattern, str) and pattern and not re.search(pattern, value):
            generated = pattern_example(pattern)
            if generated is None:
                return False, None
            value = generated
        low, high = node.get("minLength"), node.get("maxLength")
        if isinstance(low, int) and len(value) < low and not pattern:
            value = value + "x" * (low - len(value))
        if isinstance(high, int) and len(value) > high and not pattern:
            value = value[: max(high, 0)]
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        low, high = node.get("minimum"), node.get("maximum")
        if isinstance(node.get("exclusiveMinimum"), (int, float)) and not isinstance(node["exclusiveMinimum"], bool):
            low = node["exclusiveMinimum"] + 1
        if isinstance(low, (int, float)) and value < low:
            value = low
        if isinstance(high, (int, float)) and value > high:
            value = high
    return True, value


def _responses(spec: SpecView, method: str, template: str) -> Mapping[str, Any]:
    operation = spec.operation(method, template) or {}
    responses = operation.get("responses")
    return responses if isinstance(responses, Mapping) else {}


def _declared_response(spec: SpecView, method: str, template: str, status: int) -> Optional[Mapping[str, Any]]:
    """The response object the spec declares for a status (exact, then ``4XX``, then ``default``)."""
    responses = _responses(spec, method, template)
    for key in (str(status), f"{str(status)[0]}XX", f"{str(status)[0]}xx", "default"):
        if key in responses:
            resolved = spec.resolve(responses[key])
            return resolved if isinstance(resolved, Mapping) else {}
    return None


def _body_problem(spec: SpecView, method: str, template: str, status: int, body: Any) -> Optional[str]:
    """Why a canned JSON body does not fit the schema the spec declares for its status, or ``None``."""
    response = _declared_response(spec, method, template, status) or {}
    content = response.get("content")
    if body is None or not isinstance(content, Mapping):
        return None
    entry = next((value for name, value in content.items() if "json" in str(name).lower()), None)
    schema = entry.get("schema") if isinstance(entry, Mapping) else None
    if not isinstance(schema, Mapping):
        return None
    return validate_value(body, dict(schema), dict(spec.document))


def _spec_answer(spec: SpecView, method: str, template: str, status: int) -> Tuple[Optional[Answer], Optional[str]]:
    """The answer the spec itself gives for one status: its example, else one built from the schema.

    Returns:
        ``(answer, None)``, or ``(None, reason)``.
    """
    operation = f"{method} {template}"
    response = _declared_response(spec, method, template, status)
    if response is None:
        return None, f"The spec declares no {status} response for {operation}, so the provider is not held to one."
    content = response.get("content")
    if not isinstance(content, Mapping) or not content:
        return Answer(status, None, None), None
    media_type = next((str(name) for name in content if "json" in str(name).lower()), None)
    if media_type is None:
        first = next(iter(content))
        return None, (
            f"The {status} response of {operation} is {first}, not JSON, and the spec gives no example to send; "
            "record a session instead."
        )
    entry = content.get(media_type)
    entry = entry if isinstance(entry, Mapping) else {}
    if "example" in entry:
        return Answer(status, entry["example"], media_type), None
    examples = entry.get("examples")
    if isinstance(examples, Mapping) and examples:
        first_example = spec.resolve(next(iter(examples.values())))
        if isinstance(first_example, Mapping) and "value" in first_example:
            return Answer(status, first_example["value"], media_type), None
    if entry.get("schema") is None:
        return Answer(status, None, None), None
    found, body = example_value(spec, entry["schema"])
    if not found:
        return None, f"The spec gives no example or type for the {status} response of {operation}."
    problem = validate_value(body, dict(entry["schema"]), dict(spec.document))
    if problem:
        return None, (
            f"The spec gives no example for the {status} response of {operation}, and one built from its schema "
            f"does not fit it ({problem}); add an example to the spec, or record a session."
        )
    return Answer(status, body, media_type), None


def _success_answer(spec: SpecView, method: str, template: str) -> Tuple[Optional[Answer], Optional[str]]:
    """The operation's default answer: the lowest declared ``2xx``."""
    codes = sorted(
        int(key) for key in _responses(spec, method, template) if str(key).isdigit() and 200 <= int(key) < 300
    )
    if not codes:
        if any(str(key).upper() == "2XX" for key in _responses(spec, method, template)):
            codes = [200]
        else:
            return None, (
                f"The spec declares no success response for {method} {template}, so the mock has no default "
                "answer to put in a pact."
            )
    return _spec_answer(spec, method, template, codes[0])


def resolve_cell(
    spec: SpecView, definitions: Mapping[str, Mapping[str, Any]], method: str, template: str, scenario: str
) -> Cell:
    """What the mock answers to one operation in one scenario, or why no single answer can be told.

    Args:
        spec: The mocked spec.
        definitions: :func:`scenario_definitions`.
        method: The operation's method (upper case).
        template: The operation's spec path.
        scenario: The scenario's name.

    Returns:
        The :class:`Cell`.
    """
    operation = f"{method} {template}"

    def off(reason: str) -> Cell:
        return Cell(operation, scenario, None, reason)

    request_problem = _request_problem(spec, method, template)
    if request_problem:
        return off(request_problem)
    definition = definitions.get(scenario)
    if definition is None:
        return off(f"This version has no scenario named {scenario}.")
    operations = definition.get("operations")
    operations = operations if isinstance(operations, Mapping) else {}
    entry = operations.get(operation)
    if entry is None:
        entry = operations.get(WILDCARD)
    if not isinstance(entry, Mapping) or not _changes_answer(entry):
        if scenario == DEFAULT_SCENARIO:
            answer, reason = _success_answer(spec, method, template)
            return Cell(operation, scenario, answer, reason)
        if definition.get("chaos"):
            return off(
                f"{scenario} only adds latency or injected failures to {operation}; its answer is the same as "
                f"{DEFAULT_SCENARIO}'s."
            )
        return off(f"{scenario} does not change {operation}: the mock answers it as {DEFAULT_SCENARIO} does.")
    if entry.get("rules"):
        return off(
            f"{scenario} answers {operation} by rules over the request, so no single answer can be told without "
            "a request; record a session instead."
        )
    responses = entry.get("responses")
    if isinstance(responses, list) and responses:
        first = responses[0] if isinstance(responses[0], Mapping) else {}
        status = first.get("status")
        if not isinstance(status, int) or isinstance(status, bool) or not 100 <= status <= 599:
            return off(f"{scenario}'s answer to {operation} has no valid status.")
        if first.get("offSpec") is True:
            return off(
                f"{scenario}'s answer to {operation} is marked off-spec: deliberately outside the spec, so a "
                "provider cannot be held to it."
            )
        headers = first.get("headers") if isinstance(first.get("headers"), Mapping) else {}
        if value_contains_template(first.get("body")) or value_contains_template(dict(headers)):
            return off(
                f"{scenario}'s answer to {operation} is a template rendered from each request; record a session "
                "instead."
            )
        if _declared_response(spec, method, template, status) is None:
            return off(f"The spec declares no {status} response for {operation}, so the provider is not held to one.")
        body = first.get("body")
        problem = _body_problem(spec, method, template, status, body)
        if problem:
            return off(
                f"{scenario}'s {status} body for {operation} does not fit the spec's {status} schema ({problem}), "
                "so no provider could satisfy it."
            )
        media_type = first.get("mediaType") if isinstance(first.get("mediaType"), str) else None
        note = (
            f"{scenario} answers {operation} with a sequence of {len(responses)} responses; the first ({status}) "
            "is used."
            if len(responses) > 1
            else None
        )
        answer = Answer(
            status,
            body,
            (media_type or "application/json") if body is not None else None,
            {str(k): str(v) for k, v in headers.items() if str(k).lower() != "content-type"},
            note,
        )
        return Cell(operation, scenario, answer, None)
    pinned = entry.get("status")
    answer, reason = _spec_answer(spec, method, template, int(pinned))
    return Cell(operation, scenario, answer, reason)


def _changes_answer(entry: Mapping[str, Any]) -> bool:
    """Whether a scenario's operation entry changes the answer at all (an empty one does not)."""
    pinned = entry.get("status")
    return bool(entry.get("rules") or entry.get("responses")) or (
        isinstance(pinned, int) and not isinstance(pinned, bool) and 100 <= pinned <= 599
    )


# =================================================================================================
# The matrix
# =================================================================================================


def _summary(spec: SpecView, method: str, template: str) -> Optional[str]:
    operation = spec.operation(method, template) or {}
    summary = operation.get("summary") or operation.get("operationId")
    return str(summary) if summary else None


def scenario_matrix(spec: SpecView, mock_settings: Any) -> Dict[str, Any]:
    """Operations × scenarios: what the mock answers to each pair, or why it cannot be served.

    Args:
        spec: The mocked spec.
        mock_settings: The version's raw ``mock_settings``.

    Returns:
        ``default_scenario``, ``scenarios`` (``name``, ``description``, ``builtin``, ``stored``),
        ``operations`` (``operation``, ``method``, ``path``, ``summary``), ``cells`` (one per
        operation and scenario, operations in spec order), ``operations_total``, ``truncated``
        and ``settings_problem``.
    """
    definitions, problem = scenario_definitions(mock_settings)
    stored, _valid = scenarios_from_storage(mock_settings)
    every = spec.operations()
    listed = every[:MAX_MATRIX_OPERATIONS]
    cells = [
        resolve_cell(spec, definitions, method, template, name).as_dict()
        for method, template in listed
        for name in definitions
    ]
    return {
        "default_scenario": DEFAULT_SCENARIO,
        "scenarios": [
            {
                "name": name,
                "description": str(entry.get("description") or "") or None,
                "builtin": name in BUILTIN_SCENARIOS,
                "stored": name in stored,
            }
            for name, entry in definitions.items()
        ],
        "operations": [
            {
                "operation": f"{method} {template}",
                "method": method,
                "path": template,
                "summary": _summary(spec, method, template),
            }
            for method, template in listed
        ],
        "cells": cells,
        "operations_total": len(every),
        "truncated": len(every) > len(listed),
        "settings_problem": problem,
    }


# =================================================================================================
# Pairs → calls
# =================================================================================================


def _concrete_path(spec: SpecView, method: str, template: str) -> str:
    """The template with every path parameter replaced by its example."""
    schemas = spec.parameter_schemas(method, template, "path")
    path = template
    for name, schema in schemas.items():
        found, value = example_value(spec, schema)
        text = value if isinstance(value, str) and value else "1" if not found or value in ("", None) else value
        path = path.replace("{" + name + "}", quote(str(text), safe=""))
    # A parameter the operation does not declare still needs a value.
    while "{" in path and "}" in path[path.index("{") :]:
        start = path.index("{")
        path = path[:start] + "1" + path[path.index("}", start) + 1 :]
    return path


def _request_problem(spec: SpecView, method: str, template: str) -> Optional[str]:
    """Why no request the spec accepts can be built for an operation, or ``None``.

    The provider replays the pact's request during verification, so a request body the spec would
    refuse makes the interaction unverifiable.
    """
    operation = spec.operation(method, template) or {}
    body = spec.resolve(operation.get("requestBody"))
    content = body.get("content") if isinstance(body, Mapping) else None
    if not isinstance(content, Mapping) or not content:
        return None
    media_type = next((str(name) for name in content if "json" in str(name).lower()), None)
    entry = content.get(media_type) if media_type else None
    if not isinstance(entry, Mapping):
        if isinstance(body, Mapping) and body.get("required"):
            return (
                f"{method} {template} takes a {next(iter(content))} request body, which no example can be built for; "
                "record a session instead."
            )
        return None
    schema = entry.get("schema")
    if "example" in entry or not isinstance(schema, Mapping):
        return None
    found, value = example_value(spec, schema, skip="readOnly")
    problem = (
        validate_value(value, dict(schema), dict(spec.document)) if found else "the schema gives nothing to build from"
    )
    if problem:
        return (
            f"The spec gives no request example for {method} {template}, and one built from its schema does not "
            f"fit it ({problem}); add an example to the spec, or record a session."
        )
    return None


def _request(spec: SpecView, method: str, template: str, path: str) -> Dict[str, Any]:
    """The synthetic request: required query and header parameters, and the request body's example."""
    operation = spec.operation(method, template) or {}
    query: List[Dict[str, str]] = []
    headers: Dict[str, str] = {}
    for parameter in operation.get("parameters", []):
        if not parameter.get("required") or parameter.get("in") not in ("query", "header"):
            continue
        found, value = example_value(spec, parameter.get("schema"))
        text = str(value if found and value not in (None, "") else "1")
        if parameter["in"] == "query":
            query.append({"name": str(parameter["name"]), "value": text})
        else:
            headers[str(parameter["name"])] = text
    request: Dict[str, Any] = {"method": method, "path": path, "query": query, "headers": headers, "body": None}
    body = spec.resolve(operation.get("requestBody"))
    content = body.get("content") if isinstance(body, Mapping) else None
    if isinstance(content, Mapping):
        media_type = next((str(name) for name in content if "json" in str(name).lower()), None)
        entry = content.get(media_type) if media_type else None
        if isinstance(entry, Mapping):
            if "example" in entry:
                found, value = True, entry["example"]
            else:
                found, value = example_value(spec, entry.get("schema"), skip="readOnly")
            if found:
                request["body"] = value
                request["mediaType"] = media_type
    return request


def _left(key: str, scenario: str, reason: str) -> Dict[str, Any]:
    """The exclusion row of one pair left out."""
    method, _, template = key.partition(" ")
    return {
        "call_id": None,
        "method": method,
        "path": template or key,
        "status": None,
        "origin": "scenario",
        "scenario": scenario,
        "reason": reason,
    }


def scenario_calls(
    spec: SpecView, mock_settings: Any, pairs: Sequence[Tuple[str, str]]
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[Tuple[str, str], str]]:
    """Turn ticked operation × scenario pairs into synthetic captured calls.

    Each servable pair becomes one call in the shape :func:`app.pact_capture_store.list_calls`
    reads back, answered ``origin: scenario`` in that scenario, so the engine names the provider
    state after it. A pair that cannot be served — unknown operation, unknown scenario, asked for
    twice, or one :func:`resolve_cell` disables — is an exclusion row with the reason.

    Args:
        spec: The mocked spec.
        mock_settings: The version's raw ``mock_settings``.
        pairs: ``(operation, scenario)`` in the order asked; ``operation`` is ``<METHOD> <path>``.

    Returns:
        ``(calls, excluded, notes)``: the calls; one exclusion row per pair left out (``call_id``
        ``None``, ``method``, ``path``, ``status``, ``origin: scenario``, ``scenario``, ``reason``);
        and ``(operation, scenario)`` → a note on how the answer was chosen.
    """
    definitions, _problem = scenario_definitions(mock_settings)
    known = set(spec.operations())
    calls: List[Dict[str, Any]] = []
    excluded: List[Dict[str, Any]] = []
    notes: Dict[Tuple[str, str], str] = {}
    seen: set = set()
    for operation_raw, scenario in pairs:
        key = normalize_operation_key(operation_raw) or operation_raw.strip()
        method, _, template = key.partition(" ")

        if (method, template) not in known:
            excluded.append(
                _left(key, scenario, f"{operation_raw} is not an operation of the mocked spec, so it is left out.")
            )
            continue
        if (key, scenario) in seen:
            excluded.append(
                _left(key, scenario, "Asked for twice; one interaction is enough, so the second is left out.")
            )
            continue
        seen.add((key, scenario))
        cell = resolve_cell(spec, definitions, method, template, scenario)
        if cell.answer is None:
            excluded.append(_left(key, scenario, f"{cell.reason} Left out."))
            continue
        answer = cell.answer
        path = _concrete_path(spec, method, template)
        response: Dict[str, Any] = {"status": answer.status, "headers": dict(answer.headers), "body": answer.body}
        if answer.media_type:
            response["mediaType"] = answer.media_type
        calls.append(
            {
                "id": f"scenario-{len(calls) + 1}",
                "method": method,
                "path": path,
                "path_template": template,
                "status": answer.status,
                "origin": "scenario",
                "origin_detail": None,
                "scenario": scenario,
                "mock_session": None,
                "request": _request(spec, method, template, path),
                "response": response,
                "redactions": [],
            }
        )
        if answer.note:
            notes[(key, scenario)] = answer.note
    return calls, excluded, notes
