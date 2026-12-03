"""Candidate cases from what a team already has — SCT-3.6 (#7390). Pure.

Writing exchanges by hand is the barrier to a first contract, and the data usually exists already.
This module turns four sources into **candidate cases** and reviews them; it stores nothing:

==========  =====================================================  ================================
Source      What is read                                           Builder
==========  =====================================================  ================================
examples    The bound version's request, parameter and response    :func:`candidates_from_examples`
            examples (found by the IXH-5.4 site walker)
har         A HAR capture, one entry at a time                     :func:`candidates_from_har`
capture     A mock capture session of one consumer (PFX-9.1):      :func:`candidates_from_capture`
            its real calls and the mock's answers
tryit       The request and response of a Try-it or mock           :func:`candidates_from_tryit`
            try-out call (exchange JSON)
==========  =====================================================  ================================

**One case per operation and status.** A recording repeats itself: a page load calls the same
operation dozens of times. ``har`` and ``capture`` keep the first call of each operation + status
pair and count the rest as ``duplicate`` (the kept candidate says how many calls it stands for).
A call that lands on no operation of the bound version is not a candidate (``no-operation``): a
browser capture is mostly fonts, scripts and other hosts.

**A clear count of what was skipped.** At most :data:`MAX_CANDIDATES` candidates are returned (a
contract holds that many cases). Everything a builder read and did not keep is counted by reason
(:data:`SKIP_REASONS`), so a 50 MB capture answers "4,812 entries read, 37 kept, 4,100 on no
operation, 675 duplicates" instead of a silent cut.

**Examples pass by construction.** ``examples`` writes one case per operation × response example:
the request is built from the operation's parameter examples and its request-body example, the
response from the response example. What a valid request needs and the spec gives no example for
— a required parameter, a required body, the credential a security requirement asks for — is
filled with a value built from its schema (:func:`app.pact_generate_scenarios.example_value`) or
the SCT-3.7 credential placeholder, and listed in the candidate's ``origin.synthesized``. Saved,
the cases then guard against regressions: a later version that no longer accepts what it once
documented fails them.

**Field usage** (PFX-9.8). When the capture session has field-usage reports, the cases are read
as a *consumer* reads them (:data:`app.contract_check_response.CONSUMER`) and each stored response
is trimmed to the fields the consumer read: a read path keeps its field and everything under it.

:func:`review_candidates` then redacts every candidate (SCT-3.7 applies first), resolves and checks
it against the bound version, and returns it with its resolution and verdict — the review a person
reads before saving anything with ``POST …/cases``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Tuple, Union
from urllib.parse import quote, urlencode

from .contract_check_policy import CheckPolicy
from .contract_check_resolve import OperationIndex, resolve_exchange
from .contract_check_response import CONSUMER, PROVIDER
from .contract_check_service import CheckSpec, check_exchanges
from .contract_check_swagger import is_swagger2, upgrade_for_check
from .contract_exchange import is_json_media_type, make_body, parse_exchange_json
from .contract_exchange_har import HarFilters, iter_har_entries
from .contract_model import MAX_CASES, ContractInvalidError, Redactor, StoredCase, prepare_case
from .contract_redaction import BASIC_PLACEHOLDER, COOKIE_PLACEHOLDER, CREDENTIAL_PLACEHOLDER, TOKEN_PLACEHOLDER
from .contract_suite_examples import (
    HTTP_METHODS,
    SITE_PARAMETER,
    SITE_REQUEST_BODY,
    SITE_RESPONSE,
    DeclaredExample,
    harvest_declared_examples,
)
from .pact_field_usage import http_operation_key, read_steps
from .pact_generate_scenarios import example_value
from .pact_generate_spec import SpecView

__all__ = [
    "MAX_CANDIDATES",
    "REVIEW_FORMAT",
    "SKIP_REASONS",
    "SOURCES",
    "Candidate",
    "Harvest",
    "candidates_from_capture",
    "candidates_from_examples",
    "candidates_from_har",
    "candidates_from_tryit",
    "keep_read_fields",
    "review_candidates",
]

#: Every source ``POST …/cases/from`` reads.
SOURCES = ("examples", "har", "capture", "tryit")

#: The review's ``format`` value; a later, incompatible shape gets a new one.
REVIEW_FORMAT = "apiome.contract.cases-from/v1"

#: The most candidates one review returns: what a contract can hold.
MAX_CANDIDATES = MAX_CASES

#: Why something a builder read is not a candidate, by code (the order a review lists them in).
SKIP_REASONS: Dict[str, str] = {
    "filtered": "Left out by the URL, method or status filters.",
    "unreadable": "Not a readable http(s) request (a data: URL, a blocked request, a malformed entry).",
    "too-large": "A body over 2 MiB.",
    "protocol": "Not an HTTP call (GraphQL, gRPC or an event message); a case is an HTTP exchange.",
    "chaos": "Answered by chaos mode, so not something the spec promises.",
    "rejected": "The mock refused the request itself, so the request does not satisfy the spec.",
    "off-spec": "Nothing in the mocked spec matched the call.",
    "no-operation": "Lands on no operation of the bound version.",
    "duplicate": "Another call of the same operation and status is already a candidate.",
    "no-status": "A response example under `default` or a status range (2XX) names no status to record.",
    "unsupported-media": "An example whose media type cannot be written as a body (not JSON, not text).",
    "unstorable": "Could not be stored as a case (see the notes).",
    "registry-type": "The suite is on a type of the registry. A contract checks the schemas of its project's versions.",
    "other-artifact": "The suite is on a Catalog item or another project, not on this contract's project.",
    "no-schema": "The suite names no schema that the contract's version has. Choose the schema and read it again.",
    "xml": "An XML payload. A schema case holds JSON.",
    "over-limit": f"Past the {MAX_CANDIDATES} candidates one review returns.",
}

#: Capture origins that are never a case (see :data:`SKIP_REASONS`).
_EXCLUDED_ORIGINS = frozenset({"chaos", "rejected", "off-spec"})

#: Request headers OpenAPI says a ``header`` parameter never describes.
_RESERVED_HEADERS = frozenset({"accept", "content-type", "authorization"})

#: How ``origin.synthesized`` names the credential a security requirement asks for.
_CREDENTIAL_PART = "a placeholder credential"

#: Most "lands on no operation" targets named in the notes.
_MAX_SAMPLES = 5

Json = Dict[str, Any]
Steps = Tuple[Optional[str], ...]


@dataclass
class Candidate:
    """One case a source proposes, before redaction and checking.

    Attributes:
        exchange: The SCT-1.3 exchange (``name``, ``operation``, ``expect``, ``request``,
            ``response``).
        origin: Where it came from: ``{"kind": "example" | "har" | "capture" | "tryit", …}`` with
            the example pointers, the HAR entry index or the capture call id.
        calls: How many calls of the source it stands for (duplicates collapsed into it).
    """

    exchange: Json
    origin: Json
    calls: int = 1


@dataclass
class Harvest:
    """What one source gave.

    Attributes:
        source: One of :data:`SOURCES`.
        candidates: The proposed cases, in source order (at most :data:`MAX_CANDIDATES`).
        read: How many things were looked at: examples, HAR entries, captured calls or exchanges.
        skipped: Reason code (:data:`SKIP_REASONS`) → how many were not kept.
        notes: Sentences a reviewer should read (what was filled in, what landed nowhere).
        mode: ``consumer`` when field usage switched the reading; ``None`` to use the contract's.
        trimmed: How many response bodies were trimmed to the fields read.
    """

    source: str
    candidates: List[Candidate] = field(default_factory=list)
    read: int = 0
    skipped: Dict[str, int] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)
    mode: Optional[str] = None
    trimmed: int = 0

    def skip(self, reason: str, count: int = 1) -> None:
        """Count something read and not kept.

        Args:
            reason: A :data:`SKIP_REASONS` code.
            count: How many.
        """
        if count > 0:
            self.skipped[reason] = self.skipped.get(reason, 0) + count

    def offer(self, candidate: Candidate) -> bool:
        """Keep a candidate, or count it ``over-limit`` once the review is full.

        Args:
            candidate: The proposed case.

        Returns:
            Whether it was kept.
        """
        if len(self.candidates) >= MAX_CANDIDATES:
            self.skip("over-limit")
            return False
        self.candidates.append(candidate)
        return True


# =============================================================================================
# Shared helpers
# =============================================================================================


def _mapping(value: Any) -> Mapping[str, Any]:
    """``value`` when it is a mapping, else an empty one."""
    return value if isinstance(value, Mapping) else {}


def _tokens(pointer: str) -> List[str]:
    """The reference tokens of an RFC 6901 pointer."""
    return [token.replace("~1", "/").replace("~0", "~") for token in pointer.split("/")[1:]]


def _wire(value: Any) -> str:
    """A parameter value as it is written in a URL or header."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return ",".join(_wire(item) for item in value)
    if isinstance(value, Mapping):
        return ",".join(f"{key},{_wire(item)}" for key, item in value.items())
    return "" if value is None else str(value)


