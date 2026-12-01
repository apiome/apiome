"""Operation resolution for contract checks — SCT-2.1 (#7378). Pure.

Before a recorded exchange can be checked, it has to land on one operation of the specification.
A call recorded as ``GET https://api.acme.com/v2/pets/42`` belongs to ``GET /pets/{petId}`` under a
server ``https://{region}.acme.com/v2``; a wrong answer here turns every later finding into
nonsense, so the rules are explicit and each unresolved answer carries its reason.

Resolution runs in three steps:

1. **Server.** The base path of a server the operation is served from is removed from the
   request path. Servers are the operation's own ``servers``, else its path item's, else the
   document's (OpenAPI 3.x; none declared means ``/``), or ``basePath`` (Swagger 2.0). Server
   variables are honoured: a variable with an ``enum`` matches those values (and its default);
   one without matches its default in the path and anything in the host. The longest base path
   is tried first, and the path as given is always tried last, so a path recorded without its
   base still resolves. A caller's ``base_path`` replaces all of this. The host is ignored
   unless the caller asks for it (``match_host``).
2. **Path.** The remaining path is split with the usage tokenizer
   (:func:`app.inferred_spec.tokenize_path`, so a contract check and a usage event land on the
   same operation) and matched against the path templates with OpenAPI precedence: at each
   segment a literal beats a mixed segment (``{name}.json``), which beats a whole variable. A
   template that is at least as concrete at every segment, and more concrete at one, wins. Two
   templates neither of which wins are *ambiguous*. A trailing slash is not significant unless
   the document declares both spellings. Literal segments are compared percent-decoded.
3. **Method.** The winning path must declare the request's method.

An explicit operation hint on the exchange (``operationId``, or method + path template) always
wins over inference. If the request points elsewhere the outcome is ``hint-mismatch``: the hinted
operation is still the one checked, and the operation(s) the request itself resolves to are
listed beside it.

Outcomes (:data:`OUTCOMES`): ``matched``, ``no-path``, ``no-method`` (with the methods the path
has), ``ambiguous`` (with the candidates) and ``hint-mismatch``. Only ``matched`` and
``hint-mismatch`` name an operation to check; every other outcome is reported ``unchecked``
with its reason and can never become ``passed`` (:func:`verdict_after_checks`).

Path-parameter values are returned **as sent** (still percent-encoded, matrix ``;`` and label
``.`` prefixes kept): deserializing them by ``style`` / ``explode`` is request validation's job
(SCT-2.2), and decoding first would make an encoded ``,`` or ``;`` look like a delimiter.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Pattern, Sequence, Tuple
from urllib.parse import unquote, urlsplit

from .consumer_contract import is_http_method, normalize_method
from .consumer_surface import operation_pointer
from .inferred_spec import tokenize_path

__all__ = [
    "OUTCOMES",
    "OUTCOME_AMBIGUOUS",
    "OUTCOME_HINT_MISMATCH",
    "OUTCOME_MATCHED",
    "OUTCOME_NO_METHOD",
    "OUTCOME_NO_PATH",
    "SOURCE_HINT",
    "SOURCE_REQUEST",
    "VERDICT_UNCHECKED",
    "OperationIndex",
    "OperationRef",
    "Resolution",
    "resolve_exchange",
    "resolve_exchanges",
    "verdict_after_checks",
]

#: The exchange resolved to exactly one operation.
OUTCOME_MATCHED = "matched"
#: No path template fits the request path.
OUTCOME_NO_PATH = "no-path"
#: A path template fits, but it does not declare the request's method.
OUTCOME_NO_METHOD = "no-method"
#: Several operations fit and none is more concrete than the others.
OUTCOME_AMBIGUOUS = "ambiguous"
#: The caller's hint names another operation than the request resolves to; the hint wins.
OUTCOME_HINT_MISMATCH = "hint-mismatch"
#: Every outcome, in the order the docs list them.
OUTCOMES = (OUTCOME_MATCHED, OUTCOME_NO_PATH, OUTCOME_NO_METHOD, OUTCOME_AMBIGUOUS, OUTCOME_HINT_MISMATCH)

#: The verdict of an exchange whose operation could not be resolved.
VERDICT_UNCHECKED = "unchecked"

#: The operation came from the exchange's ``operation`` hint.
SOURCE_HINT = "hint"
#: The operation was inferred from the request's method and path.
SOURCE_REQUEST = "request"

#: Segment ranks: lower is more concrete.
_RANK_LITERAL = 0
_RANK_MIXED = 1
_RANK_VARIABLE = 2

_WHOLE_VARIABLE_RE = re.compile(r"^\{([^{}]+)\}$")
_VARIABLE_RE = re.compile(r"\{([^{}]+)\}")
#: ``scheme://host/path`` (the scheme may itself be a ``{variable}``) or ``//host/path``.
_ABSOLUTE_URL_RE = re.compile(r"^(?:[A-Za-z{][A-Za-z0-9+.\-{}]*:)?//([^/?#]*)([^?#]*)")


# =============================================================================================
# Public result types
# =============================================================================================


@dataclass(frozen=True)
class OperationRef:
    """One operation of the specification.

    Attributes:
        method: Lowercase HTTP method, as the path item spells it.
        path: The path template (``/pets/{petId}``).
        pointer: JSON Pointer of the operation in the document (``/paths/~1pets~1{petId}/get``).
        operation_id: The ``operationId``, when the document gives one.
    """

    method: str
    path: str
    pointer: str
    operation_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """The JSON form used in reports.

        Returns:
            ``{"operationId", "method", "path", "pointer"}`` with the method upper-cased.
        """
        return {
            "operationId": self.operation_id,
            "method": self.method.upper(),
            "path": self.path,
            "pointer": self.pointer,
        }


@dataclass(frozen=True)
class Resolution:
    """Where one exchange landed, or why it did not land anywhere.

    Attributes:
        outcome: One of :data:`OUTCOMES`.
        reason: One sentence a person can act on.
        source: :data:`SOURCE_HINT` or :data:`SOURCE_REQUEST` — where the operation came from.
        operation: The operation to check (``matched`` and ``hint-mismatch`` only).
        path_parameters: Template variable → value as sent (see the module docstring).
        methods: For ``no-method``: the methods the matching path declares, upper-cased.
        candidates: For ``ambiguous``: the operations that tie. For ``hint-mismatch``: the
            operation(s) the request itself resolves to (empty when it resolves to none).
        server: The server URL whose base path was removed, when one was.
        path: The request path that was matched, after the base path was removed.
    """

    outcome: str
    reason: str
    source: str = SOURCE_REQUEST
    operation: Optional[OperationRef] = None
    path_parameters: Mapping[str, str] = field(default_factory=dict)
    methods: Tuple[str, ...] = ()
    candidates: Tuple[OperationRef, ...] = ()
    server: Optional[str] = None
    path: Optional[str] = None

    @property
    def resolved(self) -> bool:
        """Whether there is an operation to check the exchange against.

        Returns:
            True for ``matched`` and ``hint-mismatch`` (the hint wins).
        """
        return self.operation is not None and self.outcome in (OUTCOME_MATCHED, OUTCOME_HINT_MISMATCH)

    def to_dict(self) -> Dict[str, Any]:
        """The JSON form used in reports.

        Returns:
            ``outcome``, ``reason`` and ``source`` always; ``verdict: "unchecked"`` when the
            exchange did not resolve; ``operation``, ``pathParameters``, ``methods``,
            ``candidates``, ``server`` and ``path`` when they carry something.
        """
        data: Dict[str, Any] = {"outcome": self.outcome, "reason": self.reason, "source": self.source}
        if not self.resolved:
            data["verdict"] = VERDICT_UNCHECKED
        if self.operation is not None:
            data["operation"] = self.operation.to_dict()
            data["pathParameters"] = dict(self.path_parameters)
        if self.methods:
            data["methods"] = list(self.methods)
        if self.candidates:
            data["candidates"] = [candidate.to_dict() for candidate in self.candidates]
        if self.server is not None:
            data["server"] = self.server
        if self.path is not None:
            data["path"] = self.path
        return data


def verdict_after_checks(resolution: Resolution, checked_verdict: str) -> str:
    """The verdict an exchange gets once its checks have run.

    The one place that guarantees an unresolved exchange is never reported ``passed``: whatever
    the later checks say, an exchange with no operation is ``unchecked``.

    Args:
        resolution: The exchange's resolution.
        checked_verdict: The verdict the request / response checks produced.

    Returns:
        :data:`VERDICT_UNCHECKED` when the exchange did not resolve, else ``checked_verdict``.
    """
    return checked_verdict if resolution.resolved else VERDICT_UNCHECKED


# =============================================================================================
# Index internals
# =============================================================================================


@dataclass(frozen=True)
class _Segment:
    """One segment of a path template.

    Attributes:
        rank: :data:`_RANK_LITERAL`, :data:`_RANK_MIXED` or :data:`_RANK_VARIABLE`.
        text: The segment as the template writes it.
        literal: The percent-decoded literal (literal segments only).
        names: The variable names, in order (mixed and variable segments).
        pattern: The full-match pattern of a mixed segment, one group per variable.
    """

    rank: int
    text: str
    literal: Optional[str] = None
    names: Tuple[str, ...] = ()
    pattern: Optional[Pattern[str]] = None


@dataclass
class _Template:
    """One path template and the operations declared on it.

    Attributes:
        path: The template as the document writes it.
        segments: Its parsed segments.
        ranks: The rank of each segment, for precedence.
        trailing_slash: Whether the template ends with ``/`` (and is not ``/``).
        operations: Lowercase method → operation.
        servers: Lowercase method → ids of the servers the operation is served from.
    """

    path: str
    segments: Tuple[_Segment, ...]
    ranks: Tuple[int, ...]
    trailing_slash: bool
    operations: Dict[str, OperationRef] = field(default_factory=dict)
    servers: Dict[str, FrozenSet[int]] = field(default_factory=dict)


class _Node:
    """A node of the segment trie the templates are stored in."""

    __slots__ = ("literals", "mixed", "variable", "templates")

    def __init__(self) -> None:
        """An empty node."""
        self.literals: Dict[str, _Node] = {}
        self.mixed: Dict[str, Tuple[Pattern[str], _Node]] = {}
        self.variable: Optional[_Node] = None
        self.templates: List[_Template] = []


@dataclass(frozen=True)
class _Server:
    """One server, compiled for matching.

    Attributes:
        url: The URL as the document writes it.
        prefix: Matches the server's base path at the start of a request path; ``None`` when
            the server has no base path.
        host: Full-matches the server's host; ``None`` for a relative server (any host).
        weight: Length of the base path, so longer bases are tried first.
    """

    url: str
    prefix: Optional[Pattern[str]]
    host: Optional[Pattern[str]]
    weight: int


@dataclass(frozen=True)
class _Attempt:
    """One way of reading the request path: a base path removed (or not).

    Attributes:
        path: The path left after the base path was removed.
        servers: Ids of the servers that allow this reading; ``None`` means any operation.
        server_url: The server whose base path was removed, for the report.
    """

    path: str
    servers: Optional[FrozenSet[int]]
    server_url: Optional[str]


def _mapping(value: Any) -> Mapping[str, Any]:
    """Coerce a document or exchange node to a mapping.

    Args:
        value: Any node.

    Returns:
        The node when it is a mapping, else an empty one.
    """
    return value if isinstance(value, Mapping) else {}


def _parse_segment(text: str) -> _Segment:
    """Parse one template segment.

    Args:
        text: The segment (``pets``, ``{petId}``, ``{name}.{ext}``).

    Returns:
        The parsed segment.
    """
    whole = _WHOLE_VARIABLE_RE.match(text)
    if whole:
        return _Segment(rank=_RANK_VARIABLE, text=text, names=(whole.group(1),))
    names = tuple(_VARIABLE_RE.findall(text))
    if not names:
        return _Segment(rank=_RANK_LITERAL, text=text, literal=unquote(text))
    parts: List[str] = []
    position = 0
    for index, match in enumerate(_VARIABLE_RE.finditer(text)):
        parts.append(re.escape(text[position : match.start()]))
        parts.append(f"(?P<v{index}>.+?)")
        position = match.end()
    parts.append(re.escape(text[position:]))
    return _Segment(rank=_RANK_MIXED, text=text, names=names, pattern=re.compile("".join(parts)))


def _variable_pattern(name: str, variables: Mapping[str, Mapping[str, Any]], *, in_host: bool) -> str:
    """The regular expression one server variable stands for.

    Args:
        name: The variable name.
        variables: The server's ``variables`` object.
        in_host: Whether the variable sits in the host (free-form values match anything there).

    Returns:
        An alternation of the allowed values, or a catch-all for a free-form variable.
    """
    spec = variables.get(name)
    spec = spec if isinstance(spec, Mapping) else {}
    values = [str(value) for value in spec.get("enum") or [] if isinstance(value, (str, int, float))]
    default = spec.get("default")
    if values and isinstance(default, (str, int, float)) and str(default) not in values:
        values.append(str(default))
    if not values and not in_host and isinstance(default, (str, int, float)):
        values = [str(default)]
    if not values:
        return "[^/]*?" if not in_host else ".*?"
    alternatives = sorted({value.strip("/") if not in_host else value for value in values}, key=len, reverse=True)
    return "(?:" + "|".join(re.escape(value) for value in alternatives) + ")"


def _template_pattern(text: str, variables: Mapping[str, Mapping[str, Any]], *, in_host: bool) -> str:
    """Turn a server URL part with ``{variables}`` into a regular expression.

    Args:
        text: The host or the base path.
        variables: The server's ``variables`` object.
        in_host: Whether ``text`` is the host.

    Returns:
        The pattern (unanchored).
    """
    parts: List[str] = []
    position = 0
    for match in _VARIABLE_RE.finditer(text):
        parts.append(re.escape(text[position : match.start()]))
        parts.append(_variable_pattern(match.group(1), variables, in_host=in_host))
        position = match.end()
    parts.append(re.escape(text[position:]))
    return "".join(parts)


def _compile_server(url: str, variables: Mapping[str, Mapping[str, Any]]) -> _Server:
    """Compile one server URL.

    Args:
        url: The server URL (absolute, ``//host/path`` or relative like ``/v2``).
        variables: Its ``variables`` object (may be empty).

    Returns:
        The compiled server.
    """
    raw = url.strip()
    absolute = _ABSOLUTE_URL_RE.match(raw)
    if absolute:
        host_text, path_text = absolute.group(1), absolute.group(2)
    else:
        host_text, path_text = None, raw.split("?", 1)[0].split("#", 1)[0]
    base = "/".join(tokenize_path(path_text))
    prefix = None
    if base:
        pattern = _template_pattern(base, variables, in_host=False)
        prefix = re.compile(r"^/" + pattern + r"(?=/|$)")
    host = None
    if host_text:
        host = re.compile(_template_pattern(host_text.lower(), variables, in_host=True), re.IGNORECASE)
    return _Server(url=url, prefix=prefix, host=host, weight=len(base))


def _server_list(node: Any) -> List[Tuple[str, Mapping[str, Mapping[str, Any]]]]:
    """Read an OpenAPI 3.x ``servers`` array.

    Args:
        node: The ``servers`` value (any shape).

    Returns:
        ``(url, variables)`` per usable server; empty when none is declared.
    """
    servers: List[Tuple[str, Mapping[str, Mapping[str, Any]]]] = []
    for entry in node if isinstance(node, list) else []:
        if not isinstance(entry, Mapping) or not isinstance(entry.get("url"), str):
            continue
        variables = entry.get("variables")
        servers.append((entry["url"], variables if isinstance(variables, Mapping) else {}))
    return servers


def _host_of(url: str) -> Optional[str]:
    """The host (with port, lowercase) of an absolute request URL.

    Args:
        url: The request URL.

    Returns:
        The host, or ``None`` for a path.
    """
    if "//" not in url:
        return None
    return (urlsplit(url).netloc.rsplit("@", 1)[-1] or "").lower() or None


def _request_path(target: str) -> str:
    """The raw path of a request URL or path, query and fragment removed.

    Args:
        target: An absolute URL or a path.

    Returns:
        The path, always starting with ``/`` and still percent-encoded.
    """
    if "//" in target.split("?", 1)[0]:
        path = urlsplit(target).path
    else:
        path = target.split("#", 1)[0].split("?", 1)[0]
    return path if path.startswith("/") else "/" + path


def _dominates(left: Tuple[int, ...], right: Tuple[int, ...]) -> bool:
    """Whether a template is more concrete than another of the same length.

    Args:
        left: Segment ranks of one template.
        right: Segment ranks of the other.

    Returns:
        True when ``left`` is as concrete at every segment and more concrete at one.
    """
    return all(a <= b for a, b in zip(left, right)) and left != right


def _bind(template: _Template, segments: Sequence[str]) -> Optional[Dict[str, str]]:
    """Bind a request path's segments to a template's variables.

    Args:
        template: The template.
        segments: The request segments, as sent.

    Returns:
        Variable → value as sent, or ``None`` when the path does not fit the template.
    """
    if len(segments) != len(template.segments):
        return None
    values: Dict[str, str] = {}
    for declared, actual in zip(template.segments, segments):
        if declared.rank == _RANK_LITERAL:
            if unquote(actual) != declared.literal:
                return None
        elif declared.rank == _RANK_VARIABLE:
            if actual == "":
                return None
            values[declared.names[0]] = actual
        else:
            assert declared.pattern is not None
            match = declared.pattern.fullmatch(actual)
            if match is None:
                return None
            for index, name in enumerate(declared.names):
                values[name] = match.group(f"v{index}")
    return values


def _methods_text(methods: Iterable[str]) -> str:
    """Methods for a sentence: ``GET, POST``.

    Args:
        methods: Methods in any case.

    Returns:
        Sorted, upper-cased, comma-separated.
    """
    return ", ".join(sorted({method.upper() for method in methods}))


def _names(refs: Iterable[OperationRef]) -> str:
    """Operations for a sentence: ``GET /a, GET /b``.

    Args:
        refs: The operations.

    Returns:
        One ``METHOD path`` per operation, comma-separated.
    """
    return ", ".join(f"{ref.method.upper()} {ref.path}" for ref in refs)


# =============================================================================================
# The index
# =============================================================================================


class OperationIndex:
    """The operations of one specification, indexed for resolution.

    Build it once per specification (:meth:`from_document` or :meth:`from_canonical`) and resolve
    any number of exchanges against it; it never mutates the document it was built from.
    """

    def __init__(self) -> None:
        """An empty index; use :meth:`from_document` or :meth:`from_canonical`."""
        self._root = _Node()
        self._templates: Dict[str, _Template] = {}
        self._servers: List[_Server] = []
        self._server_ids: Dict[Tuple[str, str], int] = {}
        self._by_operation_id: Dict[str, List[OperationRef]] = {}

    # -----------------------------------------------------------------------------------------
    # Construction
    # -----------------------------------------------------------------------------------------

    @classmethod
    def from_document(cls, document: Mapping[str, Any]) -> "OperationIndex":
        """Index an OpenAPI 3.x or Swagger 2.0 document.

        Args:
            document: The parsed document. Anything without ``paths`` indexes as empty.

        Returns:
            The index.
        """
        index = cls()
        doc = _mapping(document)
        paths = _mapping(doc.get("paths"))
        root_servers: List[Tuple[str, Mapping[str, Mapping[str, Any]]]]
        if "swagger" in doc:
            host = doc.get("host") if isinstance(doc.get("host"), str) else ""
            base_path = doc.get("basePath") if isinstance(doc.get("basePath"), str) else "/"
            root_servers = [(f"//{host}{base_path}" if host else str(base_path), {})]
        else:
            root_servers = _server_list(doc.get("servers")) or [("/", {})]
        root_ids = index._add_servers(root_servers)
        for path, item in paths.items():
            if not isinstance(path, str) or not isinstance(item, Mapping):
                continue
            path_ids = index._add_servers(_server_list(item.get("servers"))) or root_ids
            for method, operation in item.items():
                method_key = normalize_method(str(method))
                if not is_http_method(method_key) or not isinstance(operation, Mapping):
                    continue
                op_ids = index._add_servers(_server_list(operation.get("servers"))) or path_ids
                operation_id = operation.get("operationId")
                index._add_operation(path, method_key, operation_id if isinstance(operation_id, str) else None, op_ids)
        return index

    @classmethod
    def from_canonical(cls, api: Any) -> "OperationIndex":
        """Index the canonical model of a project version or catalog revision.

        The model's native document (``raw``) is preferred when it is an OpenAPI or Swagger
        document, because only it keeps path-level and operation-level ``servers``. Without it
        the operations' ``http_method`` / ``http_path`` and the model's ``servers`` are used.

        Args:
            api: A :class:`app.canonical_model.CanonicalApi`.

        Returns:
            The index.
        """
        raw = getattr(api, "raw", None)
        if isinstance(raw, Mapping) and isinstance(raw.get("paths"), Mapping):
            return cls.from_document(raw)
        index = cls()
        servers: List[Tuple[str, Mapping[str, Mapping[str, Any]]]] = []
        for server in getattr(api, "servers", None) or []:
            variables = {
                variable.name: {"default": variable.default, "enum": variable.enum} for variable in server.variables
            }
            servers.append((server.url, variables))
        root_ids = index._add_servers(servers or [("/", {})])
        for service in getattr(api, "services", None) or []:
            for operation in service.operations:
                if not operation.http_method or not operation.http_path:
                    continue
                method_key = normalize_method(operation.http_method)
                if not is_http_method(method_key):
                    continue
                operation_id = (operation.extras or {}).get("operationId")
                index._add_operation(
                    operation.http_path,
                    method_key,
                    operation_id if isinstance(operation_id, str) else None,
                    root_ids,
                )
        return index

    def _add_servers(self, servers: Sequence[Tuple[str, Mapping[str, Mapping[str, Any]]]]) -> FrozenSet[int]:
        """Compile servers (once each) and return their ids.

        Args:
            servers: ``(url, variables)`` pairs.

        Returns:
            Their ids; empty when ``servers`` is.
        """
        ids = set()
        for url, variables in servers:
            compiled = _compile_server(url, variables)
            key = (
                compiled.prefix.pattern if compiled.prefix else "",
                compiled.host.pattern if compiled.host else "",
            )
            if key not in self._server_ids:
                self._server_ids[key] = len(self._servers)
                self._servers.append(compiled)
            ids.add(self._server_ids[key])
        return frozenset(ids)

    def _add_operation(self, path: str, method: str, operation_id: Optional[str], servers: FrozenSet[int]) -> None:
        """Record one operation in the trie.

        Args:
            path: Its path template.
            method: Lowercase method.
            operation_id: Its ``operationId``.
            servers: Ids of the servers it is served from.
        """
        template = self._templates.get(path)
        if template is None:
            segments = tuple(_parse_segment(text) for text in tokenize_path(path))
            template = _Template(
                path=path,
                segments=segments,
                ranks=tuple(segment.rank for segment in segments),
                trailing_slash=path.endswith("/") and path != "/",
            )
            self._templates[path] = template
            node = self._root
            for segment in segments:
                if segment.rank == _RANK_LITERAL:
                    node = node.literals.setdefault(segment.literal or "", _Node())
                elif segment.rank == _RANK_VARIABLE:
                    if node.variable is None:
                        node.variable = _Node()
                    node = node.variable
                else:
                    assert segment.pattern is not None
                    if segment.text not in node.mixed:
                        node.mixed[segment.text] = (segment.pattern, _Node())
                    node = node.mixed[segment.text][1]
            node.templates.append(template)
        if method in template.operations:
            return
        ref = OperationRef(method=method, path=path, pointer=operation_pointer(path, method), operation_id=operation_id)
        template.operations[method] = ref
        template.servers[method] = servers
        if operation_id:
            self._by_operation_id.setdefault(operation_id, []).append(ref)

    # -----------------------------------------------------------------------------------------
    # Lookup
    # -----------------------------------------------------------------------------------------

    @property
    def operation_count(self) -> int:
        """How many operations the index holds.

        Returns:
            The count.
        """
        return sum(len(template.operations) for template in self._templates.values())

    def operations(self) -> List[OperationRef]:
        """Every operation the index holds, for coverage reports.

        Returns:
            The operations, sorted by path template then method.
        """
        refs = [ref for template in self._templates.values() for ref in template.operations.values()]
        return sorted(refs, key=lambda ref: (ref.path, ref.method))

    def _walk(
        self, node: _Node, segments: Sequence[str], decoded: Sequence[str], at: int, out: List[_Template]
    ) -> None:
        """Collect every template the segments fit, depth first.

        Args:
            node: The current trie node.
            segments: Request segments as sent.
            decoded: The same segments percent-decoded.
            at: Index of the segment to match next.
            out: Where matching templates are appended.
        """
        if at == len(segments):
            out.extend(node.templates)
            return
        child = node.literals.get(decoded[at])
        if child is not None:
            self._walk(child, segments, decoded, at + 1, out)
        for pattern, mixed_child in node.mixed.values():
            if pattern.fullmatch(segments[at]):
                self._walk(mixed_child, segments, decoded, at + 1, out)
        if node.variable is not None and segments[at] != "":
            self._walk(node.variable, segments, decoded, at + 1, out)

    def _attempts(self, target: str, *, base_path: Optional[str], match_host: bool) -> Tuple[List[_Attempt], str]:
        """The readings of a request path to try, in order.

        Args:
            target: The request URL or path.
            base_path: The caller's base path override, if any.
            match_host: Whether the request host must match a server host.

        Returns:
            ``(attempts, raw_path)``. With ``base_path``, a single attempt (or none when the path
            does not start with it).
        """
        raw = _request_path(target)
        if base_path is not None:
            base = "/".join(tokenize_path(base_path))
            if not base:
                return [_Attempt(raw, None, None)], raw
            match = re.match(r"^/" + re.escape(base) + r"(?=/|$)", raw)
            if match is None:
                return [], raw
            return [_Attempt(raw[match.end() :] or "/", None, None)], raw
        host = _host_of(target) if match_host else None
        allowed = [
            (server_id, server)
            for server_id, server in enumerate(self._servers)
            if host is None
            or server.host is None
            or server.host.fullmatch(host)
            or server.host.fullmatch(host.rsplit(":", 1)[0])
        ]
        grouped: Dict[str, List[Tuple[int, _Server]]] = {}
        for server_id, server in sorted(allowed, key=lambda pair: -pair[1].weight):
            if server.prefix is None:
                continue
            match = server.prefix.match(raw)
            if match is not None:
                grouped.setdefault(raw[match.end() :] or "/", []).append((server_id, server))
        attempts = [
            _Attempt(path, frozenset(server_id for server_id, _ in group), group[0][1].url)
            for path, group in grouped.items()
        ]
        # Last: the path as given — a path recorded without its base still resolves.
        attempts.append(_Attempt(raw, None if host is None else frozenset(sid for sid, _ in allowed), None))
        return attempts, raw

    def _templates_for(self, attempt: _Attempt, method: Optional[str]) -> List[_Template]:
        """The templates an attempt's path fits, keeping those served by the attempt's servers.

        Args:
            attempt: The reading of the path.
            method: The request method (lowercase), used to pick the servers to compare.

        Returns:
            The fitting templates (any method).
        """
        segments = tokenize_path(attempt.path)
        out: List[_Template] = []
        self._walk(self._root, segments, [unquote(segment) for segment in segments], 0, out)
        if attempt.servers is None:
            return out
        kept = []
        for template in out:
            methods = [method] if method in template.servers else list(template.servers)
            if any(template.servers[name] & attempt.servers for name in methods):
                kept.append(template)
        return kept

    @staticmethod
    def _best(templates: List[_Template], trailing_slash: bool) -> List[_Template]:
        """The templates no other template is more concrete than.

        Args:
            templates: Templates the path fits.
            trailing_slash: Whether the request path ends with ``/``.

        Returns:
            The most concrete ones; when both spellings of a path are declared, the one that
            agrees on the trailing slash.
        """
        best = [t for t in templates if not any(_dominates(o.ranks, t.ranks) for o in templates if o is not t)]
        spellings: Dict[Tuple[str, ...], List[_Template]] = {}
        for template in best:
            spellings.setdefault(tuple(segment.text for segment in template.segments), []).append(template)
        kept: List[_Template] = []
        for group in spellings.values():
            agreeing = [template for template in group if template.trailing_slash == trailing_slash]
            kept.extend(agreeing if agreeing and len(group) > 1 else group)
        return kept

    # -----------------------------------------------------------------------------------------
    # Resolution
    # -----------------------------------------------------------------------------------------

    def resolve_request(
        self, method: str, target: str, *, base_path: Optional[str] = None, match_host: bool = False
    ) -> Resolution:
        """Infer the operation of a request from its method and path.

        Args:
            method: The request method, any case.
            target: The request URL (``https://api.acme.com/v2/pets/42``) or path (``/pets/42``).
            base_path: Overrides the servers: this base path is removed and nothing else.
            match_host: Whether the URL's host must match the server's host.

        Returns:
            The resolution (``source`` is :data:`SOURCE_REQUEST`).
        """
        method_key = normalize_method(method)
        attempts, raw = self._attempts(target, base_path=base_path, match_host=match_host)
        if not attempts:
            return Resolution(
                outcome=OUTCOME_NO_PATH,
                reason=f"{raw} does not start with the base path {base_path}",
                path=raw,
            )
        for attempt in attempts:
            fitting = self._templates_for(attempt, method_key)
            if not fitting:
                continue
            trailing = attempt.path.endswith("/") and attempt.path != "/"
            best = self._best(fitting, trailing)
            with_method = [t for t in best if method_key in t.operations]
            if not with_method:
                methods = sorted({m.upper() for t in best for m in t.operations})
                paths = ", ".join(t.path for t in best)
                return Resolution(
                    outcome=OUTCOME_NO_METHOD,
                    reason=f"{paths} does not declare {method_key.upper()}; it declares {_methods_text(methods)}",
                    methods=tuple(methods),
                    server=attempt.server_url,
                    path=attempt.path,
                )
            if len(with_method) > 1:
                candidates = tuple(t.operations[method_key] for t in sorted(with_method, key=lambda t: t.path))
                return Resolution(
                    outcome=OUTCOME_AMBIGUOUS,
                    reason=f"{method_key.upper()} {attempt.path} fits {len(candidates)} operations equally: "
                    f"{_names(candidates)}; name one with the exchange's operation hint",
                    candidates=candidates,
                    server=attempt.server_url,
                    path=attempt.path,
                )
            template = with_method[0]
            return Resolution(
                outcome=OUTCOME_MATCHED,
                reason=f"{method_key.upper()} {attempt.path} is {method_key.upper()} {template.path}",
                operation=template.operations[method_key],
                path_parameters=_bind(template, tokenize_path(attempt.path)) or {},
                server=attempt.server_url,
                path=attempt.path,
            )
        tried = ", ".join(sorted({a.path for a in attempts}))
        return Resolution(
            outcome=OUTCOME_NO_PATH,
            reason=f"no path template fits {raw}" + (f" (tried {tried})" if tried != raw else ""),
            path=raw,
        )

    def resolve_hint(self, hint: Mapping[str, Any]) -> Resolution:
        """Find the operation an exchange's ``operation`` hint names.

        Args:
            hint: ``{"operationId"}`` or ``{"method", "path"}`` (a path template).

        Returns:
            ``matched`` with the operation; ``no-path`` for an unknown ``operationId`` or path;
            ``no-method`` when the path lacks the method; ``ambiguous`` when an ``operationId``
            is declared more than once.
        """
        if "operationId" in hint:
            operation_id = str(hint["operationId"])
            refs = self._by_operation_id.get(operation_id, [])
            if not refs:
                return Resolution(
                    outcome=OUTCOME_NO_PATH, reason=f"no operation has operationId {operation_id}", source=SOURCE_HINT
                )
            if len(refs) > 1:
                return Resolution(
                    outcome=OUTCOME_AMBIGUOUS,
                    reason=f"operationId {operation_id} is declared {len(refs)} times: {_names(refs)}",
                    source=SOURCE_HINT,
                    candidates=tuple(refs),
                )
            ref = refs[0]
            return Resolution(
                outcome=OUTCOME_MATCHED, reason=f"the hint names {operation_id}", source=SOURCE_HINT, operation=ref
            )
        path = str(hint.get("path") or "")
        method_key = normalize_method(str(hint.get("method") or ""))
        template = self._templates.get(path)
        if template is None:
            return Resolution(
                outcome=OUTCOME_NO_PATH, reason=f"the hint names {path}, which is not declared", source=SOURCE_HINT
            )
        if method_key not in template.operations:
            methods = tuple(sorted(m.upper() for m in template.operations))
            return Resolution(
                outcome=OUTCOME_NO_METHOD,
                reason=f"the hint names {method_key.upper()} {path}; {path} declares {_methods_text(methods)}",
                source=SOURCE_HINT,
                methods=methods,
            )
        return Resolution(
            outcome=OUTCOME_MATCHED,
            reason=f"the hint names {method_key.upper()} {path}",
            source=SOURCE_HINT,
            operation=template.operations[method_key],
        )

    def resolve(
        self,
        method: Optional[str],
        target: Optional[str],
        *,
        hint: Optional[Mapping[str, Any]] = None,
        base_path: Optional[str] = None,
        match_host: bool = False,
    ) -> Resolution:
        """Resolve one request, honouring a hint.

        Args:
            method: The request method, if the exchange records one.
            target: The request URL or path, if the exchange records one.
            hint: The exchange's ``operation`` hint, if any. It always wins over inference.
            base_path: Overrides the servers (see :meth:`resolve_request`).
            match_host: Whether the URL's host must match the server's host.

        Returns:
            The resolution.
        """
        if hint is None:
            if not method or not target:
                return Resolution(
                    outcome=OUTCOME_NO_PATH,
                    reason="the exchange has no request method and path, and no operation hint",
                )
            return self.resolve_request(method, target, base_path=base_path, match_host=match_host)
        hinted = self.resolve_hint(hint)
        if hinted.operation is None or not method:
            return hinted
        ref = hinted.operation
        if not target:
            if normalize_method(method) == ref.method:
                return hinted
            return Resolution(
                outcome=OUTCOME_HINT_MISMATCH,
                reason=f"the hint names {_names([ref])}, but the request is a {method.upper()}",
                source=SOURCE_HINT,
                operation=ref,
            )
        inferred = self.resolve_request(method, target, base_path=base_path, match_host=match_host)
        agrees = (inferred.outcome == OUTCOME_MATCHED and inferred.operation == ref) or (
            inferred.outcome == OUTCOME_AMBIGUOUS and ref in inferred.candidates
        )
        server, path, values = self._bind_hint(ref, target, base_path=base_path, match_host=match_host)
        if agrees:
            return Resolution(
                outcome=OUTCOME_MATCHED,
                reason=f"the hint names {_names([ref])}, and the request fits it",
                source=SOURCE_HINT,
                operation=ref,
                path_parameters=values or {},
                server=server,
                path=path,
            )
        if inferred.operation is not None:
            others: Tuple[OperationRef, ...] = (inferred.operation,)
        else:
            others = inferred.candidates
        found = (
            f"the request resolves to {_names(others)}"
            if others
            else f"the request does not resolve ({inferred.reason})"
        )
        return Resolution(
            outcome=OUTCOME_HINT_MISMATCH,
            reason=f"the hint names {_names([ref])}, but {found}; the hint wins",
            source=SOURCE_HINT,
            operation=ref,
            path_parameters=values or {},
            candidates=others,
            server=server,
            path=path if path is not None else inferred.path,
        )

    def _bind_hint(
        self, ref: OperationRef, target: str, *, base_path: Optional[str], match_host: bool
    ) -> Tuple[Optional[str], Optional[str], Optional[Dict[str, str]]]:
        """Bind a request path to the hinted operation's template, if it fits under some reading.

        Args:
            ref: The hinted operation.
            target: The request URL or path.
            base_path: The caller's base path override.
            match_host: Whether the URL's host must match.

        Returns:
            ``(server_url, path, values)`` of the first reading that fits; all ``None`` otherwise.
        """
        template = self._templates[ref.path]
        attempts, _ = self._attempts(target, base_path=base_path, match_host=match_host)
        for attempt in attempts:
            values = _bind(template, tokenize_path(attempt.path))
            if values is not None:
                return attempt.server_url, attempt.path, values
        return None, None, None


# =============================================================================================
# Exchanges
# =============================================================================================


def resolve_exchange(
    index: OperationIndex,
    exchange: Mapping[str, Any],
    *,
    base_path: Optional[str] = None,
    match_host: bool = False,
) -> Resolution:
    """Resolve one ``apiome.contract.exchange/v1`` exchange (SCT-1.3).

    Args:
        index: The specification's index.
        exchange: A normalized exchange (:func:`app.contract_exchange.normalize_exchange`).
        base_path: The caller's base path override (``--base-path`` / ``base_path``).
        match_host: Whether the URL's host must match a server's host.

    Returns:
        The resolution.
    """
    request = _mapping(exchange.get("request"))
    target = request.get("url") or request.get("path")
    hint = exchange.get("operation") if isinstance(exchange.get("operation"), Mapping) else None
    return index.resolve(
        request.get("method"),
        target if isinstance(target, str) else None,
        hint=hint,
        base_path=base_path,
        match_host=match_host,
    )


def _cache_key(exchange: Mapping[str, Any]) -> Tuple[Any, ...]:
    """What a resolution depends on, so repeated calls resolve once.

    Args:
        exchange: A normalized exchange.

    Returns:
        A hashable key.
    """
    request = _mapping(exchange.get("request"))
    hint = _mapping(exchange.get("operation"))
    return (
        request.get("method"),
        request.get("url"),
        request.get("path"),
        tuple(sorted((str(k), str(v)) for k, v in hint.items())),
        "operation" in exchange,
    )


def resolve_exchanges(
    index: OperationIndex,
    exchanges: Iterable[Mapping[str, Any]],
    *,
    base_path: Optional[str] = None,
    match_host: bool = False,
) -> List[Resolution]:
    """Resolve a batch of exchanges, each distinct request once.

    Args:
        index: The specification's index.
        exchanges: Normalized exchanges.
        base_path: The caller's base path override.
        match_host: Whether the URL's host must match a server's host.

    Returns:
        One resolution per exchange, in order.
    """
    cache: Dict[Tuple[Any, ...], Resolution] = {}
    results: List[Resolution] = []
    for exchange in exchanges:
        key = _cache_key(exchange)
        resolution = cache.get(key)
        if resolution is None:
            resolution = resolve_exchange(index, exchange, base_path=base_path, match_host=match_host)
            cache[key] = resolution
        results.append(resolution)
    return results
