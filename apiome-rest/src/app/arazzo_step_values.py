"""Step values of an Arazzo workflow, shared by the runner and the trace check — SCT-4.2 (#7393).

``apiome arazzo run`` (:mod:`app.arazzo_workflow_run`, COA-1.7) *builds* each step's request from
its parameters and payload; a trace check (:mod:`app.contract_trace_check`) *compares* a recorded
request with the same values. Both read a step the same way, so the helpers that do it live here
once: parameters and their ``$components`` references, workflow-level parameters, the workflow's
``inputs`` schema, how a resolved value is written on the wire, payload replacements, and the
status check a step without ``successCriteria`` gets. Everything is pure.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Sequence

from .arazzo_runtime_expression import (
    ExpressionContext,
    ExpressionError,
    evaluate_expression,
    render_value,
    resolve_json_pointer,
)
from .arazzo_workflow_persistence import WorkflowRow

__all__ = [
    "IMPLICIT_CRITERION",
    "PARAMETER_LOCATIONS",
    "component_value",
    "inputs_schema",
    "merge_parameters",
    "resolve_parameter",
    "set_pointer",
    "wire_value",
]

#: The parameter locations a step can send.
PARAMETER_LOCATIONS = ("path", "query", "header", "cookie")
#: Status check applied to a step that declares no success criteria.
IMPLICIT_CRITERION = {"condition": "$statusCode >= 200 && $statusCode < 300"}


def _mapping(value: Any) -> Dict[str, Any]:
    """Return ``value`` when it is a mapping, else an empty dict."""
    return dict(value) if isinstance(value, Mapping) else {}


def component_value(components: Mapping[str, Any], reference: str) -> Any:
    """Resolve ``$components.KIND.NAME`` (or ``#/components/KIND/NAME``) to its value.

    Raises:
        ExpressionError: When the reference names nothing.
    """
    if reference.startswith("#/components/"):
        return resolve_json_pointer({"components": dict(components)}, reference)
    return evaluate_expression(reference, ExpressionContext(components=dict(components)))


def resolve_parameter(raw: Any, components: Mapping[str, Any]) -> Dict[str, Any]:
    """Turn a Parameter Object or a Reusable Object into ``{name, in, value}``.

    Raises:
        ValueError: When the parameter cannot be sent (no name, no location, a bad reference).
    """
    if not isinstance(raw, Mapping):
        raise ValueError("a parameter must be an object")
    parameter = dict(raw)
    if isinstance(parameter.get("reference"), str):
        try:
            target = component_value(components, parameter["reference"])
        except ExpressionError as exc:
            raise ValueError(str(exc)) from exc
        if not isinstance(target, Mapping):
            raise ValueError(f"{parameter['reference']} is not a parameter object")
        resolved = dict(target)
        if "value" in parameter:
            resolved["value"] = parameter["value"]
        parameter = resolved
    name = parameter.get("name")
    location = parameter.get("in")
    if not isinstance(name, str) or not name:
        raise ValueError("a parameter has no name")
    if location not in PARAMETER_LOCATIONS:
        raise ValueError(f"parameter {name!r} has no supported 'in' (path, query, header, cookie)")
    if "value" not in parameter:
        raise ValueError(f"parameter {name!r} has no value")
    return {"name": name, "in": location, "value": parameter["value"]}


def merge_parameters(
    workflow_level: Sequence[Dict[str, Any]], step_level: Sequence[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """Apply workflow-level parameters to a step; a step parameter with the same name+in wins."""
    seen = {(p["name"], p["in"]) for p in step_level}
    merged = [p for p in workflow_level if (p["name"], p["in"]) not in seen]
    return merged + list(step_level)


def inputs_schema(workflow: WorkflowRow, components: Mapping[str, Any]) -> Dict[str, Any]:
    """The workflow ``inputs`` schema, following a ``$ref`` into ``components.inputs``."""
    schema = _mapping(workflow.inputs)
    reference = schema.get("$ref")
    if isinstance(reference, str) and reference.startswith("#/components/"):
        try:
            target = component_value(components, reference)
        except ExpressionError:
            return schema
        return _mapping(target)
    return schema


def wire_value(value: Any) -> str:
    """Serialise a resolved parameter value for the wire (strings bare, booleans lower-case)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return ""
    return value if isinstance(value, str) else render_value(value, 10_000)


def set_pointer(document: Any, pointer: str, value: Any) -> Any:
    """Return ``document`` with the value at an RFC 6901 pointer replaced (``-`` appends).

    Raises:
        ExpressionError: When the pointer's parent does not exist in the payload.
    """
    text = pointer[1:] if pointer.startswith("#") else pointer
    if text in ("", "/"):
        return value
    segments = [s.replace("~1", "/").replace("~0", "~") for s in text.split("/")[1:]]
    parent = document
    for segment in segments[:-1]:
        if isinstance(parent, dict) and segment in parent:
            parent = parent[segment]
        elif isinstance(parent, list) and segment.isdigit() and int(segment) < len(parent):
            parent = parent[int(segment)]
        else:
            raise ExpressionError(f"replacement target {pointer!r} does not exist in the payload")
    last = segments[-1]
    if isinstance(parent, dict):
        parent[last] = value
    elif isinstance(parent, list) and last.isdigit() and int(last) < len(parent):
        parent[int(last)] = value
    elif isinstance(parent, list) and last == "-":
        parent.append(value)
    else:
        raise ExpressionError(f"replacement target {pointer!r} does not exist in the payload")
    return document