def _body(media: Optional[str], value: Any) -> Optional[Json]:
    """An example or stored value as an exchange body, or ``None`` when it cannot be written.

    Args:
        media: The media type it was declared or recorded under (``None`` when unknown).
        value: The value: a JSON value, or text.

    Returns:
        ``{"contentType", "json"}`` for a JSON media type (or an unknown one holding a structured
        value), ``{"contentType", "text"}`` for text, a URL-encoded form for an object under
        ``application/x-www-form-urlencoded``; ``None`` for a structured value under any other
        media type.
    """
    kind = (media or "").split(";", 1)[0].strip().lower()
    wildcard = not kind or "*" in kind
    if is_json_media_type(kind) or (wildcard and not isinstance(value, str)):
        return {"contentType": "application/json" if wildcard else str(media), "json": value}
    if isinstance(value, str):
        return {"contentType": "text/plain" if wildcard else str(media), "text": value}
    if kind == "application/x-www-form-urlencoded" and isinstance(value, Mapping):
        pairs = [(str(key), _wire(item)) for key, item in value.items()]
        return {"contentType": str(media), "text": urlencode(pairs)}
    return None


def _status_label(exchange: Mapping[str, Any]) -> str:
    """The response status of an exchange as text (``no response`` without one)."""
    status = _mapping(exchange.get("response")).get("status")
    return str(status) if status is not None else "no response"


