"""Field-usage reports for consumer captures — PFX-9.8 (#7326).

"Only what was read" turns a captured response into a pact that expects only the fields the
consumer relied on, so the provider stays free to change the rest. The server cannot see which
fields a client read, so the client says so: the opt-in hook in the SDK's npm package
(``fieldUsage.js``) or the mock's browser recorder (``…/__capture__/recorder.js``) wraps
``fetch``, notes every response property the code touched and posts a report to the mock::

    POST /{tenant}/{project}/{version}/__capture__/field-usage
    X-Mock-Capture: orders-ui@3.4.0
    {"source": "browser",
     "reports": [{"method": "GET", "path": "/invoices/42", "read": ["$.id", "$.lines[*].amount"]},
                 {"graphql": {"query": "query GetInvoice { invoice { id } }"}, "read": ["$.data.invoice.id"]},
                 {"operation": "message invoice-created", "read": ["$.id"]}]}

This module holds the rules the mock (which receives reports) and REST (which reads them into
``pacts/generate``) share:

* **Operation keys** — the interaction a report item is about, in the same words the generation
  engine groups calls by: ``GET /invoices/{id}`` (REST), ``graphql query GetInvoice``,
  ``grpc /billing.Invoices/Get``, ``message invoice-created``.
* **Paths** — Pact paths, array indexes widened to ``[*]`` (reading ``lines[0].amount`` means the
  consumer relies on every line's amount). Reading an object or array itself (``$.customer``)
  keeps everything under it.
* **Parsing** — :func:`parse_report` validates a report and returns every item it can use plus a
  problem, with its index and reason, for every item it cannot. Nothing is dropped silently.

Pure: no I/O. ``graphql`` parses documents in memory.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Tuple

from .pact_matching_rules import parse_path

__all__ = [
    "FIELD_USAGE_SEGMENT",
    "MAX_PATH_CHARS",
    "MAX_PATHS_PER_OPERATION",
    "MAX_REPORT_ITEMS",
    "PROTOCOLS",
    "RECORDER_FILE",
    "REPORT_FILE",
    "SOURCES",
    "ParsedReport",
    "UsageItem",
    "graphql_operation_key",
    "grpc_operation_key",
    "http_operation_key",
    "merge_paths",
    "message_operation_key",
    "normalise_path",
    "operations_by_key",
    "parse_report",
    "path_text",
    "protocol_of_operation",
    "read_steps",
]

#: The mock path segment (after ``/{tenant}/{project}/{version}``) for field usage and the recorder.
FIELD_USAGE_SEGMENT = "__capture__"

#: ``POST …/__capture__/field-usage`` receives a report.
REPORT_FILE = "field-usage"

#: ``GET …/__capture__/recorder.js`` serves the browser recorder.
RECORDER_FILE = "recorder.js"

#: What a captured call can be (``mock_consumer_capture_call.protocol``).
PROTOCOLS = ("http", "graphql", "grpc", "message")

#: Who sent a report (``mock_consumer_capture_field_usage.source``).
SOURCES = ("sdk", "browser", "api")

#: Most items in one report.
MAX_REPORT_ITEMS = 200

#: Most read paths kept per operation of a session (the database holds the same bound).
MAX_PATHS_PER_OPERATION = 500

#: Longest path accepted.
MAX_PATH_CHARS = 512

#: Longest operation key accepted (the database holds the same bound).
MAX_OPERATION_CHARS = 500

#: Longest GraphQL document read to name the operation.
MAX_GRAPHQL_QUERY_CHARS = 100_000

_HTTP_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE"})
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

#: Steps of a path: ``str`` keys and ``None`` for "every item of an array".
Steps = Tuple[Optional[str], ...]


# =================================================================================================
# Operation keys
# =================================================================================================


def http_operation_key(method: str, path_template: str) -> str:
    """The key of a REST operation: ``GET /invoices/{id}``."""
    return f"{method.upper()} {path_template}"


def graphql_operation_key(operation_type: str, name: str) -> str:
    """The key of a GraphQL operation: ``graphql query GetInvoice``.

    Args:
        operation_type: ``query``, ``mutation`` or ``subscription``.
        name: The operation name, or — for an anonymous operation — its first root field.
    """
    return f"graphql {operation_type} {name}".rstrip()


def grpc_operation_key(method_path: str) -> str:
    """The key of a gRPC method: ``grpc /billing.Invoices/Get``."""
    return f"grpc /{method_path.lstrip('/')}"


def message_operation_key(channel: str) -> str:
    """The key of an event channel's messages: ``message invoice-created``."""
    return f"message {channel}"


