"""Serve pacts as a mock — the stub's rules, PFX-9.7 (#7325).

A consumer team developing against the spec mock gets more than any pact guarantees. A **pact stub**
answers with what the selected pacts promise instead: the hosted mock matches each request to an
interaction of those pacts and answers with the interaction's example response; each provider state
is a scenario, chosen with ``X-Mock-Scenario`` (the same names PFX-9.2 writes from scenarios). A
request no interaction matches is answered by the spec mock (``fallback: spec``) or with a 501.

This module is the pure part, shared by apiome-rest (reports, the routes) and apiome-mock (serving):

* :class:`StubSource`, :func:`parse_source_token`, :func:`source_token` — which pacts a stub serves:
  the latest from each consumer's main branch (``main``), whatever is deployed (``deployed`` or
  ``deployed:<environment>``), or one consumer version (``<consumer>@<version>``).
* :func:`select_stub_pacts` — the provider's publications those sources choose, through the
  broker's own consumer-version selectors (:mod:`app.pact_selectors`). A source that chooses
  nothing is reported, never ignored.
* :func:`compile_stub` — every HTTP interaction of the chosen pacts as a :class:`StubInteraction`
  with its exact response; anything that cannot be served (a message, a plugin interaction, an
  undecodable body, a duplicate) is listed in :attr:`CompiledStub.skipped` with the reason.
* :func:`match_request` — the interaction answering one request. Requests are judged the way a Pact
  mock server judges them, with the verifier's matching engine (:mod:`app.pact_value_match`):
  method, path, query (no parameter the pact does not record), the recorded headers, the body.

No I/O here: the database reads live in :mod:`app.pact_stub_store` (REST) and
``apiome_mock.pact_stub_runtime`` (the mock).
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import parse_qs

from .contract_suite import PactMatchingRuleEntry, PactResponseExpectation
from .pact_interaction_reader import (
    V4_BODY_KEYS,
    as_dict,
    is_json_media_type,
    media_type_of,
    read_body,
    read_headers,
    read_query,
    strip_embedded_matchers,
)
from .pact_matching_rules import parse_matching_rules
from .pact_selectors import ConsumerVersionSelector, ForVerificationQuery, PactCandidate, select_verifiable_pacts
from .pact_value_match import match_body, match_headers, matcher_problem

__all__ = [
    "FALLBACKS",
    "FALLBACK_NOT_IMPLEMENTED",
    "FALLBACK_SPEC",
    "MAX_SOURCES",
    "NOTIFY_CHANNEL",
    "SCENARIO_HEADER",
    "SOURCE_KINDS",
    "STUB_HEADER",
    "STUB_INTERACTION_HEADER",
    "STUB_REASON_HEADER",
    "STUB_SCENARIOS_HEADER",
    "STUB_URL_SEGMENT",
    "CompiledStub",
    "SelectedPact",
    "SkippedItem",
    "StubInteraction",
    "StubMatch",
    "StubPact",
    "StubSource",
    "StubSourceError",
    "compile_stub",
    "default_stub_name",
    "match_request",
    "name_problem",
    "parse_source",
    "parse_source_token",
    "select_stub_pacts",
    "source_label",
    "source_token",
    "stub_path",
]

#: The reserved segment after the tenant in a stub's URL: ``/{tenant}/~pacts/{provider}/{name}/…``.
#: A project slug cannot start with ``~``, so no project's mock is shadowed.
STUB_URL_SEGMENT = "~pacts"

#: Marks every answer of a stub: ``pact`` (an interaction answered), ``fallback-spec`` (the spec mock
#: answered) or ``no-match`` (the 501).
STUB_HEADER = "X-Mock-Stub"
#: The interaction that answered: ``<consumer> <version>: <description>``.
STUB_INTERACTION_HEADER = "X-Mock-Stub-Interaction"
#: The other provider states this request has interactions for, ``; ``-separated.
STUB_SCENARIOS_HEADER = "X-Mock-Stub-Scenarios"
#: On a fallback or a 501: why no interaction answered.
STUB_REASON_HEADER = "X-Mock-Stub-Reason"
#: The provider state to answer in — the mock's scenario header.
SCENARIO_HEADER = "X-Mock-Scenario"

#: Postgres NOTIFY channel V464's triggers send the tenant id on when a stub may need compiling.
NOTIFY_CHANNEL = "apiome_pact_stub_changed"

FALLBACK_SPEC = "spec"
FALLBACK_NOT_IMPLEMENTED = "not-implemented"
#: What answers a request no interaction matches.
FALLBACKS = (FALLBACK_SPEC, FALLBACK_NOT_IMPLEMENTED)

#: ``main``: each consumer's latest pact from its main branch; ``deployed``: every version deployed
#: (to ``environment``, or anywhere); ``version``: one consumer version.
SOURCE_KINDS = ("main", "deployed", "version")
#: How many sources one stub may combine (the V464 check).
MAX_SOURCES = 10
#: Longest consumer, version or environment name a source may carry.
MAX_SOURCE_NAME_CHARS = 200

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_NON_SLUG = re.compile(r"[^a-z0-9]+")

#: Request headers a Pact mock never compares: HTTP machinery, not the consumer's intent.
_HOP_HEADERS = frozenset({"connection", "content-length", "host", "transfer-encoding"})


class StubSourceError(ValueError):
    """A source that cannot be read: the message says what is wrong with it."""


# ---------------------------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class StubSource:
    """Which pacts a stub serves.

    Attributes:
        kind: ``main``, ``deployed`` or ``version`` (:data:`SOURCE_KINDS`).
        environment: For ``deployed``: the environment; ``None`` for any.
        consumer: For ``version``: the consumer, by name or handle.
        version: For ``version``: the consumer version number.
    """

    kind: str
    environment: Optional[str] = None
    consumer: Optional[str] = None
    version: Optional[str] = None

    def as_json(self) -> Dict[str, Any]:
        """The source as stored in ``pact_stub.sources`` and sent by the routes."""
        if self.kind == "main":
            return {"kind": "main"}
        if self.kind == "deployed":
            return {"kind": "deployed", "environment": self.environment}
        return {"kind": "version", "consumer": self.consumer, "version": self.version}


def _clean(value: Any, what: str) -> str:
    """A trimmed, bounded name, or :class:`StubSourceError`."""
    if not isinstance(value, str) or not value.strip():
        raise StubSourceError(f"{what} is missing.")
    text = value.strip()
    if len(text) > MAX_SOURCE_NAME_CHARS:
        raise StubSourceError(f"{what} is longer than {MAX_SOURCE_NAME_CHARS} characters.")
    return text


def parse_source(raw: Any) -> StubSource:
    """Read one stored or sent source object.

    Args:
        raw: ``{"kind": "main"}``, ``{"kind": "deployed", "environment": …}`` or
            ``{"kind": "version", "consumer": …, "version": …}``.

    Returns:
        The source.

    Raises:
        StubSourceError: For an unknown kind, a missing name or an unknown field.
    """
    if not isinstance(raw, Mapping):
        raise StubSourceError("A source must be an object.")
    kind = raw.get("kind")
    if kind not in SOURCE_KINDS:
        raise StubSourceError(f"A source's kind must be one of {', '.join(SOURCE_KINDS)}.")
    allowed = {"main": {"kind"}, "deployed": {"kind", "environment"}, "version": {"kind", "consumer", "version"}}
    unknown = sorted(set(raw) - allowed[kind])
    if unknown:
        raise StubSourceError(f"A {kind} source does not take {', '.join(unknown)}.")
    if kind == "main":
        return StubSource("main")
    if kind == "deployed":
        environment = raw.get("environment")
        return StubSource(
            "deployed", environment=None if environment in (None, "") else _clean(environment, "The environment")
        )
    return StubSource(
        "version",
        consumer=_clean(raw.get("consumer"), "The consumer"),
        version=_clean(raw.get("version"), "The version"),
    )


def parse_source_token(token: str) -> StubSource:
    """Read a source as the CLI writes it.

    Args:
        token: ``main``, ``deployed``, ``deployed:<environment>`` or ``<consumer>@<version>``.

    Returns:
        The source.

    Raises:
        StubSourceError: For anything else.
    """
    text = token.strip()
    if text == "main":
        return StubSource("main")
    if text == "deployed":
        return StubSource("deployed")
    if text.startswith("deployed:"):
        return StubSource("deployed", environment=_clean(text[len("deployed:") :], "The environment"))
    consumer, at, version = text.rpartition("@")
    if not at:
        raise StubSourceError(
            f"'{token}' is not a source: use main, deployed, deployed:<environment> or <consumer>@<version>."
        )
    return StubSource("version", consumer=_clean(consumer, "The consumer"), version=_clean(version, "The version"))


def source_token(source: StubSource) -> str:
    """The CLI spelling of a source (the inverse of :func:`parse_source_token`)."""
    if source.kind == "main":
        return "main"
    if source.kind == "deployed":
        return f"deployed:{source.environment}" if source.environment else "deployed"
    return f"{source.consumer}@{source.version}"


def source_label(source: StubSource) -> str:
    """How a person reads a source: ``All consumers · latest on main``."""
    if source.kind == "main":
        return "All consumers · latest on main"
    if source.kind == "deployed":
        return f"Whatever is deployed to {source.environment}" if source.environment else "Whatever is deployed"
    return f"{source.consumer} · {source.version}"


def _slug(text: str) -> str:
    return _NON_SLUG.sub("-", text.lower()).strip("-")


def default_stub_name(sources: Sequence[StubSource]) -> str:
    """The name a stub gets when none is given: its sources, as a URL segment.

    Args:
        sources: The sources.

    Returns:
        ``main``, ``deployed-production``, ``orders-ui-3-4-0``, ``main-deployed`` …, at most 63
        characters; ``stub`` when nothing usable is left.
    """
    words = [_slug(source_token(source).replace("@", "-")) for source in sources]
    name = "-".join(word for word in words if word)[:63].strip("-")
    return name or "stub"


def name_problem(name: str) -> Optional[str]:
    """Why a name cannot be a stub's, or ``None``."""
    if _NAME_RE.match(name):
        return None
    return "A stub name is 1–63 lowercase letters, digits and dashes, starting with a letter or digit."