def _note_unresolved(harvest: Harvest, samples: List[str]) -> None:
    """Name a few of the calls that landed on no operation."""
    count = harvest.skipped.get("no-operation", 0)
    if not count:
        return
    shown = ", ".join(samples[:_MAX_SAMPLES])
    more = f" and {count - len(samples[:_MAX_SAMPLES]):,} more" if count > len(samples[:_MAX_SAMPLES]) else ""
    harvest.notes.append(f"{count:,} calls land on no operation of the bound version: {shown}{more}.")


# =============================================================================================
# examples
# =============================================================================================


@dataclass(frozen=True)
class _BodyExample:
    """One whole-body example: where it was declared, under which name, and its value."""

    media: str
    name: Optional[str]
    value: Any
    pointer: Optional[str]


def _is_whole(tail: Sequence[str]) -> bool:
    """Whether pointer tokens after a carrier name the carrier's whole example.

    ``example``, ``examples/{name}/value``, ``schema/example`` and ``schema/examples/{i}`` do; an
    example nested in a property of the schema (``schema/properties/id/example``) is a fragment.
    """
    tail = list(tail)
    if tail in (["example"], ["schema", "example"]):
        return True
    if len(tail) == 3 and tail[0] == "examples" and tail[2] == "value":
        return True
    return len(tail) == 3 and tail[:2] == ["schema", "examples"]


def _carrier_tail(tokens: Sequence[str], marker: str, skip: int) -> Optional[List[str]]:
    """The pointer tokens after ``marker`` and the ``skip`` tokens that follow it."""
    if marker not in tokens:
        return None
    start = list(tokens).index(marker) + 1 + skip
    return list(tokens[start:])


class _Declared:
    """The spec's whole examples, indexed by where a request or response carries them."""

    def __init__(self, examples: Iterable[DeclaredExample]) -> None:
        self.parameters: Dict[Tuple[str, Optional[str], str, str], Any] = {}
        self.requests: Dict[Tuple[str, str], List[_BodyExample]] = {}
        self.responses: Dict[Tuple[str, str, str], List[_BodyExample]] = {}
        self.fragments = 0
        for example in examples:
            tokens = _tokens(example.pointer)
            if example.site == SITE_PARAMETER:
                tail = _carrier_tail(tokens, "parameters", 1)
                key = (
                    example.http_path,
                    example.http_method,
                    str(example.parameter_location),
                    str(example.parameter_name),
                )
                if tail is not None and _is_whole(tail):
                    self.parameters.setdefault(key, example.value)
                else:
                    self.fragments += 1
                continue
            tail = _carrier_tail(tokens, "content", 1)
            if tail is None or not _is_whole(tail) or not example.media_type or not example.http_method:
                self.fragments += 1
                continue
            body = _BodyExample(example.media_type, example.name, example.value, example.pointer)
            if example.site == SITE_REQUEST_BODY:
                self.requests.setdefault((example.http_path, example.http_method), []).append(body)
            elif example.site == SITE_RESPONSE:
                key3 = (example.http_path, example.http_method, str(example.status_code))
                self.responses.setdefault(key3, []).append(body)

    def parameter(self, path: str, method: str, location: str, name: str) -> Tuple[bool, Any]:
        """A parameter's example: the operation's own, else its path item's.

        Returns:
            ``(found, value)``.
        """
        for scope in (method, None):
            key = (path, scope, location, name)
            if key in self.parameters:
                return True, self.parameters[key]
        return False, None


def _schema_example(spec: SpecView, schema: Any) -> Tuple[bool, Any]:
    """A schema's own example (through ``$ref`` and ``allOf``), never one built from its parts."""
    node = spec.schema_at(schema, []) if schema is not None else None
    if not node:
        return False, None
    if "example" in node:
        return True, node["example"]
    examples = node.get("examples")
    if isinstance(examples, list) and examples:
        return True, examples[0]
    return False, None


def _content_examples(spec: SpecView, content: Any, declared: Sequence[_BodyExample]) -> List[_BodyExample]:
    """The whole examples of one ``content`` map: the declared ones, else each schema's own."""
    found = list(declared)
    covered = {example.media for example in found}
    for media, raw in _mapping(content).items():
        if media in covered:
            continue
        media_object = _mapping(spec.resolve(raw))
        # The walker pairs an example with its schema; a media type without one is read here.
        if "example" in media_object:
            found.append(_BodyExample(str(media), None, media_object["example"], None))
            continue
        named = [
            _BodyExample(str(media), str(name), _mapping(spec.resolve(example))["value"], None)
            for name, example in sorted(_mapping(media_object.get("examples")).items())
            if "value" in _mapping(spec.resolve(example))
        ]
        if named:
            found.extend(named)
            continue
        ok, value = _schema_example(spec, media_object.get("schema"))
        if ok:
            found.append(_BodyExample(str(media), None, value, None))
    return found


def _built(spec: SpecView, schema: Any, *, skip: str) -> Any:
    """A value built from a schema, for something a valid request needs and no example gives."""
    found, value = example_value(spec, schema, skip=skip) if schema is not None else (False, None)
    return value if found else "example"


