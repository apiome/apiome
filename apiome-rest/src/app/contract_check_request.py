"""Request validation for contract checks — SCT-2.2 (#7379). Pure.

Once an exchange has landed on an operation (:mod:`app.contract_check_resolve`, SCT-2.1), its
request is checked against that operation, part by part:

* **Parameters** in ``path``, ``query``, ``header`` and ``cookie``: required ones must be there,
  and each value is deserialized by its ``style`` / ``explode``
  (:mod:`app.contract_check_styles`) — or parsed by its media type for a ``content``-typed
  parameter — and validated against its schema. A query value that carries a reserved character
  unencoded is reported unless the parameter sets ``allowReserved``. Query parameters and headers
  the operation does not declare are reported (standard HTTP and browser headers excepted).
* **Security**: whether a credential the operation's ``security`` requires is *present* where its
  scheme says it goes. The value is never read beyond the scheme word of ``Authorization``
  (``Bearer``, ``Basic``), never stored and never rendered in a finding.
* **Body**: required-ness, whether a body is declared at all, the media type (exact, then the most
  specific covering range — ``application/*+json``, ``application/*``, ``*/*``), and the body
  itself: JSON validated against the schema, ``application/x-www-form-urlencoded`` and
  ``multipart/form-data`` read field by field (with ``encoding``), and ``readOnly`` properties
  refused in a request (OpenAPI 3.0: a required ``readOnly`` property is not required in one).

Schemas are evaluated through the IXH-5.1 validator via :class:`app.pact_oas_schema.ProviderSchemas`
(JSON Schema 2020-12; OpenAPI 3.0's ``nullable`` and boolean ``exclusiveMinimum`` lifted; 3.1's
``const`` and ``prefixItems`` native). Swagger 2.0 is rewritten to 3.0 first and every pointer is
mapped back (:mod:`app.contract_check_swagger`). The rules this check shares with the
pact-versus-OpenAPI comparison live in :mod:`app.openapi_request_rules`.

What the engine cannot read is **unchecked**, with its reason — a JSON body that does not parse,
a multipart body without a boundary, an XML body (SCT-2.6) — never failed and never passed.
Findings use the model of :mod:`app.contract_check_findings`; each one points into the exchange
and into the spec.
"""

from __future__ import annotations

import base64
import binascii
import json
from dataclasses import dataclass, field
from email.message import Message
from email.parser import BytesParser
from email.policy import HTTP
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple
from urllib.parse import urlsplit

from .change_taxonomy_enum import json_pointer_escape
from .contract_check_findings import (
    Finding,
    Unchecked,
    sort_findings,
    verdict_of,
)
from .contract_check_resolve import Resolution
from .contract_check_styles import (
    DEFAULT_STYLES,
    SHAPE_ARRAY,
    SHAPE_OBJECT,
    SHAPE_PRIMITIVE,
    Parsed,
    QueryPair,
    default_explode,
    deserialize_cookie,
    deserialize_header,
    deserialize_path,
    deserialize_query,
    parse_cookie_header,
    split_query_string,
    unencoded_reserved,
)
from .contract_check_swagger import SwaggerPointers, is_swagger2, upgrade_for_check
from .contract_exchange import is_json_media_type, media_type
from .openapi_request_rules import (
    UNDECLARED_REQUEST_HEADERS,
    DeclaredParameter,
    merged_parameters,
    pick_media,
    range_matches,
    text_readings,
    value_at,
)
from .pact_matching_rules import schema_types
from .pact_oas_schema import REQUEST, ProviderSchemas, pointer_tokens

__all__ = ["RequestCheck", "RequestChecker", "check_request"]

#: Headers a browser, proxy or HTTP library adds that no operation declares, on top of the
#: shared list (:data:`app.openapi_request_rules.UNDECLARED_REQUEST_HEADERS`). A HAR from browser
#: devtools carries all of them.
_TRANSPORT_HEADERS = frozenset(
    {
        "content-encoding",
        "dnt",
        "expect",
        "if-match",
        "if-modified-since",
        "if-none-match",
        "if-range",
        "if-unmodified-since",
        "keep-alive",
        "priority",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "transfer-encoding",
        "upgrade",
        "upgrade-insecure-requests",
        "x-requested-with",
    }
)

#: Headers whose value is a credential whatever the spec says; never rendered.
_CREDENTIAL_HEADERS = frozenset({"authorization", "cookie", "proxy-authorization"})

#: Header parameters OpenAPI says are ignored when declared.
_IGNORED_HEADER_PARAMETERS = frozenset({"accept", "content-type", "authorization"})

_FORM = "application/x-www-form-urlencoded"
_MULTIPART = "multipart/form-data"

#: How many nodes the ``readOnly`` walk visits in one body before it stops.
_MAX_READ_ONLY_NODES = 20_000


# =============================================================================================
# Result
# =============================================================================================


@dataclass
class RequestCheck:
    """The outcome of checking one request.

    Attributes:
        findings: What does not fit, in deterministic order.
        unchecked: The parts that could not be checked, each with its reason.
        checked: The parts that were checked (``path``, ``query``, ``header``, ``cookie``,
            ``security``, ``body``), in check order.
    """

    findings: List[Finding] = field(default_factory=list)
    unchecked: List[Unchecked] = field(default_factory=list)
    checked: List[str] = field(default_factory=list)

    @property
    def verdict(self) -> str:
        """``failed`` with any error, else ``passed`` when anything was checked, else ``unchecked``.

        Returns:
            The verdict of the request side.
        """
        return verdict_of(self.findings, checked=bool(self.checked))

    def to_dict(self) -> Dict[str, Any]:
        """The JSON form used in reports.

        Returns:
            ``verdict``, ``checked``, ``findings`` and ``unchecked``.
        """
        return {
            "verdict": self.verdict,
            "checked": list(self.checked),
            "findings": [finding.to_dict() for finding in self.findings],
            "unchecked": [entry.to_dict() for entry in self.unchecked],
        }