def stub_path(tenant_slug: str, provider_slug: str, name: str) -> str:
    """The stub's path on the mock host: ``/{tenant}/~pacts/{provider}/{name}``."""
    return f"/{tenant_slug}/{STUB_URL_SEGMENT}/{provider_slug}/{name}"


# ---------------------------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SelectedPact:
    """A publication a stub serves, and the sources that chose it.

    Attributes:
        candidate: The consumer version and pact content address.
        sources: The sources (CLI spelling) that chose it.
    """

    candidate: PactCandidate
    sources: Tuple[str, ...]


@dataclass(frozen=True)
class SkippedItem:
    """Something a stub does not serve, and why.

    Attributes:
        reason: The sentence a person reads.
        source: The source it concerns, for a source that chose nothing.
        consumer: The consumer of the pact it is in.
        consumer_version: That pact's consumer version.
        description: The interaction's description.
        pointer: JSON Pointer of the interaction in the pact document.
    """

    reason: str
    source: Optional[str] = None
    consumer: Optional[str] = None
    consumer_version: Optional[str] = None
    description: Optional[str] = None
    pointer: Optional[str] = None

    def as_json(self) -> Dict[str, Any]:
        """The item as the routes answer it (only the parts it has)."""
        return {key: value for key, value in self.__dict__.items() if value is not None}