def _credentials(spec: SpecView, operation: Mapping[str, Any]) -> Tuple[List[Json], List[Json], List[str]]:
    """The placeholder credentials the operation's first security requirement asks for.

    The check engine only looks at whether a required credential is *present* (SCT-2.2), and the
    SCT-3.7 redactor writes these same placeholders, so the case is stored as it is built.

    Args:
        spec: The bound version.
        operation: The operation object.

    Returns:
        ``(headers, query, cookies)``: header and query pairs, and ``name=value`` cookie texts.
        All empty when security is optional, undeclared or cannot be carried by a request.
    """
    document = spec.document
    requirements = operation.get("security") if "security" in operation else document.get("security")
    if not isinstance(requirements, list) or not requirements:
        return [], [], []
    if any(isinstance(requirement, Mapping) and not requirement for requirement in requirements):
        return [], [], []  # An empty requirement makes security optional.
    schemes = _mapping(_mapping(document.get("components")).get("securitySchemes"))
    first = next((requirement for requirement in requirements if isinstance(requirement, Mapping)), {})
    headers: List[Json] = []
    query: List[Json] = []
    cookies: List[str] = []
    for name in sorted(first):
        scheme = _mapping(spec.resolve(schemes.get(name)))
        kind = scheme.get("type")
        if kind == "apiKey" and isinstance(scheme.get("name"), str):
            where = scheme.get("in")
            if where == "header":
                headers.append({"name": scheme["name"], "value": CREDENTIAL_PLACEHOLDER})
            elif where == "query":
                query.append({"name": scheme["name"], "value": CREDENTIAL_PLACEHOLDER})
            elif where == "cookie":
                cookies.append(f"{scheme['name']}={CREDENTIAL_PLACEHOLDER}")
        elif kind in ("http", "oauth2", "openIdConnect"):
            word = str(scheme.get("scheme", "bearer")).capitalize() if kind == "http" else "Bearer"
            secret = BASIC_PLACEHOLDER if word.lower() == "basic" else TOKEN_PLACEHOLDER
            if not any(pair["name"] == "Authorization" for pair in headers):
                headers.append({"name": "Authorization", "value": f"{word} {secret}"})
    return headers, query, cookies


def _example_request(
    spec: SpecView,
    declared: _Declared,
    path: str,
    method: str,
    operation: Mapping[str, Any],
    body: Optional[_BodyExample],
) -> Tuple[Optional[Json], List[str]]:
    """The request side of an example case.

    Args:
        spec: The bound version.
        declared: The spec's examples.
        path: The path template.
        method: The upper-cased method.
        operation: The operation (path-level parameters merged in).
        body: The request-body example to send, or ``None``.

    Returns:
        ``(request, synthesized)``: ``request`` is ``None`` when the body example cannot be written
        as a body; ``synthesized`` names every part filled in without an example.
    """
    synthesized: List[str] = []
    target = path
    query: List[Json] = []
    headers: List[Json] = []
    cookies: List[str] = []
    for parameter in operation.get("parameters") or []:
        location, name = str(parameter.get("in")), str(parameter.get("name"))
        found, value = declared.parameter(path, method, location, name)
        if not found:
            found, value = _schema_example(spec, parameter.get("schema"))
        if not found:
            if not (parameter.get("required") or location == "path"):
                continue
            value = _built(spec, parameter.get("schema"), skip="readOnly")
            synthesized.append(f"{location} parameter `{name}`")
        if location == "path":
            target = target.replace("{" + name + "}", quote(_wire(value), safe=""))
        elif location == "query":
            exploded = isinstance(value, (list, tuple)) and parameter.get("explode", True) is not False
            for item in value if exploded else [value]:
                query.append({"name": name, "value": _wire(item)})
        elif location == "header" and name.lower() not in _RESERVED_HEADERS:
            headers.append({"name": name, "value": _wire(value)})
        elif location == "cookie":
            cookies.append(f"{name}={_wire(value)}")
    secret_headers, secret_query, secret_cookies = _credentials(spec, operation)
    if secret_headers or secret_query or secret_cookies:
        synthesized.append(_CREDENTIAL_PART)
    headers.extend(secret_headers)
    query.extend(secret_query)
    cookies.extend(secret_cookies)
    if cookies:
        headers.append({"name": "Cookie", "value": "; ".join(cookies)})

    request: Json = {"method": method, "path": target}
    if query:
        request["query"] = query
    request_body = _mapping(spec.resolve(operation.get("requestBody")))
    payload: Optional[Json] = None
    if body is not None:
        payload = _body(body.media, body.value)
        if payload is None:
            return None, synthesized
    elif request_body.get("required"):
        content = _mapping(request_body.get("content"))
        media = next((key for key in content if is_json_media_type(str(key))), None)
        if media is not None:
            schema = _mapping(spec.resolve(content[media])).get("schema")
            payload = _body(str(media), _built(spec, schema, skip="readOnly"))
            synthesized.append("the request body")
    if payload is not None:
        headers.append({"name": "Content-Type", "value": payload["contentType"]})
        request["body"] = payload
    request["headers"] = headers
    return request, synthesized