# =============================================================================================
# Small readers
# =============================================================================================


def _mapping(value: Any) -> Dict[str, Any]:
    """A dict, or an empty one.

    Args:
        value: Anything.

    Returns:
        ``value`` when it is a dict, else ``{}``.
    """
    return value if isinstance(value, dict) else {}


def _escape(token: Any) -> str:
    """Escape one JSON Pointer token.

    Args:
        token: The token.

    Returns:
        The escaped token.
    """
    return json_pointer_escape(str(token))


def _body_text(body: Mapping[str, Any]) -> Optional[str]:
    """The text of a ``text`` or UTF-8 ``base64`` body.

    Args:
        body: A normalized exchange body.

    Returns:
        The text, or ``None`` when the body is not text.
    """
    if "text" in body:
        return str(body["text"])
    if "base64" in body:
        try:
            return base64.b64decode(str(body["base64"])).decode("utf-8")
        except (binascii.Error, ValueError):
            return None
    return None


def _body_bytes(body: Mapping[str, Any]) -> bytes:
    """The bytes of a ``text`` or ``base64`` body.

    Args:
        body: A normalized exchange body.

    Returns:
        The bytes (empty for a ``json`` body).
    """
    if "base64" in body:
        try:
            return base64.b64decode(str(body["base64"]))
        except (binascii.Error, ValueError):
            return b""
    return str(body.get("text", "")).encode("utf-8")


def _shape(types: Optional[Set[str]]) -> str:
    """The serialization shape a schema's types call for.

    Args:
        types: The schema's types, or ``None``.

    Returns:
        ``array``, ``object`` or ``primitive``.
    """
    if types and "array" in types:
        return SHAPE_ARRAY
    if types and "object" in types:
        return SHAPE_OBJECT
    return SHAPE_PRIMITIVE


@dataclass
class _Part:
    """One part of a ``multipart/form-data`` body.

    Attributes:
        name: The form field name.
        content_type: The part's own ``Content-Type``, or ``None``.
        filename: The file name, for a file part.
        payload: The part's bytes.
    """

    name: str
    content_type: Optional[str]
    filename: Optional[str]
    payload: bytes


def _multipart_parts(data: bytes, content_type: str) -> Optional[List[_Part]]:
    """Split a ``multipart/form-data`` body into its parts.

    Args:
        data: The body.
        content_type: The request's ``Content-Type`` (it carries the boundary).

    Returns:
        The named parts, or ``None`` when the body cannot be read as multipart (no boundary, or
        no part at all).
    """
    if "boundary=" not in content_type.lower():
        return None
    head = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1", "replace")
    message: Message = BytesParser(policy=HTTP).parsebytes(head + data)
    if not message.is_multipart():
        return None
    parts: List[_Part] = []
    for part in message.iter_parts():  # type: ignore[attr-defined]
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        payload = part.get_payload(decode=True)
        parts.append(
            _Part(
                name=str(name),
                content_type=part.get("content-type"),
                filename=part.get_param("filename", header="content-disposition"),
                payload=payload if isinstance(payload, bytes) else b"",
            )
        )
    return parts or None


# =============================================================================================
# The checker
# =============================================================================================


@dataclass
class _Request:
    """The request side of one exchange, read once.

    Attributes:
        pairs: The query pairs.
        query_pointer: Where the query lives in the exchange (``/request/url`` or
            ``/request/query``).
        headers: Lower-cased name → ``[(position, name as sent, value)]``.
        cookies: Cookie name → ``[(value, header position)]``.
        target_pointer: Where the path lives (``/request/url`` or ``/request/path``).
    """

    pairs: List[QueryPair]
    query_pointer: str
    headers: Dict[str, List[Tuple[int, str, str]]]
    cookies: Dict[str, List[Tuple[str, int]]]
    target_pointer: str

    def header(self, lowered: str) -> Optional[Tuple[int, str, str]]:
        """The first header with a name, with repeated values joined by ``,``.

        Args:
            lowered: The lower-cased name.

        Returns:
            ``(position, name as sent, value)`` or ``None``.
        """
        found = self.headers.get(lowered)
        if not found:
            return None
        return found[0][0], found[0][1], ", ".join(value for _, _, value in found)

    def pair_pointer(self, pair: QueryPair) -> str:
        """Where one query pair lives in the exchange.

        Args:
            pair: The pair.

        Returns:
            ``/request/query/{i}`` for a listed pair, else the URL's pointer.
        """
        return f"/request/query/{pair.position}" if pair.position is not None else self.query_pointer


def _read_request(request: Mapping[str, Any]) -> _Request:
    """Read the query, headers and cookies of a normalized request.

    Args:
        request: The exchange's ``request``.

    Returns:
        The request, read.
    """
    pairs: List[QueryPair] = []
    if isinstance(request.get("url"), str):
        query = urlsplit(request["url"]).query
        pairs = split_query_string(query)
        query_pointer = target_pointer = "/request/url"
    else:
        listed = request.get("query") if isinstance(request.get("query"), list) else []
        pairs = [
            QueryPair(name=str(item["name"]), raw=str(item["value"]), encoded=False, position=position)
            for position, item in enumerate(listed)
        ]
        query_pointer, target_pointer = "/request/query", "/request/path"
    headers: Dict[str, List[Tuple[int, str, str]]] = {}
    cookies: Dict[str, List[Tuple[str, int]]] = {}
    for position, header in enumerate(request.get("headers") or []):
        name, value = str(header.get("name", "")), str(header.get("value", ""))
        headers.setdefault(name.lower(), []).append((position, name, value))
        if name.lower() == "cookie":
            for cookie, text in parse_cookie_header(value):
                cookies.setdefault(cookie, []).append((text, position))
    return _Request(pairs, query_pointer, headers, cookies, target_pointer)