def _selector(source: StubSource) -> ConsumerVersionSelector:
    if source.kind == "main":
        return ConsumerVersionSelector(main_branch=True)
    return ConsumerVersionSelector(deployed=True, environment=source.environment)


def _names_consumer(candidate: PactCandidate, consumer: str) -> bool:
    wanted = consumer.casefold()
    return wanted in (candidate.consumer_name.casefold(), candidate.consumer_slug.casefold())


def _nothing_reason(source: StubSource) -> str:
    if source.kind == "main":
        return "No consumer has published a pact for this provider from its main branch."
    if source.kind == "deployed":
        where = f"to {source.environment}" if source.environment else "anywhere"
        return f"No consumer version with a pact for this provider is deployed {where}."
    return f"{source.consumer} has not published a pact for this provider at version {source.version}."


def select_stub_pacts(
    sources: Sequence[StubSource], candidates: Sequence[PactCandidate]
) -> Tuple[List[SelectedPact], List[SkippedItem]]:
    """The publications a stub's sources choose.

    Args:
        sources: The stub's sources.
        candidates: The provider's publications (:func:`app.pact_publication_store.list_pact_candidates`).

    Returns:
        ``(pacts, skipped)``: one :class:`SelectedPact` per consumer and pact content, ordered by
        consumer name and version as the broker orders them; and one :class:`SkippedItem` per
        source that chose nothing.
    """
    chosen: Dict[Tuple[str, str], Tuple[PactCandidate, List[str]]] = {}
    skipped: List[SkippedItem] = []
    for source in sources:
        token = source_token(source)
        if source.kind == "version":
            found = [
                c
                for c in candidates
                if c.version_number == source.version and _names_consumer(c, source.consumer or "")
            ]
        else:
            query = ForVerificationQuery(selectors=(_selector(source),))
            found = [pact.candidate for pact in select_verifiable_pacts(candidates, query)]
        if not found:
            skipped.append(SkippedItem(reason=_nothing_reason(source), source=token))
        for candidate in found:
            key = (candidate.consumer_id, candidate.sha)
            current = chosen.get(key)
            if current is None:
                chosen[key] = (candidate, [token])
                continue
            best = candidate if candidate.version_seq > current[0].version_seq else current[0]
            chosen[key] = (best, current[1] if token in current[1] else [*current[1], token])
    pacts = [SelectedPact(candidate, tuple(tokens)) for candidate, tokens in chosen.values()]
    pacts.sort(key=lambda p: (p.candidate.consumer_name.casefold(), p.candidate.version_seq))
    return pacts, skipped