def _example_response(
    spec: SpecView, response: Mapping[str, Any], status: int, example: _BodyExample
) -> Tuple[Optional[Json], List[str]]:
    """The response side of an example case.

    Args:
        spec: The bound version.
        response: The response object.
        status: The status code.
        example: The response-body example.

    Returns:
        ``(response, synthesized)``; ``response`` is ``None`` when the example cannot be written
        as a body.
    """
    payload = _body(example.media, example.value)
    if payload is None:
        return None, []
    synthesized: List[str] = []
    headers: List[Json] = [{"name": "Content-Type", "value": payload["contentType"]}]
    for name, raw in _mapping(response.get("headers")).items():
        header = _mapping(spec.resolve(raw))
        if not header.get("required") or str(name).lower() == "content-type":
            continue
        if "example" in header:
            value = header["example"]
        else:
            found, value = _schema_example(spec, header.get("schema"))
            if not found:
                value = _built(spec, header.get("schema"), skip="writeOnly")
                synthesized.append(f"response header `{name}`")
        headers.append({"name": str(name), "value": _wire(value)})
    return {"status": status, "headers": headers, "body": payload}, synthesized


def _unique(name: str, used: set) -> str:
    """``name``, numbered when another candidate already has it."""
    candidate, number = name, 2
    while candidate in used:
        candidate = f"{name} ({number})"
        number += 1
    used.add(candidate)
    return candidate


def candidates_from_examples(document: Optional[Mapping[str, Any]]) -> Harvest:
    """One candidate per operation × example of the bound version.

    For each operation: one case per response example (its request built from the parameter and
    request-body examples — the request example of the same name, else the first), one
    request-only case per request-body example no response example used, and one request-only
    case for an operation whose only examples are on its parameters. A Swagger 2.0 document is
    read through its OpenAPI 3.0 rewrite, as a check reads it.

    Args:
        document: The bound version's OpenAPI document.

    Returns:
        The harvest; ``read`` counts the whole examples found. An operation without any example
        gives no case.
    """
    harvest = Harvest(source="examples")
    if not isinstance(document, Mapping):
        return harvest
    doc: Mapping[str, Any] = upgrade_for_check(document) if is_swagger2(document) else document
    spec = SpecView(doc)
    declared = _Declared(harvest_declared_examples(doc, verify=False).examples)
    used: set = set()
    filled = 0

    def offer(name: str, exchange: Json, origin: Json, synthesized: List[str]) -> None:
        nonlocal filled
        if synthesized:
            origin["synthesized"] = synthesized
            filled += any(part != _CREDENTIAL_PART for part in synthesized)
        harvest.offer(Candidate({"name": _unique(name, used), **exchange}, {"kind": "example", **origin}))

    for path, item in _mapping(doc.get("paths")).items():
        if not isinstance(path, str):
            continue
        for lower in HTTP_METHODS:
            if not isinstance(_mapping(spec.resolve(item)).get(lower), Mapping):
                continue
            method = lower.upper()
            operation = spec.operation(method, path) or {}
            label = str(operation.get("operationId") or f"{method} {path}")
            hint = {"operation": {"method": method, "path": path}, "expect": "valid"}
            request_body = _mapping(spec.resolve(operation.get("requestBody")))
            requests = _content_examples(spec, request_body.get("content"), declared.requests.get((path, method), []))
            paired: set = set()
            answered = 0
            for code, raw in _mapping(operation.get("responses")).items():
                response = _mapping(spec.resolve(raw))
                examples = _content_examples(
                    spec, response.get("content"), declared.responses.get((path, method, str(code)), [])
                )
                harvest.read += len(examples)
                if not str(code).isdigit():
                    harvest.skip("no-status", len(examples))
                    continue
                several = len({example.media for example in examples}) > 1
                for example in examples:
                    answered += 1
                    position = next((i for i, body in enumerate(requests) if body.name == example.name), 0)
                    body = requests[position] if requests else None
                    request, made = _example_request(spec, declared, path, method, operation, body)
                    answer, made_response = _example_response(spec, response, int(code), example)
                    if request is None or answer is None:
                        harvest.skip("unsupported-media")
                        continue
                    if body is not None:
                        paired.add(position)
                    suffix = f" {example.name}" if example.name else ""
                    suffix += f" ({example.media})" if several else ""
                    origin: Json = {"pointer": example.pointer, "request_pointer": body.pointer if body else None}
                    offer(
                        f"{label} · {code}{suffix}",
                        {**hint, "request": request, "response": answer},
                        origin,
                        made + made_response,
                    )
            harvest.read += len(requests)
            for position, body in enumerate(requests):
                if position in paired:
                    continue
                request, made = _example_request(spec, declared, path, method, operation, body)
                if request is None:
                    harvest.skip("unsupported-media")
                    continue
                suffix = f" {body.name}" if body.name else ""
                offer(f"{label} · request{suffix}", {**hint, "request": request}, {"pointer": body.pointer}, made)
            own = [key for key in declared.parameters if key[0] == path and key[1] in (method, None)]
            if not requests and not answered and own:
                harvest.read += 1
                request, made = _example_request(spec, declared, path, method, operation, None)
                if request is not None:
                    offer(f"{label} · request", {**hint, "request": request}, {"pointer": None}, made)
    if filled:
        harvest.notes.append(
            f"{filled:,} cases needed a required parameter, header or body the spec gives no example for; it was "
            "built from the schema. Each case lists what was filled in."
        )
    if not harvest.read:
        harvest.notes.append("The bound version has no request, parameter or response examples to build cases from.")
    return harvest