def protocol_of_operation(operation: str) -> str:
    """Which protocol an operation key belongs to (``http`` unless it says otherwise)."""
    head = operation.split(" ", 1)[0]
    return head if head in ("graphql", "grpc", "message") else "http"


def graphql_operation(query: str, operation_name: Optional[str] = None) -> Optional[Tuple[str, str]]:
    """The ``(operation type, name)`` a GraphQL document executes, or ``None`` when it does not parse.

    An anonymous operation is named by its first root field, as the generation engine names it.

    Args:
        query: The GraphQL document.
        operation_name: The ``operationName`` sent with it, if any.
    """
    from graphql import GraphQLError, parse
    from graphql.language import FieldNode, OperationDefinitionNode

    if not isinstance(query, str) or not query.strip() or len(query) > MAX_GRAPHQL_QUERY_CHARS:
        return None
    try:
        document = parse(query, no_location=True)
    except GraphQLError:
        return None
    operations = [node for node in document.definitions if isinstance(node, OperationDefinitionNode)]
    if operation_name:
        operations = [node for node in operations if node.name is not None and node.name.value == operation_name]
    if len(operations) != 1:
        return None
    operation = operations[0]
    kind = operation.operation.value
    if operation.name is not None:
        return kind, operation.name.value
    first = next((node for node in operation.selection_set.selections if isinstance(node, FieldNode)), None)
    return kind, first.name.value if first is not None else ""


# =================================================================================================
# Paths
# =================================================================================================


def path_text(steps: Sequence[Optional[str]]) -> str:
    """Steps as a Pact path: ``$.lines[*].amount``, ``$['a-b']``."""
    out = ["$"]
    for step in steps:
        if step is None:
            out.append("[*]")
        elif _IDENTIFIER.fullmatch(step):
            out.append(f".{step}")
        else:
            escaped = step.replace("\\", "\\\\").replace("'", "\\'")
            out.append(f"['{escaped}']")
    return "".join(out)


def _steps(text: str) -> Optional[Steps]:
    """A path's steps with indexes widened to ``None``, or ``None`` when it is not a Pact path."""
    if not isinstance(text, str) or len(text) > MAX_PATH_CHARS:
        return None
    parsed = parse_path(text)
    if parsed is None:
        return None
    return tuple(None if step is None or isinstance(step, int) else str(step) for step in parsed)


def normalise_path(text: str) -> Optional[str]:
    """A reported path in canonical form (``$.lines[0].amount`` → ``$.lines[*].amount``), or ``None``."""
    steps = _steps(text)
    return None if steps is None else path_text(steps)


def read_steps(paths: Iterable[str]) -> FrozenSet[Steps]:
    """Stored read paths as steps (unreadable ones are skipped: they were validated when stored)."""
    out = set()
    for text in paths:
        steps = _steps(text)
        if steps is not None:
            out.add(steps)
    return frozenset(out)


def merge_paths(existing: Iterable[str], added: Iterable[str]) -> Tuple[List[str], int]:
    """The union of two path lists, sorted, within :data:`MAX_PATHS_PER_OPERATION`.

    Returns:
        ``(paths, left_over)``: ``left_over`` is how many new paths did not fit.
    """
    merged = set(existing)
    left_over = 0
    for path in added:
        if path in merged:
            continue
        if len(merged) >= MAX_PATHS_PER_OPERATION:
            left_over += 1
            continue
        merged.add(path)
    return sorted(merged), left_over


# =================================================================================================
# Reports
# =================================================================================================


@dataclass(frozen=True)
class UsageItem:
    """One usable report item.

    Attributes:
        index: Its position in the report.
        read: The canonical read paths, sorted and distinct.
        operation: The operation key, when the item named one (or a GraphQL document named it).
        method: For an item that names a REST call instead: the method.
        path: …and the concrete request path, which the mock resolves to its path template.
    """

    index: int
    read: Tuple[str, ...]
    operation: Optional[str] = None
    method: Optional[str] = None
    path: Optional[str] = None