# ---------------------------------------------------------------------------------------------
# Compilation
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class StubPact:
    """A chosen pact with its content.

    Attributes:
        consumer: The consumer's name.
        consumer_version: The consumer version that published it.
        sha: Its content address.
        content: The parsed Pact document.
    """

    consumer: str
    consumer_version: str
    sha: str
    content: Mapping[str, Any]


@dataclass(frozen=True)
class StubInteraction:
    """One interaction a stub answers with.

    Attributes:
        consumer: Its pact's consumer.
        consumer_version: Its pact's consumer version.
        description: Its description.
        pointer: JSON Pointer of the interaction in its pact.
        states: The provider states it was recorded in, by name.
        method: The request method, uppercase.
        path: The request path.
        path_rules: Matchers on the path.
        query: The recorded query: name to values.
        query_rules: Matchers on query parameters, by name.
        request: The request's headers, body and rules, in the verifier's expectation shape.
        status: The response status.
        headers: The response headers, as written.
        body: The response body, exactly as it is sent.
        generators: Whether the response declares generators (the stub sends the example instead).
    """

    consumer: str
    consumer_version: str
    description: str
    pointer: str
    states: Tuple[str, ...]
    method: str
    path: str
    path_rules: Tuple[Mapping[str, Any], ...]
    query: Mapping[str, Tuple[str, ...]]
    query_rules: Mapping[str, Tuple[Tuple[Mapping[str, Any], str], ...]]
    request: PactResponseExpectation
    status: int
    headers: Tuple[Tuple[str, str], ...]
    body: bytes
    generators: bool = False

    @property
    def label(self) -> str:
        """``<consumer> <version>: <description>`` — the :data:`STUB_INTERACTION_HEADER` value."""
        return f"{self.consumer} {self.consumer_version}: {self.description}"

    def as_json(self) -> Dict[str, Any]:
        """A summary for the routes' report."""
        return {
            "consumer": self.consumer,
            "consumer_version": self.consumer_version,
            "description": self.description,
            "method": self.method,
            "path": self.path,
            "status": self.status,
            "states": list(self.states),
        }


@dataclass
class CompiledStub:
    """Everything a stub answers with, and everything it does not.

    Attributes:
        interactions: The interactions, in pact order (consumer, version, document).
        skipped: What is not served, each with the reason.
        pacts: ``(consumer, consumer_version, sha, interactions served)`` per pact.
        notes: Things worth knowing that drop nothing (generators answered with examples).
    """

    interactions: List[StubInteraction] = field(default_factory=list)
    skipped: List[SkippedItem] = field(default_factory=list)
    pacts: List[Tuple[str, str, str, int]] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    @property
    def scenarios(self) -> List[str]:
        """Every provider state an interaction was recorded in, sorted."""
        return sorted({state for interaction in self.interactions for state in interaction.states})