# =============================================================================================
# har
# =============================================================================================


def _collapse(
    harvest: Harvest,
    index: OperationIndex,
    exchange: Json,
    origin: Json,
    seen: Dict[Tuple[str, Any], Candidate],
    samples: List[str],
) -> Optional[Candidate]:
    """Keep the first call of an operation + status pair; count the rest.

    Args:
        harvest: The harvest being built.
        index: The bound version's operations.
        exchange: The call as an exchange.
        origin: Where the call came from.
        seen: Operation pointer + status → the candidate kept for it.
        samples: Targets that landed on no operation, for the notes.

    Returns:
        The new candidate when the call was kept, else ``None``.
    """
    resolution = resolve_exchange(index, exchange)
    request = _mapping(exchange.get("request"))
    if not resolution.resolved or resolution.operation is None:
        harvest.skip("no-operation")
        if len(samples) < _MAX_SAMPLES:
            target = str(request.get("url") or request.get("path") or "").split("?", 1)[0]
            samples.append(f"{request.get('method')} {target}")
        return None
    operation = resolution.operation
    key = (operation.pointer, _mapping(exchange.get("response")).get("status"))
    kept = seen.get(key)
    if kept is not None:
        kept.calls += 1
        harvest.skip("duplicate")
        return None
    if len(harvest.candidates) >= MAX_CANDIDATES:
        harvest.skip("over-limit")
        return None
    name = f"{operation.method.upper()} {operation.path} · {_status_label(exchange)}"
    candidate = Candidate({"name": name, **exchange}, origin)
    seen[key] = candidate
    harvest.candidates.append(candidate)
    return candidate


def candidates_from_har(
    data: Union[bytes, str], index: OperationIndex, filters: Optional[HarFilters] = None
) -> Harvest:
    """Candidates from a HAR capture, read one entry at a time.

    The capture is walked whole — every entry is counted — but only the first call of each
    operation + status pair is kept, and at most :data:`MAX_CANDIDATES` of those.

    Args:
        data: The HAR text (or UTF-8 bytes).
        index: The bound version's operations (calls are collapsed per operation).
        filters: Which entries to read (all when ``None``).

    Returns:
        The harvest; ``read`` is the number of entries in the capture.

    Raises:
        ExchangeParseError: Not a HAR capture, or a JSON syntax error (with the line).
    """
    harvest = Harvest(source="har")
    seen: Dict[Tuple[str, Any], Candidate] = {}
    samples: List[str] = []
    for entry in iter_har_entries(data, filters):
        harvest.read += 1
        if entry.exchange is None:
            harvest.skip(entry.skipped or "unreadable")
            continue
        _collapse(harvest, index, entry.exchange, {"kind": "har", "entry": entry.index}, seen, samples)
    _note_unresolved(harvest, samples)
    return harvest


# =============================================================================================
# capture
# =============================================================================================


def keep_read_fields(value: Any, read: FrozenSet[Steps]) -> Tuple[Any, int]:
    """Trim a JSON value to the fields a consumer read (PFX-9.8).

    A read path keeps its field and everything under it; the fields on the way to a read path are
    kept as containers; every other field is removed. Array items are one step (``None``).

    Args:
        value: The response body.
        read: The steps the consumer read (:func:`app.pact_field_usage.read_steps`).

    Returns:
        ``(trimmed value, fields removed)``. The value is returned as is when the whole body was
        read (``()`` in ``read``).
    """
    if () in read:
        return value, 0
    prefixes = {path[:size] for path in read for size in range(len(path))}
    removed = [0]

    def walk(node: Any, steps: Steps) -> Any:
        if isinstance(node, dict):
            kept: Dict[str, Any] = {}
            for key, child_value in node.items():
                child = steps + (key,)
                if child in read:
                    kept[key] = child_value
                elif child in prefixes:
                    kept[key] = walk(child_value, child)
                else:
                    removed[0] += 1
            return kept
        if isinstance(node, list):
            child = steps + (None,)
            if child in read:
                return node
            if child in prefixes:
                return [walk(item, child) for item in node]
            if node:
                removed[0] += 1
            return []
        return node

    return walk(value, ()), removed[0]


def _pairs(headers: Any) -> List[Json]:
    """Stored headers (a name → value map) as ordered exchange pairs."""
    pairs: List[Json] = []
    for name, value in _mapping(headers).items():
        for item in value if isinstance(value, (list, tuple)) else [value]:
            pairs.append({"name": str(name), "value": "" if item is None else str(item)})
    return pairs


def _stored_side(section: Mapping[str, Any]) -> Tuple[List[Json], Optional[Json]]:
    """The headers and body of one side of a stored call."""
    headers = _pairs(section.get("headers"))
    stored = section.get("body")
    if stored is None:
        return headers, None
    media = section.get("mediaType")
    if not isinstance(media, str) or not media:
        media = next((pair["value"] for pair in headers if pair["name"].lower() == "content-type"), None)
    if isinstance(stored, str):
        return headers, make_body(stored, media)
    return headers, {"contentType": media or "application/json", "json": stored}