class RequestChecker:
    """Checks requests against the operations of one spec.

    Build it once per spec and check any number of exchanges; the spec is never mutated.
    """

    def __init__(self, document: Mapping[str, Any]) -> None:
        """Prepare a spec.

        Args:
            document: The parsed OpenAPI 3.x or Swagger 2.0 document.
        """
        self._pointers: Optional[SwaggerPointers] = None
        if is_swagger2(document):
            self._pointers = SwaggerPointers(document)
            document = upgrade_for_check(document)
        self.document: Dict[str, Any] = dict(document)
        self.schemas = ProviderSchemas(self.document)
        self.index = self.schemas.index
        self._parameters: Dict[str, List[DeclaredParameter]] = {}

    def spec_pointer(self, pointer: str) -> str:
        """A pointer of the checked document, in the document the user wrote.

        Args:
            pointer: A JSON Pointer into :attr:`document`.

        Returns:
            The same pointer, mapped back into the Swagger 2.0 document when the spec was one.
        """
        return self._pointers.translate(pointer) if self._pointers else pointer

    def parameters(self, path: str, operation_pointer: str) -> List[DeclaredParameter]:
        """An operation's parameters, path-level ones merged in (cached).

        Args:
            path: The path template.
            operation_pointer: The operation's pointer.

        Returns:
            The parameters.
        """
        if operation_pointer not in self._parameters:
            self._parameters[operation_pointer] = merged_parameters(self.index, path, operation_pointer)
        return self._parameters[operation_pointer]

    def check(self, exchange: Mapping[str, Any], resolution: Resolution) -> RequestCheck:
        """Check one exchange's request against the operation it resolved to.

        Args:
            exchange: A normalized ``apiome.contract.exchange/v1`` exchange.
            resolution: Its resolution (SCT-2.1).

        Returns:
            The request check. An unresolved exchange, or one without a request, is unchecked.
        """
        if not resolution.resolved or resolution.operation is None:
            return RequestCheck(unchecked=[Unchecked("request", "/request", resolution.reason)])
        request = exchange.get("request")
        if not isinstance(request, Mapping):
            return RequestCheck(unchecked=[Unchecked("request", "", "the exchange has no request")])
        return _Run(self, request, resolution).run()


def check_request(document: Mapping[str, Any], exchange: Mapping[str, Any], resolution: Resolution) -> RequestCheck:
    """Check one request against a spec — a convenience for a single exchange.

    Args:
        document: The parsed OpenAPI 3.x or Swagger 2.0 document.
        exchange: A normalized exchange.
        resolution: Its resolution.

    Returns:
        The request check.
    """
    return RequestChecker(document).check(exchange, resolution)