def _states(interaction: Mapping[str, Any]) -> Tuple[str, ...]:
    """The provider states' names, in either spelling (``providerState`` / ``providerStates``)."""
    names: List[str] = []
    single = interaction.get("providerState")
    if isinstance(single, str) and single.strip():
        names.append(single.strip())
    for state in interaction.get("providerStates") or []:
        name = as_dict(state).get("name") if isinstance(state, dict) else state
        if isinstance(name, str) and name.strip() and name.strip() not in names:
            names.append(name.strip())
    return tuple(names)


def _is_http(interaction: Mapping[str, Any]) -> Optional[str]:
    """``None`` for an HTTP interaction the stub can serve, else why it cannot."""
    declared = interaction.get("type")
    if isinstance(declared, str) and declared.strip() and declared.strip() != "Synchronous/HTTP":
        return f"it is a {declared.strip()} interaction, which has no HTTP request to answer"
    if interaction.get("pluginConfiguration") or interaction.get("interactionMarkup"):
        return "it is driven by a Pact plugin, which a stub cannot replay"
    transport = interaction.get("transport")
    if isinstance(transport, str) and transport.strip().lower() not in ("", "http", "https"):
        return f"it uses the {transport.strip()} transport, not HTTP"
    request = interaction.get("request")
    if not isinstance(request, dict) or not isinstance(request.get("method"), str):
        return "it records no request method"
    if not isinstance(request.get("path"), str) or not request["path"].startswith("/"):
        return "it records no request path starting with /"
    return None


def _rules(section: Mapping[str, Any], pointer: str) -> List[PactMatchingRuleEntry]:
    return [
        PactMatchingRuleEntry(
            category=rule.category,
            path=rule.path,
            match=rule.kind,
            matcher=dict(rule.matcher),
            combine=rule.combine,
            pointer=rule.pointer,
        )
        for rule in parse_matching_rules(section.get("matchingRules"), f"{pointer}/matchingRules")
    ]


def _response_body(response: Mapping[str, Any], v4: bool, content_type: Optional[str]) -> Tuple[bytes, Optional[str]]:
    """The response body exactly as the stub sends it, and the media type it implies.

    Raises:
        StubSourceError: When the recorded body cannot be decoded.
    """
    raw = response.get("body")
    if raw is None:
        return b"", None
    if v4 and isinstance(raw, dict) and "content" in raw and set(raw) <= V4_BODY_KEYS:
        content = raw["content"]
        media_type = media_type_of(raw.get("contentType"))
        if content is None or content == "":
            return b"", media_type
        encoded = raw.get("encoded")
        encoding = encoded.strip().lower() if isinstance(encoded, str) else ""
        if encoding == "base64":
            if not isinstance(content, str):
                raise StubSourceError("its base64 response body is not a string")
            try:
                return base64.b64decode(content, validate=True), media_type
            except (binascii.Error, ValueError) as exc:
                raise StubSourceError("its base64 response body does not decode") from exc
        if isinstance(content, str):
            return content.encode("utf-8"), media_type
        value = strip_embedded_matchers(content, [False])
        return json.dumps(value, ensure_ascii=False).encode("utf-8"), media_type or "application/json"
    value = strip_embedded_matchers(raw, [False])
    if isinstance(value, str) and not is_json_media_type(content_type):
        return value.encode("utf-8"), None
    return json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json"


def _request_key(item: StubInteraction) -> str:
    """What two interactions must share to answer the very same requests in the same states."""
    return json.dumps(
        [
            item.method,
            item.path,
            item.query,
            sorted((name.lower(), value) for name, value in item.request.headers.items()),
            item.request.body if item.request.has_body else None,
            sorted(item.states),
        ],
        sort_keys=True,
        default=str,
    )