def _call_exchange(call: Mapping[str, Any]) -> Json:
    """A stored capture call (PFX-9.1) as an exchange."""
    stored_request = _mapping(call.get("request"))
    stored_response = _mapping(call.get("response"))
    path = str(stored_request.get("path") or call.get("path") or "/")
    request: Json = {
        "method": str(stored_request.get("method") or call.get("method") or "GET").upper(),
        "path": path if path.startswith("/") else f"/{path}",
    }
    query = [
        {"name": str(pair["name"]), "value": str(pair.get("value", ""))}
        for pair in stored_request.get("query") or []
        if isinstance(pair, Mapping) and isinstance(pair.get("name"), str)
    ]
    if query:
        request["query"] = query
    request["headers"], body = _stored_side(stored_request)
    if body is not None:
        request["body"] = body
    status = stored_response.get("status", call.get("status"))
    response: Json = {"status": int(status) if isinstance(status, int) else 0}
    response["headers"], answer = _stored_side(stored_response)
    if answer is not None:
        response["body"] = answer
    return {"request": request, "response": response}


def _restore_dropped(call: Mapping[str, Any], request: Json, spec: SpecView) -> List[str]:
    """Put a placeholder where the mock dropped a credential from a stored request.

    The mock never stores a credential header or query parameter: it drops it and records the
    removal (``/request/headers/authorization``). A request without it would fail every operation
    that requires one, so the SCT-3.7 placeholder takes its place — the ``Authorization`` scheme
    word is the one the operation's security requirement names.

    Args:
        call: The stored call (its ``redactions`` list the removals).
        request: The request side being built; headers and query pairs are added to it.
        spec: The bound version.

    Returns:
        The names restored (``header authorization``, ``query api_key``).
    """
    restored: List[str] = []
    operation = spec.operation(str(call.get("method") or ""), call.get("path_template")) or {}
    required = {pair["name"].lower(): pair["value"] for pair in _credentials(spec, operation)[0]}
    for decision in call.get("redactions") or []:
        tokens = _tokens(str(_mapping(decision).get("pointer") or ""))
        if len(tokens) != 3 or tokens[0] != "request":
            continue
        name = tokens[2]
        if tokens[1] == "headers" and not any(pair["name"].lower() == name.lower() for pair in request["headers"]):
            if name.lower() in ("authorization", "proxy-authorization"):
                value = required.get(name.lower(), f"Bearer {TOKEN_PLACEHOLDER}")
            else:
                value = COOKIE_PLACEHOLDER if name.lower() == "cookie" else CREDENTIAL_PLACEHOLDER
            request["headers"].append({"name": name, "value": value})
            restored.append(f"header {name}")
        elif tokens[1] == "query":
            request.setdefault("query", []).append({"name": name, "value": CREDENTIAL_PLACEHOLDER})
            restored.append(f"query {name}")
    return restored


def candidates_from_capture(
    calls: Iterable[Mapping[str, Any]],
    index: OperationIndex,
    field_usage: Sequence[Mapping[str, Any]] = (),
    *,
    document: Optional[Mapping[str, Any]] = None,
) -> Harvest:
    """Candidates from a mock capture session: a consumer's real calls and the mock's answers.

    Calls the mock answered from chaos mode, refused, or matched to nothing in its spec are left
    out, as are GraphQL, gRPC and message calls. The rest are collapsed per operation + status.
    With field-usage reports the harvest's ``mode`` is ``consumer`` and each kept JSON response of
    a reported operation is trimmed to the fields read. A credential the mock dropped from a
    stored request comes back as its placeholder (:func:`_restore_dropped`).

    Args:
        calls: The session's calls, as :func:`app.pact_capture_store.list_calls` reads them.
        index: The bound version's operations.
        field_usage: The session's rows from :func:`app.pact_capture_store.list_field_usage`.
        document: The bound version's document, to read which credential an operation requires.

    Returns:
        The harvest; ``read`` is the number of calls.
    """
    harvest = Harvest(source="capture")
    spec = SpecView(upgrade_for_check(document) if document and is_swagger2(document) else document)
    usage: Dict[str, set] = {}
    for row in field_usage:
        usage.setdefault(str(row.get("operation")), set()).update(row.get("paths") or [])
    read_by_operation = {operation: read_steps(paths) for operation, paths in usage.items()}
    seen: Dict[Tuple[str, Any], Candidate] = {}
    samples: List[str] = []
    for call in calls:
        harvest.read += 1
        if str(call.get("protocol") or "http") != "http":
            harvest.skip("protocol")
            continue
        origin = str(call.get("origin") or "")
        if origin in _EXCLUDED_ORIGINS or not call.get("path_template"):
            harvest.skip(origin if origin in _EXCLUDED_ORIGINS else "off-spec")
            continue
        exchange = _call_exchange(call)
        if not 100 <= exchange["response"]["status"] <= 599:
            del exchange["response"]
        made: Json = {"kind": "capture", "call": str(call.get("id")), "answered_from": origin or None}
        restored = _restore_dropped(call, exchange["request"], spec)
        if restored:
            made["restored"] = restored
        candidate = _collapse(harvest, index, exchange, made, seen, samples)
        if candidate is None:
            continue
        read = read_by_operation.get(http_operation_key(str(call.get("method") or ""), str(call["path_template"])))
        body = _mapping(_mapping(candidate.exchange.get("response")).get("body"))
        if read and "json" in body:
            trimmed, removed = keep_read_fields(body["json"], read)
            if removed:
                candidate.exchange["response"]["body"] = {**body, "json": trimmed}
                candidate.origin["fields_removed"] = removed
                harvest.trimmed += 1
    if read_by_operation:
        harvest.mode = CONSUMER
        harvest.notes.append(
            "The session has field-usage reports, so the cases are read as the consumer reads them: "
            f"{harvest.trimmed:,} responses were trimmed to the fields it read. Set the contract's reading to "
            "consumer before you save them."
        )
    _note_unresolved(harvest, samples)
    return harvest