class _Run:
    """The check of one request: the steps, in order, and what each one found."""

    def __init__(self, checker: RequestChecker, request: Mapping[str, Any], resolution: Resolution) -> None:
        """Bind a request to its operation.

        Args:
            checker: The spec's checker.
            request: The exchange's ``request``.
            resolution: Its (resolved) resolution.
        """
        assert resolution.operation is not None
        self.checker = checker
        self.schemas = checker.schemas
        self.index = checker.index
        self.request = request
        self.resolution = resolution
        self.ref = resolution.operation
        self.operation = _mapping(self.index.node_at(self.ref.pointer))
        self.parameters = checker.parameters(self.ref.path, self.ref.pointer)
        self.read = _read_request(request)
        self.findings: List[Finding] = []
        self.unchecked: List[Unchecked] = []
        self.checked: List[str] = []
        # Names that carry a credential (lower-cased headers; query and cookie names as written).
        self.secret_headers: Set[str] = set(_CREDENTIAL_HEADERS)
        self.secret_query: Set[str] = set()
        self.secret_cookies: Set[str] = set()

    # -----------------------------------------------------------------------------------------
    # Recording
    # -----------------------------------------------------------------------------------------

    def add(
        self,
        code: str,
        message: str,
        exchange_pointer: str,
        spec_pointer: str,
        *,
        expected: Any = None,
        actual: Any = None,
        keyword: Optional[str] = None,
    ) -> None:
        """Record a finding, its spec pointer mapped into the document the user wrote.

        Args:
            code: A registered rule code.
            message: One sentence.
            exchange_pointer: JSON Pointer into the exchange.
            spec_pointer: JSON Pointer into the checked document.
            expected: What the spec asked for.
            actual: What was sent (``None`` for a credential).
            keyword: The failing JSON Schema keyword.
        """
        self.findings.append(
            Finding.of(
                code,
                message,
                exchange_pointer=exchange_pointer,
                spec_pointer=self.checker.spec_pointer(spec_pointer),
                expected=expected,
                actual=actual,
                keyword=keyword,
            )
        )

    def skip(self, part: str, exchange_pointer: str, reason: str, spec_pointer: Optional[str] = None) -> None:
        """Record a part that could not be checked.

        Args:
            part: The part.
            exchange_pointer: JSON Pointer into the exchange.
            reason: Why.
            spec_pointer: JSON Pointer into the checked document, when relevant.
        """
        mapped = self.checker.spec_pointer(spec_pointer) if spec_pointer is not None else None
        self.unchecked.append(Unchecked(part, exchange_pointer, reason, mapped))

    def mark(self, part: str) -> None:
        """Note that a part was checked.

        Args:
            part: The part.
        """
        if part not in self.checked:
            self.checked.append(part)

    def run(self) -> RequestCheck:
        """Run every request check.

        Returns:
            The request check.
        """
        self._check_security()
        self._check_path()
        self._check_query()
        self._check_headers()
        self._check_cookies()
        self._check_body()
        return RequestCheck(
            findings=sort_findings(self.findings),
            unchecked=sorted(self.unchecked, key=lambda entry: (entry.exchange_pointer, entry.part, entry.reason)),
            checked=self.checked,
        )

    # -----------------------------------------------------------------------------------------
    # Validation of one value
    # -----------------------------------------------------------------------------------------

    def _types(self, pointer: Optional[str]) -> Optional[Set[str]]:
        """The JSON types the schema at a pointer admits.

        Args:
            pointer: JSON Pointer of a schema, or ``None``.

        Returns:
            The types, or ``None`` when the schema does not say.
        """
        if pointer is None:
            return None
        return schema_types(self.schemas.node(self.schemas.follow(pointer), normalized=True))

    def _property_types(self, site: str, name: str) -> Optional[Set[str]]:
        """The types of one property of an object schema.

        Args:
            site: The object schema's pointer.
            name: The property.

        Returns:
            The types, or ``None``.
        """
        found, _ = self.schemas.descend(site, [name])
        return self._types(found)

    def _coerce(self, value: Any, site: str, shape: str) -> Any:
        """Turn deserialized text into the JSON value its schema describes.

        Args:
            value: A string, a list of strings or a map of strings.
            site: The schema's pointer.
            shape: The serialization shape.

        Returns:
            The value with numbers and booleans read where the schema calls for them.
        """
        if shape == SHAPE_ARRAY and isinstance(value, list):
            item_types = self._types(f"{self.schemas.follow(site)}/items")
            return [text_readings(str(item), item_types)[0] for item in value]
        if shape == SHAPE_OBJECT and isinstance(value, dict):
            return {key: text_readings(str(item), self._property_types(site, key))[0] for key, item in value.items()}
        return value

    def _validate(self, site: str, readings: Sequence[Any]) -> Optional[List[Any]]:
        """Validate the readings of one value and keep the best.

        Args:
            site: The schema's pointer.
            readings: The JSON values the text may stand for, most specific first.

        Returns:
            The validator findings of the best reading (empty when one is valid), or ``None`` when
            the schema could not be evaluated.
        """
        best: Optional[List[Any]] = None
        for reading in readings:
            outcome = self.schemas.validate(REQUEST, site, reading)
            if outcome is None:
                return None
            findings, _ = outcome
            if best is None or len(findings) < len(best):
                best = findings
            if not findings:
                break
        return best or []

    def _check_value(
        self,
        parameter: DeclaredParameter,
        parsed: Parsed,
        *,
        code: str,
        label: str,
        part: str,
        exchange_pointer: str,
        secret: bool,
    ) -> None:
        """Validate one deserialized parameter value against its schema or content.

        Args:
            parameter: The declared parameter.
            parsed: Its deserialized value.
            code: The schema rule code (``request.query.schema``).
            label: How to name it (``query parameter 'limit'``).
            part: The exchange part.
            exchange_pointer: JSON Pointer into the exchange.
            secret: Whether the value is a credential (never rendered).
        """
        spec = parameter.pointer
        if parsed.problem is not None:
            self.skip(part, exchange_pointer, f"{label} was not checked: {parsed.problem}", spec)
            return
        content = parameter.node.get("content")
        if isinstance(content, dict) and content:
            media = sorted(str(key) for key in content)[0]
            site = f"{spec}/content/{_escape(media)}/schema"
            if not is_json_media_type(media):
                self.skip(part, exchange_pointer, f"{label} is '{media}', which is not read", spec)
                return
            try:
                readings: List[Any] = [json.loads(str(parsed.value))]
            except ValueError:
                self.skip(part, exchange_pointer, f"{label} is not valid JSON, so it was not checked", spec)
                return
        else:
            site = f"{spec}/schema"
            if not isinstance(parameter.node.get("schema"), dict):
                self.skip(part, exchange_pointer, f"{label} declares no schema", spec)
                return
            types = self._types(site)
            shape = _shape(types)
            readings = (
                text_readings(str(parsed.value), types)
                if shape == SHAPE_PRIMITIVE
                else [self._coerce(parsed.value, site, shape)]
            )
        found = self._validate(site, readings)
        if found is None:
            self.skip(part, exchange_pointer, f"the schema of {label} could not be evaluated", site)
            return
        for finding in found:
            detail = "" if secret else f": {finding.message}"
            self.add(
                code,
                f"{label} does not satisfy its schema ({finding.keyword}){detail}",
                exchange_pointer,
                self.schemas.locate(site, pointer_tokens(finding.schema_pointer)),
                expected=finding.expected,
                actual=None if secret else finding.actual,
                keyword=finding.keyword,
            )

    def _style(self, parameter: DeclaredParameter) -> Tuple[str, bool, str]:
        """A parameter's style, explode and shape.

        Args:
            parameter: The declared parameter.

        Returns:
            ``(style, explode, shape)``; a ``content`` parameter is a primitive.
        """
        style = str(parameter.node.get("style") or DEFAULT_STYLES.get(parameter.location, "simple"))
        explode = parameter.node.get("explode")
        explode = explode if isinstance(explode, bool) else default_explode(parameter.location, style)
        if isinstance(parameter.node.get("content"), dict):
            return style, explode, SHAPE_PRIMITIVE
        return style, explode, _shape(self._types(f"{parameter.pointer}/schema"))

    def _required_missing(self, parameter: DeclaredParameter, code: str, label: str, exchange_pointer: str) -> None:
        """Report a required parameter that is not there.

        Args:
            parameter: The declared parameter.
            code: The rule code.
            label: How to name it.
            exchange_pointer: Where it would be in the exchange.
        """
        if parameter.node.get("required") is True:
            self.add(
                code,
                f"the request leaves out {label}, which the operation requires",
                exchange_pointer,
                f"{parameter.pointer}/required",
                expected=parameter.name,
            )

    # -----------------------------------------------------------------------------------------
    # Security
    # -----------------------------------------------------------------------------------------

    def _check_security(self) -> None:
        """Check that a credential the operation's security requires is present."""
        if "security" in self.operation:
            requirements, spec = self.operation.get("security"), f"{self.ref.pointer}/security"
        else:
            requirements, spec = self.checker.document.get("security"), "/security"
        schemes = _mapping(_mapping(self.checker.document.get("components")).get("securitySchemes"))
        # Every carrier a scheme of the spec names is a credential, required here or not.
        for scheme in schemes.values():
            scheme = _mapping(self.index.resolve_reference(scheme)[0])
            if scheme.get("type") == "apiKey" and isinstance(scheme.get("name"), str):
                where = scheme.get("in")
                if where == "header":
                    self.secret_headers.add(scheme["name"].lower())
                elif where == "query":
                    self.secret_query.add(scheme["name"])
                elif where == "cookie":
                    self.secret_cookies.add(scheme["name"])
        if not isinstance(requirements, list) or not requirements:
            return
        alternatives: List[str] = []
        observable = True
        for requirement in requirements:
            if not isinstance(requirement, dict):
                continue
            if not requirement:
                self.mark("security")
                return  # An empty requirement makes security optional.
            states = [self._present(name, schemes) for name in sorted(requirement)]
            if all(state is True for state in states):
                self.mark("security")
                return
            if any(state is None for state in states):
                observable = False
            alternatives.append(" and ".join(self._describe_scheme(name, schemes) for name in sorted(requirement)))
        if not alternatives:
            return
        if not observable:
            self.skip(
                "security",
                "/request/headers",
                "a security scheme of this operation cannot be seen in a recorded request (mutual TLS, or "
                "a scheme the spec does not define)",
                spec,
            )
            return
        self.mark("security")
        self.add(
            "request.security.missing",
            "the request carries none of the credentials the operation requires: " + "; or ".join(alternatives),
            "/request/headers",
            spec,
            expected=alternatives,
        )

    def _present(self, name: str, schemes: Mapping[str, Any]) -> Optional[bool]:
        """Whether a scheme's credential is present (its value is never read).

        Args:
            name: The scheme name.
            schemes: ``components.securitySchemes``.

        Returns:
            True or False, or ``None`` when a recorded request cannot show it.
        """
        scheme = _mapping(self.index.resolve_reference(schemes.get(name))[0])
        kind = scheme.get("type")
        if kind == "apiKey":
            carrier = str(scheme.get("name", ""))
            where = scheme.get("in")
            if where == "header":
                return carrier.lower() in self.read.headers
            if where == "query":
                return any(pair.name == carrier for pair in self.read.pairs)
            if where == "cookie":
                return carrier in self.read.cookies
            return None
        if kind in ("http", "oauth2", "openIdConnect"):
            wanted = str(scheme.get("scheme", "bearer")).lower() if kind == "http" else "bearer"
            header = self.read.header("authorization")
            if header is None:
                return False
            # Only the scheme word is compared; the credential after it is never read.
            return header[2].split(" ", 1)[0].lower() == wanted
        return None

    def _describe_scheme(self, name: str, schemes: Mapping[str, Any]) -> str:
        """Say where a scheme's credential goes.

        Args:
            name: The scheme name.
            schemes: ``components.securitySchemes``.

        Returns:
            ``bearerAuth (Authorization: Bearer …)`` and the like.
        """
        scheme = _mapping(self.index.resolve_reference(schemes.get(name))[0])
        kind = scheme.get("type")
        if kind == "apiKey":
            return f"{name} ({scheme.get('in')} '{scheme.get('name')}')"
        if kind == "http":
            return f"{name} (Authorization: {str(scheme.get('scheme', 'bearer')).capitalize()} …)"
        if kind in ("oauth2", "openIdConnect"):
            return f"{name} (Authorization: Bearer …)"
        return name

    # -----------------------------------------------------------------------------------------
    # Parameters
    # -----------------------------------------------------------------------------------------

    def _parameters_pointer(self) -> str:
        """Where an undeclared parameter would have to be declared.

        Returns:
            The operation's ``parameters`` list when it has one, else the operation.
        """
        if isinstance(self.operation.get("parameters"), list):
            return f"{self.ref.pointer}/parameters"
        return self.ref.pointer

    def _declared(self, location: str) -> List[DeclaredParameter]:
        """The declared parameters of one location.

        Args:
            location: ``path``, ``query``, ``header`` or ``cookie``.

        Returns:
            The parameters, sorted by name.
        """
        return [parameter for parameter in self.parameters if parameter.location == location]

    def _check_path(self) -> None:
        """Validate each path parameter the resolution bound."""
        values = self.resolution.path_parameters
        for parameter in self._declared("path"):
            if parameter.name not in values:
                continue
            self.mark("path")
            style, explode, shape = self._style(parameter)
            parsed = deserialize_path(values[parameter.name], parameter.name, style, explode, shape)
            self._check_value(
                parameter,
                parsed,
                code="request.path.schema",
                label=f"path parameter '{parameter.name}'",
                part="path",
                exchange_pointer=self.read.target_pointer,
                secret=False,
            )

    def _check_query(self) -> None:
        """Check the query: declared parameters, reserved characters, undeclared names."""
        if "url" not in self.request and "path" not in self.request:
            return  # No request line was recorded: there is no query to read.
        self.mark("query")
        pairs = self.read.pairs
        consumed: Set[str] = set(self.secret_query)
        open_object = False
        for parameter in self._declared("query"):
            style, explode, shape = self._style(parameter)
            properties: Optional[Set[str]] = None
            if shape == SHAPE_OBJECT and explode and style == "form":
                properties = self.schemas.declared_properties(self.schemas.follow(f"{parameter.pointer}/schema"))
                open_object = open_object or properties is None
            result = deserialize_query(pairs, parameter.name, style, explode, shape, properties)
            consumed |= result.consumed
            label = f"query parameter '{parameter.name}'"
            own = [pair for pair in pairs if pair.name in result.consumed]
            pointer = self.read.pair_pointer(own[0]) if own else self.read.query_pointer
            if not result.parsed:
                self._required_missing(parameter, "request.query.required", label, self.read.query_pointer)
                continue
            secret = parameter.name in self.secret_query
            for parsed in result.parsed:
                self._check_value(
                    parameter,
                    parsed,
                    code="request.query.schema",
                    label=label,
                    part="query",
                    exchange_pointer=pointer,
                    secret=secret,
                )
            if parameter.node.get("allowReserved") is not True and "url" in self.request:
                for raw in result.raws:
                    found = unencoded_reserved(raw, style, explode)
                    if found:
                        self.add(
                            "request.query.reserved",
                            f"{label} carries {', '.join(repr(char) for char in found)} unencoded; percent-encode "
                            "it, or set allowReserved on the parameter",
                            pointer,
                            parameter.pointer,
                            expected="percent-encoded reserved characters",
                            actual=None if secret else raw,
                        )
                        break
        if open_object:
            return  # An open, exploded object parameter takes every other name.
        for pair in pairs:
            if pair.name in consumed:
                continue
            consumed.add(pair.name)
            self.add(
                "request.query.undeclared",
                f"the request sends query parameter '{pair.name}', which the operation does not declare",
                self.read.pair_pointer(pair),
                self._parameters_pointer(),
                actual=pair.name,
            )

    def _check_headers(self) -> None:
        """Check the headers: declared parameters, undeclared names."""
        self.mark("header")
        declared = {
            parameter.name.lower(): parameter
            for parameter in self._declared("header")
            if parameter.name.lower() not in _IGNORED_HEADER_PARAMETERS
        }
        for lowered in sorted(declared):
            parameter = declared[lowered]
            label = f"header '{parameter.name}'"
            header = self.read.header(lowered)
            if header is None:
                self._required_missing(parameter, "request.header.required", label, "/request/headers")
                continue
            position, _, value = header
            _, explode, shape = self._style(parameter)
            self._check_value(
                parameter,
                deserialize_header(value, explode, shape),
                code="request.header.schema",
                label=label,
                part="header",
                exchange_pointer=f"/request/headers/{position}",
                secret=lowered in self.secret_headers,
            )
        known = set(declared) | UNDECLARED_REQUEST_HEADERS | _TRANSPORT_HEADERS | self.secret_headers
        for lowered in sorted(self.read.headers):
            if lowered in known or lowered.startswith("sec-"):
                continue
            position, written, _ = self.read.headers[lowered][0]
            self.add(
                "request.header.undeclared",
                f"the request sends header '{written}', which the operation does not declare",
                f"/request/headers/{position}",
                self._parameters_pointer(),
                actual=written,
            )

    def _check_cookies(self) -> None:
        """Check the declared cookies."""
        declared = self._declared("cookie")
        if not declared:
            return
        self.mark("cookie")
        cookie_header = self.read.header("cookie")
        where = f"/request/headers/{cookie_header[0]}" if cookie_header else "/request/headers"
        for parameter in declared:
            label = f"cookie '{parameter.name}'"
            found = self.read.cookies.get(parameter.name)
            if not found:
                self._required_missing(parameter, "request.cookie.required", label, where)
                continue
            _, explode, shape = self._style(parameter)
            self._check_value(
                parameter,
                deserialize_cookie([value for value, _ in found], explode, shape),
                code="request.cookie.schema",
                label=label,
                part="cookie",
                exchange_pointer=f"/request/headers/{found[0][1]}",
                secret=parameter.name in self.secret_cookies,
            )

    # -----------------------------------------------------------------------------------------
    # Body
    # -----------------------------------------------------------------------------------------

    def _check_body(self) -> None:
        """Check the body: required-ness, media type, then the body itself."""
        body = _mapping(self.request.get("body"))
        present = bool(body) and not ("text" in body and body["text"] == "")
        declared, target = self.index.resolve_reference(self.operation.get("requestBody"))
        declared = _mapping(declared)
        anchor = target or f"{self.ref.pointer}/requestBody"
        if not present:
            if declared:
                self.mark("body")
            if declared.get("required") is True:
                self.add(
                    "request.body.required",
                    "the request has no body, but the operation requires one",
                    "/request",
                    f"{anchor}/required",
                    expected="a request body",
                )
            return
        self.mark("body")
        if not declared:
            self.add(
                "request.body.undeclared",
                "the request sends a body, but the operation declares no request body",
                "/request/body",
                self.ref.pointer,
            )
            return
        content = _mapping(declared.get("content"))
        if not content:
            self.skip("body", "/request/body", "the operation's request body declares no content", anchor)
            return
        header = self.read.header("content-type")
        full_type = header[2] if header else body.get("contentType")
        stated = media_type(full_type if isinstance(full_type, str) else None)
        if stated is None:
            self.add(
                "request.content-type.missing",
                "the request sends a body without a Content-Type",
                "/request/headers",
                f"{anchor}/content",
                expected=sorted(content),
            )
            if "json" not in body and len(content) != 1:
                self.skip("body", "/request/body", "without a Content-Type, the body's media type is unknown")
                return
        key = pick_media(content, stated)
        if key is None:
            self.add(
                "request.content-type.undeclared",
                f"the request's Content-Type '{stated}' is not one the operation declares",
                f"/request/headers/{header[0]}" if header else "/request/body/contentType",
                f"{anchor}/content",
                expected=sorted(content),
                actual=stated,
            )
            return
        media_anchor = f"{anchor}/content/{_escape(key)}"
        site = f"{media_anchor}/schema"
        if not isinstance(_mapping(content.get(key)).get("schema"), dict):
            self.skip("body", "/request/body", f"the operation declares no schema for '{key}'", media_anchor)
            return
        effective = stated or media_type(key) or ""
        if is_json_media_type(effective) or (stated is None and "json" in body):
            self._check_json_body(body, site)
        elif effective == _FORM:
            self._check_form_body(body, site, media_anchor)
        elif effective == _MULTIPART:
            self._check_multipart_body(body, site, media_anchor, str(full_type or ""))
        else:
            self.skip("body", "/request/body", f"'{effective}' bodies are not validated against a schema yet", site)

    def _check_json_body(self, body: Mapping[str, Any], site: str) -> None:
        """Validate a JSON body.

        Args:
            body: The exchange body.
            site: The body schema's pointer.
        """
        if "json" in body:
            value, form = body["json"], "json"
        else:
            text = _body_text(body)
            try:
                value = json.loads(text) if text is not None else None
            except ValueError:
                text = None
            if text is None:
                self.skip("body", "/request/body", "the body is not valid JSON, so it was not checked", site)
                return
            form = "text" if "text" in body else "base64"
        self._validate_body(value, site, f"/request/body/{form}", pointer_inside=form == "json")

    def _check_form_body(self, body: Mapping[str, Any], site: str, media_anchor: str) -> None:
        """Validate an ``application/x-www-form-urlencoded`` body field by field.

        Args:
            body: The exchange body.
            site: The body schema's pointer.
            media_anchor: The media type object's pointer (``encoding`` lives there).
        """
        text = _body_text(body)
        if text is None:
            self.skip("body", "/request/body", "the form body is not text, so it was not checked", site)
            return
        where = f"/request/body/{'text' if 'text' in body else 'base64'}"
        pairs = split_query_string(text.replace("+", "%20"))
        encoding = _mapping(self.index.node_at(f"{media_anchor}/encoding"))
        value: Dict[str, Any] = {}
        for name in sorted({pair.name for pair in pairs}):
            field_site, _ = self.schemas.descend(site, [name])
            types = self._types(field_site)
            shape = _shape(types)
            rule = _mapping(encoding.get(name))
            style = str(rule.get("style") or "form")
            explode = rule.get("explode") if isinstance(rule.get("explode"), bool) else style == "form"
            result = deserialize_query(pairs, name, style, explode, shape, None)
            parsed = result.parsed[0] if result.parsed else Parsed(value="")
            if parsed.problem is not None:
                self.skip("body", where, f"form field '{name}' was not checked: {parsed.problem}")
                continue
            if shape == SHAPE_PRIMITIVE:
                value[name] = text_readings(str(parsed.value), types)[0]
            elif field_site is not None:
                value[name] = self._coerce(parsed.value, field_site, shape)
            else:
                value[name] = parsed.value
        self._validate_body(value, site, where, pointer_inside=False)

    def _check_multipart_body(self, body: Mapping[str, Any], site: str, media_anchor: str, content_type: str) -> None:
        """Validate a ``multipart/form-data`` body part by part, with ``encoding``.

        Args:
            body: The exchange body.
            site: The body schema's pointer.
            media_anchor: The media type object's pointer.
            content_type: The request's full ``Content-Type`` (with the boundary).
        """
        form = "base64" if "base64" in body else "text"
        where = f"/request/body/{form}"
        if "json" in body:
            self.skip("body", "/request/body", "a multipart body recorded as JSON cannot be read", site)
            return
        parts = _multipart_parts(_body_bytes(body), content_type)
        if parts is None:
            self.skip("body", where, "the multipart body could not be read (no boundary, or no named part)", site)
            return
        encoding = _mapping(self.index.node_at(f"{media_anchor}/encoding"))
        grouped: Dict[str, List[_Part]] = {}
        for part in parts:
            grouped.setdefault(part.name, []).append(part)
        value: Dict[str, Any] = {}
        for name in sorted(grouped):
            field_site, _ = self.schemas.descend(site, [name])
            types = self._types(field_site)
            allowed = _mapping(encoding.get(name)).get("contentType")
            readings = []
            for part in grouped[name]:
                if isinstance(allowed, str) and part.content_type:
                    stated = media_type(part.content_type) or ""
                    if not any(range_matches(item.strip(), stated) for item in allowed.split(",")):
                        self.add(
                            "request.body.encoding",
                            f"part '{name}' is '{stated}', which its encoding does not allow",
                            where,
                            f"{media_anchor}/encoding/{_escape(name)}/contentType",
                            expected=allowed,
                            actual=stated,
                        )
                readings.append(self._part_value(part, types, field_site))
            if types and "array" in types:
                value[name] = readings
            else:
                value[name] = readings[0]
        self._validate_body(value, site, where, pointer_inside=False)

    def _part_value(self, part: _Part, types: Optional[Set[str]], field_site: Optional[str]) -> Any:
        """The JSON value one multipart part stands for.

        Args:
            part: The part.
            types: The field schema's types.
            field_site: The field schema's pointer.

        Returns:
            Parsed JSON for a JSON part; for a file or binary part a string (its content is not
            the schema's business beyond being a string); else the text read by the schema's types.
        """
        if is_json_media_type(part.content_type):
            try:
                return json.loads(part.payload.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return part.payload.decode("utf-8", "replace")
        try:
            text = part.payload.decode("utf-8")
        except UnicodeDecodeError:
            return f"<{len(part.payload)} bytes>"
        if part.filename is not None:
            return text
        item_types = types
        if types and "array" in types and field_site is not None:
            item_types = self._types(f"{self.schemas.follow(field_site)}/items")
        return text_readings(text, item_types)[0]

    def _validate_body(self, value: Any, site: str, where: str, *, pointer_inside: bool) -> None:
        """Validate a body value and refuse ``readOnly`` properties.

        Args:
            value: The body as a JSON value.
            site: The body schema's pointer.
            where: JSON Pointer of the body in the exchange.
            pointer_inside: Whether ``where`` can be extended with the instance pointer (a JSON
                body); for a form body the field path goes in the message instead.
        """
        read_only = self._read_only(site, value)
        outcome = self.schemas.validate(REQUEST, site, value)
        if outcome is None:
            self.skip("body", where, "the body's schema could not be evaluated", site)
        else:
            for finding in outcome[0]:
                self._body_finding(finding, value, site, where, pointer_inside, read_only)
        for pointer, spec in read_only:
            self.add(
                "request.body.read-only",
                f"the request body sends '{pointer_tokens(pointer)[-1]}' at {pointer}, which the schema marks "
                "readOnly",
                f"{where}{pointer}" if pointer_inside else where,
                f"{spec}/readOnly",
                expected="not sent in a request",
            )

    def _body_finding(
        self,
        finding: Any,
        value: Any,
        site: str,
        where: str,
        pointer_inside: bool,
        read_only: Sequence[Tuple[str, str]],
    ) -> None:
        """Record one validator finding of a body.

        Args:
            finding: The validator finding.
            value: The body.
            site: The body schema's pointer.
            where: JSON Pointer of the body in the exchange.
            pointer_inside: Whether ``where`` can be extended with the instance pointer.
            read_only: The ``readOnly`` properties of the schema the body reaches.
        """
        spec = self.schemas.locate(site, pointer_tokens(finding.schema_pointer))
        at = f" at {finding.pointer}" if finding.pointer else ""
        exchange_pointer = f"{where}{finding.pointer}" if pointer_inside else where
        if finding.keyword == "required":
            container = value_at(value, pointer_tokens(finding.pointer))
            required = self.schemas.node(spec)
            missing = [
                str(name)
                for name in (required if isinstance(required, list) else [])
                if not isinstance(container, dict) or name not in container
            ]
            # OpenAPI: a required readOnly property is required in responses only.
            owner = spec.rsplit("/", 1)[0]
            missing = [name for name in missing if not self._declares_read_only(owner, name)]
            if not missing:
                return
            names = ", ".join(f"'{name}'" for name in missing)
            self.add(
                "request.body.schema",
                f"the request body{at} leaves out {names}, which the schema requires",
                exchange_pointer,
                spec,
                expected=missing,
                keyword="required",
            )
            return
        self.add(
            "request.body.schema",
            f"the request body{at} does not satisfy its schema ({finding.keyword}): {finding.message}",
            exchange_pointer,
            spec,
            expected=finding.expected,
            actual=finding.actual,
            keyword=finding.keyword,
        )

    # -----------------------------------------------------------------------------------------
    # readOnly
    # -----------------------------------------------------------------------------------------

    def _is_read_only(self, pointer: str) -> bool:
        """Whether a property schema is ``readOnly`` (on the node itself or where its ``$ref`` goes).

        Args:
            pointer: The property schema's pointer.

        Returns:
            True when ``readOnly: true`` is written there.
        """
        for candidate in (pointer, self.schemas.follow(pointer)):
            node = self.schemas.node(candidate)
            if isinstance(node, dict) and node.get("readOnly") is True:
                return True
        return False

    def _property_sites(self, pointer: str, name: str, depth: int = 0) -> List[str]:
        """Every schema an object schema gives one property, through ``$ref`` and ``allOf``.

        Args:
            pointer: The object schema's pointer.
            name: The property.
            depth: How deep in ``allOf`` the search is.

        Returns:
            The property schemas' pointers.
        """
        current = self.schemas.follow(pointer)
        node = self.schemas.node(current)
        if not isinstance(node, dict) or depth > 8:
            return []
        found: List[str] = []
        properties = node.get("properties")
        if isinstance(properties, dict) and name in properties:
            found.append(f"{current}/properties/{_escape(name)}")
        for key in ("allOf", "anyOf", "oneOf"):
            branches = node.get(key)
            if isinstance(branches, list):
                for position in range(len(branches)):
                    found.extend(self._property_sites(f"{current}/{key}/{position}", name, depth + 1))
        return found

    def _declares_read_only(self, owner: str, name: str) -> bool:
        """Whether an object schema declares a property ``readOnly``.

        Args:
            owner: The object schema's pointer.
            name: The property.

        Returns:
            True when any schema it gives the property is ``readOnly``.
        """
        return any(self._is_read_only(site) for site in self._property_sites(owner, name))

    def _read_only(self, site: str, value: Any) -> List[Tuple[str, str]]:
        """The ``readOnly`` properties a request body sends.

        Args:
            site: The body schema's pointer.
            value: The body.

        Returns:
            ``(instance pointer, property schema pointer)`` pairs, in document order.
        """
        hits: List[Tuple[str, str]] = []
        budget = [_MAX_READ_ONLY_NODES]

        def walk(schema: str, instance: Any, at: str) -> None:
            """Visit one value and its schema."""
            budget[0] -= 1
            if budget[0] < 0:
                return
            if isinstance(instance, dict):
                for key in sorted(instance):
                    sites = self._property_sites(schema, str(key))
                    pointer = f"{at}/{_escape(key)}"
                    marked = [candidate for candidate in sites if self._is_read_only(candidate)]
                    if marked:
                        hits.append((pointer, marked[0]))
                        continue
                    for candidate in sites[:1]:
                        walk(candidate, instance[key], pointer)
            elif isinstance(instance, list):
                node = self.schemas.node(self.schemas.follow(schema))
                if isinstance(node, dict) and isinstance(node.get("items"), dict):
                    items = f"{self.schemas.follow(schema)}/items"
                    for position, item in enumerate(instance):
                        walk(items, item, f"{at}/{position}")

        walk(site, value, "")
        return hits