def _compile_interaction(pact: StubPact, index: int, interaction: Any, v4: bool) -> StubInteraction:
    """One served interaction, or :class:`StubSourceError` saying why it cannot be."""
    pointer = f"/interactions/{index}"
    data = as_dict(interaction)
    problem = _is_http(data)
    if problem:
        raise StubSourceError(problem)
    request = as_dict(data.get("request"))
    response = as_dict(data.get("response"))
    request_rules = _rules(request, f"{pointer}/request")
    request_body = read_body(request, f"{pointer}/request", v4)
    if request_body.problem:
        raise StubSourceError(f"its request body cannot be read: {request_body.problem}")
    request_headers = {name: value for key, (name, value) in read_headers(request).items() if key not in _HOP_HEADERS}
    request_media = request_body.media_type or media_type_of(
        next((value for name, value in request_headers.items() if name.lower() == "content-type"), None)
    )
    query_rules: Dict[str, List[Tuple[Mapping[str, Any], str]]] = {}
    for rule in request_rules:
        if rule.category == "query":
            query_rules.setdefault(rule.path, []).append((rule.matcher, rule.combine))
    response_headers = read_headers(response)
    content_type = response_headers.get("content-type", (None, None))[1]
    body, implied = _response_body(response, v4, content_type)
    headers = [(name, value) for name, value in response_headers.values()]
    if implied and "content-type" not in response_headers and body:
        headers.append(("Content-Type", implied))
    status = response.get("status", 200)
    if not isinstance(status, int) or not 100 <= status <= 599:
        raise StubSourceError("its response status is not an HTTP status")
    description = data.get("description") if isinstance(data.get("description"), str) else pointer
    return StubInteraction(
        consumer=pact.consumer,
        consumer_version=pact.consumer_version,
        description=description,
        pointer=pointer,
        states=_states(data),
        method=request["method"].upper(),
        path=request["path"],
        path_rules=tuple(rule.matcher for rule in request_rules if rule.category == "path"),
        query={name: tuple(values) for name, values in read_query(request).items()},
        query_rules={name: tuple(entries) for name, entries in query_rules.items()},
        request=PactResponseExpectation(
            headers=request_headers,
            has_body=request_body.present,
            body=request_body.value,
            media_type=request_media,
            matching_rules=[rule for rule in request_rules if rule.category in ("body", "header")],
        ),
        status=status,
        headers=tuple(headers),
        body=body,
        generators=bool(as_dict(response.get("generators"))),
    )


def _specification(document: Mapping[str, Any]) -> str:
    metadata = as_dict(document.get("metadata"))
    for key in ("pactSpecification", "pact-specification", "pactSpecificationVersion"):
        value = metadata.get(key)
        version = as_dict(value).get("version") if isinstance(value, dict) else value
        if isinstance(version, str) and version.strip():
            return version.strip()
    return "2.0.0"


def compile_stub(pacts: Iterable[StubPact]) -> CompiledStub:
    """Turn the chosen pacts into what a stub answers with.

    Args:
        pacts: The chosen pacts, in the order :func:`select_stub_pacts` returns them.

    Returns:
        The compiled stub. Every interaction that is not served is in ``skipped`` with the reason:
        a message or plugin interaction, a request or response that cannot be read, or a duplicate
        of an earlier interaction (same request, same states) that would never answer.
    """
    compiled = CompiledStub()
    seen: Dict[str, StubInteraction] = {}
    generators = 0
    for pact in pacts:
        v4 = _specification(pact.content).startswith("4")
        served = 0
        for kind in ("messages",):
            for index, message in enumerate(pact.content.get(kind) or []):
                compiled.skipped.append(
                    SkippedItem(
                        reason="It is a message, which has no HTTP request to answer.",
                        consumer=pact.consumer,
                        consumer_version=pact.consumer_version,
                        description=as_dict(message).get("description") or f"/{kind}/{index}",
                        pointer=f"/{kind}/{index}",
                    )
                )
        interactions = pact.content.get("interactions")
        for index, interaction in enumerate(interactions if isinstance(interactions, list) else []):
            pointer = f"/interactions/{index}"
            description = as_dict(interaction).get("description")
            description = description if isinstance(description, str) else pointer
            try:
                item = _compile_interaction(pact, index, interaction, v4)
            except StubSourceError as exc:
                compiled.skipped.append(
                    SkippedItem(
                        reason=f"It is not served: {exc}.",
                        consumer=pact.consumer,
                        consumer_version=pact.consumer_version,
                        description=description,
                        pointer=pointer,
                    )
                )
                continue
            key = _request_key(item)
            earlier = seen.get(key)
            if earlier is not None:
                compiled.skipped.append(
                    SkippedItem(
                        reason=f"The same request in the same state is answered by '{earlier.label}', first.",
                        consumer=pact.consumer,
                        consumer_version=pact.consumer_version,
                        description=description,
                        pointer=pointer,
                    )
                )
                continue
            seen[key] = item
            compiled.interactions.append(item)
            generators += item.generators
            served += 1
        compiled.pacts.append((pact.consumer, pact.consumer_version, pact.sha, served))
    if generators:
        compiled.notes.append(
            f"{generators} interaction(s) declare response generators; the stub answers with the recorded example."
        )
    return compiled