# =============================================================================================
# tryit
# =============================================================================================


def candidates_from_tryit(data: Union[bytes, str]) -> Harvest:
    """Candidates from a Try-it or mock try-out call: the exchange as it was sent and answered.

    Args:
        data: Exchange JSON — one exchange, an array, or an ``apiome.contract.exchange/v1`` document.

    Returns:
        The harvest: every exchange is a candidate (nothing is collapsed).

    Raises:
        ExchangeParseError: Text that is not exchange JSON.
    """
    harvest = Harvest(source="tryit")
    for position, exchange in enumerate(parse_exchange_json(data)["exchanges"]):
        harvest.read += 1
        harvest.offer(Candidate(dict(exchange), {"kind": "tryit", "index": position}))
    return harvest


# =============================================================================================
# The review
# =============================================================================================


def _key(exchange: Mapping[str, Any]) -> str:
    """A canonical text of a stored exchange, to recognise a case the contract already has."""
    return json.dumps(exchange, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def review_candidates(
    harvest: Harvest,
    *,
    spec: CheckSpec,
    redact: Redactor,
    policy: Optional[CheckPolicy] = None,
    mode: str = PROVIDER,
    existing: Sequence[Mapping[str, Any]] = (),
    time_budget_seconds: Optional[float] = None,
    check: Callable[..., Json] = check_exchanges,
) -> Json:
    """Redact, resolve and check a harvest's candidates: what a person reviews before saving.

    Redaction applies first: the verdict is the verdict of the case as it would be stored. Nothing
    is saved here — each candidate's ``case`` is ready to send to ``POST …/cases``.

    Args:
        harvest: The candidates of one source.
        spec: The contract's bound version.
        redact: The SCT-3.7 redactor of the bound version.
        policy: The contract's profile and ignore rules.
        mode: The contract's reading; the harvest's own ``mode`` (field usage) wins over it.
        existing: The contract's stored cases, to flag a candidate it already has.
        time_budget_seconds: The check's wall-clock budget.
        check: The check engine (tests inject a fake).

    Returns:
        ``{format, source, reading, summary, candidates, notes}`` — see
        :class:`app.contract_seed_routes.CasesFromOut`.

    Raises:
        CheckError: 413 when the candidates are not checked within the budget.
    """
    reading = harvest.mode or mode
    skipped = dict(harvest.skipped)
    notes = list(harvest.notes)
    stored: List[Tuple[Candidate, StoredCase]] = []
    for position, candidate in enumerate(harvest.candidates):
        try:
            stored.append((candidate, prepare_case(candidate.exchange, redact=redact, index=position)))
        except ContractInvalidError as exc:
            skipped["unstorable"] = skipped.get("unstorable", 0) + 1
            if skipped["unstorable"] == 1:
                notes.append(f"A candidate could not be stored as a case: {exc}")
    have = {_key(_mapping(case.get("exchange"))) for case in existing}
    report = (
        check(
            spec,
            [case.as_exchange() for _, case in stored],
            policy=policy,
            mode=reading,
            time_budget_seconds=time_budget_seconds,
        )
        if stored
        else {"exchanges": []}
    )
    by_verdict: Dict[str, int] = {}
    candidates: List[Json] = []
    for position, ((candidate, case), entry) in enumerate(zip(stored, report["exchanges"])):
        verdict = str(entry.get("verdict"))
        by_verdict[verdict] = by_verdict.get(verdict, 0) + 1
        candidates.append(
            {
                "index": position,
                "case": case.as_exchange(),
                "redactions": list(case.redactions),
                "verdict": verdict,
                "operation": _mapping(entry.get("resolution")).get("operation"),
                "check": {**entry, "index": position},
                "calls": candidate.calls,
                "in_contract": _key(case.exchange) in have,
                "origin": candidate.origin,
            }
        )
    return {
        "format": REVIEW_FORMAT,
        "source": harvest.source,
        "reading": {"mode": reading, "contract_mode": mode, "from_field_usage": harvest.mode is not None},
        "summary": {
            "read": harvest.read,
            "candidates": len(candidates),
            "by_verdict": by_verdict,
            "trimmed": harvest.trimmed,
            "skipped": [
                {"reason": reason, "count": skipped[reason], "message": SKIP_REASONS[reason]}
                for reason in SKIP_REASONS
                if skipped.get(reason)
            ],
        },
        "candidates": candidates,
        "notes": notes,
    }