@dataclass
class ParsedReport:
    """A report as parsed.

    Attributes:
        source: ``sdk``, ``browser`` or ``api``.
        items: The items that can be stored.
        problems: ``{"index", "reason"}`` for each item that cannot (``index`` is ``None`` for a
            problem with the report itself).
    """

    source: str
    items: List[UsageItem] = field(default_factory=list)
    problems: List[Dict[str, Any]] = field(default_factory=list)


def _item(index: int, raw: Any) -> Tuple[Optional[UsageItem], Optional[str]]:
    """Parse one report item: ``(item, None)`` or ``(None, reason)``."""
    if not isinstance(raw, Mapping):
        return None, "An item must be an object with read and one of operation, method + path, graphql."
    read_raw = raw.get("read")
    if not isinstance(read_raw, list):
        return None, "read must be a list of Pact paths such as $.id or $.lines[*].amount."
    read: List[str] = []
    for text in read_raw:
        normalised = normalise_path(text) if isinstance(text, str) else None
        if normalised is None:
            return None, f"{str(text)[:80]!r} is not a Pact path such as $.id or $.lines[*].amount."
        read.append(normalised)
    if len(set(read)) > MAX_PATHS_PER_OPERATION:
        return None, f"An item may name at most {MAX_PATHS_PER_OPERATION} paths."
    paths = tuple(sorted(set(read)))
    named = [key for key in ("operation", "method", "graphql") if raw.get(key) is not None]
    if len(named) != 1:
        return None, "Name the call with exactly one of operation, method + path, or graphql."
    if raw.get("operation") is not None:
        operation = raw["operation"]
        if not isinstance(operation, str) or not operation.strip() or len(operation) > MAX_OPERATION_CHARS:
            return (
                None,
                "operation must be an operation key such as 'GET /invoices/{id}' or 'grpc /pkg.Service/Method'.",
            )
        return UsageItem(index, paths, operation=operation.strip()), None
    if raw.get("method") is not None:
        method, path = raw.get("method"), raw.get("path")
        if not isinstance(method, str) or method.upper() not in _HTTP_METHODS:
            return None, f"method must be one of {', '.join(sorted(_HTTP_METHODS))}."
        if not isinstance(path, str) or not path.startswith("/") or len(path) > 2048:
            return None, "path must be the request path, starting with '/'."
        return UsageItem(index, paths, method=method.upper(), path=path.split("?", 1)[0]), None
    graphql = raw.get("graphql")
    if not isinstance(graphql, Mapping) or not isinstance(graphql.get("query"), str):
        return None, "graphql must be an object with the query that was sent (and operationName)."
    name = graphql.get("operationName")
    found = graphql_operation(graphql["query"], name if isinstance(name, str) else None)
    if found is None:
        return None, "The GraphQL query does not parse to one operation, so it cannot be matched to a call."
    return UsageItem(index, paths, operation=graphql_operation_key(*found)), None


def parse_report(body: Any) -> ParsedReport:
    """Validate a field-usage report.

    Args:
        body: The decoded JSON body.

    Returns:
        The :class:`ParsedReport`. A body that is not a report at all gives no items and one
        problem with ``index: None``.
    """
    if not isinstance(body, Mapping):
        return ParsedReport("api", problems=[{"index": None, "reason": "The report must be a JSON object."}])
    source = body.get("source", "api")
    if source not in SOURCES:
        return ParsedReport("api", problems=[{"index": None, "reason": f"source must be one of {', '.join(SOURCES)}."}])
    items = body.get("reports")
    if not isinstance(items, list) or not items:
        return ParsedReport(source, problems=[{"index": None, "reason": "reports must be a non-empty list."}])
    report = ParsedReport(source)
    for index, raw in enumerate(items):
        if index >= MAX_REPORT_ITEMS:
            report.problems.append(
                {
                    "index": index,
                    "reason": f"A report may hold at most {MAX_REPORT_ITEMS} items; send the rest in another.",
                }
            )
            continue
        item, reason = _item(index, raw)
        if item is None:
            report.problems.append({"index": index, "reason": reason})
        else:
            report.items.append(item)
    return report


def operations_by_key(items: Iterable[Tuple[str, Sequence[str]]]) -> Dict[str, Tuple[str, ...]]:
    """Fold ``(operation, paths)`` pairs into one sorted path tuple per operation."""
    out: Dict[str, set] = {}
    for operation, paths in items:
        out.setdefault(operation, set()).update(paths)
    return {operation: tuple(sorted(paths)) for operation, paths in out.items()}