# ---------------------------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class StubMatch:
    """The answer to one request.

    Attributes:
        interaction: The interaction that answers, or ``None``.
        reason: When none answers, why (the :data:`STUB_REASON_HEADER` value).
        scenarios: The other provider states this request has interactions for.
    """

    interaction: Optional[StubInteraction]
    reason: Optional[str] = None
    scenarios: Tuple[str, ...] = ()


def _rules_accept(entries: Sequence[Tuple[Mapping[str, Any], str]], value: str) -> bool:
    results = [matcher_problem(matcher, value) is None for matcher, _ in entries]
    if any(combine == "OR" for _, combine in entries):
        return any(results)
    return all(results)


def _query_matches(item: StubInteraction, query: Mapping[str, Sequence[str]]) -> bool:
    if set(query) != set(item.query):
        return False
    for name, wanted in item.query.items():
        received = list(query[name])
        rules = item.query_rules.get(name)
        if rules:
            if not received or not all(_rules_accept(rules, value) for value in received):
                return False
        elif received != list(wanted):
            return False
    return True


def _path_matches(item: StubInteraction, path: str) -> bool:
    if item.path_rules:
        return all(matcher_problem(matcher, path) is None for matcher in item.path_rules)
    return path == item.path


def _request_matches(
    item: StubInteraction, path: str, query: Mapping[str, Sequence[str]], headers: Mapping[str, str], body: bytes
) -> bool:
    if not _path_matches(item, path) or not _query_matches(item, query):
        return False
    if match_headers(item.request.headers, item.request.matching_rules, headers):
        return False
    if item.request.has_body:
        content_type = next((value for name, value in headers.items() if name.lower() == "content-type"), None)
        return not match_body(item.request, body, content_type)
    return True


def match_request(
    stub: CompiledStub,
    method: str,
    path: str,
    query_string: str,
    headers: Mapping[str, str],
    body: bytes,
) -> StubMatch:
    """Find the interaction answering one request.

    The request must match an interaction's method, path, query (every recorded parameter, nothing
    else), the headers it records and its body, under the interaction's request matching rules. With
    ``X-Mock-Scenario`` only interactions recorded in that provider state answer; without it an
    interaction with no provider state is preferred, then the first in pact order.

    Args:
        stub: The compiled stub.
        method: The request method.
        path: The request path below the stub's URL, starting with ``/``.
        query_string: The raw query string.
        headers: The request headers (several values of one joined with ``, ``).
        body: The request body.

    Returns:
        The match; ``interaction`` is ``None`` with the reason when nothing answers.
    """
    query = parse_qs(query_string, keep_blank_values=True)
    scenario = next((value.strip() for name, value in headers.items() if name.lower() == SCENARIO_HEADER.lower()), "")
    wanted = method.upper()
    matches = [
        item
        for item in stub.interactions
        if item.method == wanted and _request_matches(item, path, query, headers, body)
    ]
    if not matches:
        same_path = any(item.method == wanted and _path_matches(item, path) for item in stub.interactions)
        reason = (
            f"An interaction answers {wanted} {path}, but not with this query, these headers or this body."
            if same_path
            else f"No interaction of the served pacts answers {wanted} {path}."
        )
        return StubMatch(None, reason)
    states = tuple(sorted({state for item in matches for state in item.states}))
    if scenario:
        chosen = next((item for item in matches if scenario in item.states), None)
        if chosen is None:
            return StubMatch(
                None,
                f"No interaction answers {wanted} {path} in the provider state '{scenario}'.",
                states,
            )
    else:
        chosen = next((item for item in matches if not item.states), matches[0])
    return StubMatch(chosen, None, tuple(state for state in states if state not in chosen.states))
