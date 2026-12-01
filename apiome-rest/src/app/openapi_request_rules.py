"""Request rules shared by every check of a request against an OpenAPI operation. Pure.

Two features compare a request with an operation of an OpenAPI document: the pact-versus-OpenAPI
comparison (:mod:`app.pact_oas_compare`, PFX-2.2) and the contract check's request validation
(:mod:`app.contract_check_request`, SCT-2.2). Where a rule is the same for both it lives here,
extracted rather than copied, so the two never drift:

* which request headers every HTTP client sends without a provider declaring them
  (:data:`UNDECLARED_REQUEST_HEADERS`);
* which declared media type describes a body (:func:`range_matches`, :func:`pick_media`);
* the JSON values a parameter's text may stand for (:func:`text_readings`);
* reading a value out of a parsed instance by pointer tokens (:func:`value_at`);
* an operation's parameters with path-level ones merged in (:func:`merged_parameters`).

No I/O, no clock, no network.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from .change_taxonomy_enum import json_pointer_escape
from .contract_exchange import is_json_media_type, media_type

__all__ = [
    "UNDECLARED_REQUEST_HEADERS",
    "DeclaredParameter",
    "merged_parameters",
    "pick_media",
    "range_matches",
    "text_readings",
    "value_at",
]

#: Request headers every HTTP client sends, which providers do not declare as parameters.
#: (``Accept``, ``Content-Type`` and ``Authorization`` are never parameters in OpenAPI at all.)
UNDECLARED_REQUEST_HEADERS = frozenset(
    {
        "accept",
        "accept-charset",
        "accept-encoding",
        "accept-language",
        "authorization",
        "cache-control",
        "connection",
        "content-length",
        "content-type",
        "cookie",
        "host",
        "origin",
        "pragma",
        "referer",
        "user-agent",
    }
)

_INTEGER = re.compile(r"^-?(0|[1-9]\d*)$")
_NUMBER = re.compile(r"^-?(0|[1-9]\d*)(\.\d+)?([eE][+-]?\d+)?$")


def _subtype_matches(declared: str, wanted: str) -> bool:
    """Whether a declared subtype (``*``, ``*+json``, ``json``) covers a concrete one.

    Args:
        declared: The subtype of a declared media type or range.
        wanted: The subtype of the concrete media type.

    Returns:
        True for equal subtypes, a ``*`` on either side, or a structured-suffix range
        (``*+json``) whose suffix the concrete subtype carries.
    """
    if declared == wanted or "*" in (declared, wanted):
        return True
    if declared.startswith("*+"):
        return wanted.endswith(declared[1:])
    return False


def range_matches(declared: str, wanted: str) -> bool:
    """Whether a declared media type or range covers a concrete media type.

    Args:
        declared: A media type or range (``application/json``, ``application/*``,
            ``application/*+json``, ``*/*``).
        wanted: A concrete media type, or a range from an ``Accept`` header.

    Returns:
        True when one covers the other.
    """
    left, right = (media_type(declared) or ""), (media_type(wanted) or "")
    if left == right or "*/*" in (left, right):
        return True
    left_type, _, left_sub = left.partition("/")
    right_type, _, right_sub = right.partition("/")
    return left_type == right_type and _subtype_matches(left_sub, right_sub)


def _specificity(key: str) -> int:
    """How specific a declared range is: lower is more specific.

    Args:
        key: A declared media type or range.

    Returns:
        ``0`` for ``type/*+suffix``, ``1`` for ``type/*``, ``2`` for ``*/*``.
    """
    bare = media_type(key) or ""
    if bare == "*/*":
        return 2
    return 1 if bare.endswith("/*") else 0


def pick_media(content: Mapping[str, Any], wanted: Optional[str]) -> Optional[str]:
    """Choose the declared media type a body is described by.

    Args:
        content: An OpenAPI ``content`` map.
        wanted: The body's media type, or ``None`` when the message does not say.

    Returns:
        The key of ``content`` to use — the exact type, else the most specific covering range
        (``application/*+json``, then ``application/*``, then ``*/*``), and for an unstated type
        the first JSON type (sorted, so the choice is stable) — or ``None``.
    """
    keys = sorted(str(key) for key in content)
    if wanted is None:
        for key in keys:
            if is_json_media_type(media_type(key)):
                return key
        return keys[0] if keys else None
    for key in keys:
        if media_type(key) == wanted:
            return key
    ranges = [key for key in keys if "*" in key and range_matches(key, wanted)]
    return min(ranges, key=lambda key: (_specificity(key), key)) if ranges else None


def value_at(instance: Any, tokens: Sequence[str]) -> Any:
    """Read a value out of a parsed JSON instance by pointer tokens.

    Args:
        instance: The instance.
        tokens: Unescaped JSON Pointer tokens.

    Returns:
        The value, or ``None`` when a token leads nowhere.
    """
    current = instance
    for token in tokens:
        if isinstance(current, dict) and token in current:
            current = current[token]
        elif isinstance(current, list) and token.isdigit() and int(token) < len(current):
            current = current[int(token)]
        else:
            return None
    return current


def text_readings(raw: str, types: Optional[Set[str]]) -> List[Any]:
    """The JSON values a parameter's text may stand for.

    A parameter travels as text; ``10`` is the integer ten to a schema of ``type: integer``
    and the string ``"10"`` to one of ``type: string``.

    Args:
        raw: The value as sent (already decoded).
        types: The types the parameter's schema admits, or ``None`` when it does not say.

    Returns:
        The readings to try, most specific first. The parameter is valid when any is.
    """
    found: List[Any] = []
    # Longer digit strings are not numbers any API means, and int() refuses them outright.
    numeric = len(raw) <= 64 and (types is None or bool(types & {"integer", "number"}))
    if numeric and _INTEGER.match(raw):
        found.append(int(raw))
    elif numeric and _NUMBER.match(raw):
        found.append(float(raw))
    if (types is None or "boolean" in types) and raw in ("true", "false"):
        found.append(raw == "true")
    if types is None or "string" in types or not found:
        found.append(raw)
    return found


@dataclass
class DeclaredParameter:
    """A declared parameter of an operation.

    Attributes:
        name: Its name as declared.
        location: ``path``, ``query``, ``header`` or ``cookie``.
        node: The parameter object, ``$ref`` resolved.
        pointer: JSON Pointer of where that object actually lives.
        anchor: Its operation-anchored pointer in the CTG-1.1 vocabulary.
    """

    name: str
    location: str
    node: Dict[str, Any]
    pointer: str
    anchor: str


def merged_parameters(index: Any, path: str, operation_pointer: str) -> List[DeclaredParameter]:
    """An operation's parameters, path-level ones included, with where each one lives.

    Args:
        index: A :class:`app.consumer_surface.SpecIndex` over the document.
        path: The operation's path template (``/pets/{petId}``).
        operation_pointer: JSON Pointer of the operation (``/paths/~1pets~1{petId}/get``).

    Returns:
        The parameters, sorted by ``(location, name)``; one declared on the operation replaces
        a path-level one of the same name and location (header names compare case-insensitively).
    """
    path_pointer = f"/paths/{json_pointer_escape(path)}"
    path_item = index.node_at(path_pointer)
    operation = index.node_at(operation_pointer)
    merged: Dict[Tuple[str, str], DeclaredParameter] = {}
    sources = (
        (path_pointer, path_item.get("parameters") if isinstance(path_item, dict) else None),
        (operation_pointer, operation.get("parameters") if isinstance(operation, dict) else None),
    )
    for base, declared in sources:
        for position, raw in enumerate(declared if isinstance(declared, list) else []):
            node, target = index.resolve_reference(raw)
            node = node if isinstance(node, dict) else {}
            name, location = str(node.get("name", "")), str(node.get("in", ""))
            if not name:
                continue
            key = (location, name.lower() if location == "header" else name)
            merged[key] = DeclaredParameter(
                name=name,
                location=location,
                node=node,
                pointer=target or f"{base}/parameters/{position}",
                anchor=f"{operation_pointer}/parameters/{json_pointer_escape(f'{location}:{name}')}",
            )
    return [merged[key] for key in sorted(merged)]
