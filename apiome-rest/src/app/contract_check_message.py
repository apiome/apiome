"""Check an event message against an AsyncAPI channel and message — SCT-8.1 (#7418). Pure.

An exchange with ``protocol: message`` (SCT-1.3) is one event message: the channel it travelled
on, maybe its key, correlation id and headers, and its payload. This module does for it what
SCT-2.1 – 2.3 do for an HTTP call: it lands the message on one message of the version's AsyncAPI
document, then checks it against what that message declares.

**Resolution** (:meth:`MessageChecker.resolve`) narrows the document's messages in this order and
stops as soon as one is left:

1. **Channel.** ``message.channel`` is a channel id, or an address matched against the channel
   address templates (``orders/{orderId}/created``; a ``{parameter}`` stands for one segment).
   Without a channel, every message of the document is a candidate.
2. **Message id.** ``message.messageId`` is compared, ignoring case, with each candidate's key,
   ``name``, ``messageId`` and ``title``.
3. **Correlation.** Candidates that declare a ``correlationId`` whose ``location``
   (``$message.header#/…`` or ``$message.payload#/…``) holds a value in this message are kept;
   when the exchange names a ``correlationId``, the value must be that one.
4. **Payload** (how a ``oneOf`` of messages is told apart). The payload is checked against each
   candidate that is left; when it fits exactly one, that is the message.

Outcomes: ``matched``; ``no-channel`` (the version has no AsyncAPI channels, or none has that
address); ``no-message`` (the channel declares no message of that name); ``ambiguous`` (several
messages are left — the candidates are listed). Only ``matched`` names a message to check: every
other outcome is ``unchecked`` with its reason, never passed and never failed.

**The check** (:meth:`MessageChecker.check`) reports findings with the ``message.*`` rule codes
of :mod:`app.contract_check_findings`:

* **content type** — the payload's ``contentType`` against the message's (or the document's
  ``defaultContentType``);
* **headers** — each header against the message's ``headers`` schema (a transport carries
  headers as text, so ``"2"`` is read as the number a schema of ``type: integer`` asks for), the
  headers it requires, and headers it does not declare;
* **key** — against the Kafka message binding's ``key`` schema, when there is one;
* **correlation id** — a value must be at the declared ``location``;
* **payload** — against the payload schema, in the language ``schemaFormat`` names: JSON Schema
  (the engine's validator, in the ``provider`` or ``consumer`` reading of SCT-2.3), Avro and
  Protobuf (:mod:`app.contract_check_payload_formats`). A payload in any other language, or one
  whose schema cannot be used, is ``unchecked`` with the reason.

A message is reported with an operation-shaped reference (:class:`MessageRef`), so reports,
ignore rules and coverage read it like an HTTP operation: ``method`` is ``MESSAGE``, ``path`` is
the channel's address and ``operationId`` the message's key.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .asyncapi_payload_compatibility import (
    AVRO,
    JSON_SCHEMA,
    PROTOBUF,
    payload_of,
    schema_family,
    schema_format_identity,
)
from .contract_check_common import CheckRun
from .contract_check_findings import Finding, Unchecked
from .contract_check_payload_formats import (
    PayloadProblem,
    PayloadUnusableError,
    ProtoCompiler,
    check_avro_payload,
    check_protobuf_payload,
)
from .contract_check_resolve import (
    OUTCOME_AMBIGUOUS,
    OUTCOME_MATCHED,
    SOURCE_HINT,
    SOURCE_REQUEST,
    OperationRef,
    Resolution,
)
from .contract_exchange import PROTOCOL_MESSAGE, body_bytes, is_json_media_type, media_type
from .openapi_request_rules import text_readings
from .pact_asyncapi_index import AsyncApiIndex, AsyncApiMessage
from .pact_oas_schema import REQUEST, RESPONSE, ProviderSchemas, pointer_tokens

__all__ = [
    "METHOD_MESSAGE",
    "OUTCOME_NO_CHANNEL",
    "OUTCOME_NO_MESSAGE",
    "MessageCheck",
    "MessageChecker",
    "MessageRef",
    "is_asyncapi_document",
    "is_message_exchange",
]

#: No channel of the version has the message's address or id (or the version has no channels).
OUTCOME_NO_CHANNEL = "no-channel"
#: The channel declares no message with the message's ``messageId``.
OUTCOME_NO_MESSAGE = "no-message"

#: The ``method`` of a message reference, where an HTTP operation has its HTTP method.
METHOD_MESSAGE = "message"

PROVIDER = "provider"
CONSUMER = "consumer"

#: ``$message.header#/pointer`` or ``$message.payload#/pointer`` (an AsyncAPI runtime expression).
_LOCATION = re.compile(r"^\$message\.(header|payload)#(/.*)?$")

#: Header names that state the payload's media type rather than being application headers.
_CONTENT_TYPE_HEADERS = ("content-type", "contenttype")


def is_message_exchange(exchange: Mapping[str, Any]) -> bool:
    """Whether an exchange is an event message (``protocol: message``).

    Args:
        exchange: A normalized exchange.

    Returns:
        True for a message exchange.
    """
    return exchange.get("protocol") == PROTOCOL_MESSAGE


def is_asyncapi_document(document: Any) -> bool:
    """Whether a value is an AsyncAPI 2.x or 3.x document.

    Args:
        document: A parsed document.

    Returns:
        True when it has an ``asyncapi`` version of major 2 or 3.
    """
    version = document.get("asyncapi") if isinstance(document, Mapping) else None
    return isinstance(version, str) and version.strip().split(".", 1)[0] in ("2", "3")


@dataclass(frozen=True)
class MessageRef(OperationRef):
    """One message of an AsyncAPI document, shaped like an operation.

    ``method`` is :data:`METHOD_MESSAGE`, ``path`` the channel's address (its id when it has
    none), ``pointer`` where the channel lists the message and ``operation_id`` the message's key.

    Attributes:
        channel: The channel's id.
        message: The message's key on the channel.
        action: ``send``, ``receive`` or ``None`` — what the application does with the message.
    """

    channel: str = ""
    message: str = ""
    action: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """The JSON form used in reports.

        Returns:
            The operation form (``operationId``, ``method``, ``path``, ``pointer``) plus
            ``protocol: "message"``, ``channel``, ``message`` and ``action``.
        """
        return {
            **super().to_dict(),
            "protocol": PROTOCOL_MESSAGE,
            "channel": self.channel,
            "message": self.message,
            "action": self.action,
        }


@dataclass
class MessageCheck:
    """The check of one message.

    Attributes:
        mode: ``provider`` or ``consumer``.
        findings: What does not fit, in deterministic order.
        unchecked: The parts that could not be checked.
        checked: The parts that were (``content-type``, ``header``, ``key``, ``body``).
    """

    mode: str = PROVIDER
    findings: List[Finding] = field(default_factory=list)
    unchecked: List[Unchecked] = field(default_factory=list)
    checked: List[str] = field(default_factory=list)


def _mapping(value: Any) -> Dict[str, Any]:
    """A mapping as a dict; anything else as an empty one."""
    return dict(value) if isinstance(value, Mapping) else {}


def _escape(token: Any) -> str:
    """A JSON Pointer reference token."""
    return str(token).replace("~", "~0").replace("/", "~1")


def _ref_of(message: AsyncApiMessage) -> MessageRef:
    """The report reference of an indexed message."""
    return MessageRef(
        method=METHOD_MESSAGE,
        path=message.address or message.channel,
        pointer=message.pointer,
        operation_id=message.key,
        channel=message.channel,
        message=message.key,
        action=message.action,
    )


def _names(messages: Sequence[AsyncApiMessage]) -> str:
    """Messages as ``'key' on 'channel'`` text, for a reason."""
    return ", ".join(f"'{message.key}' on '{message.channel}'" for message in messages)


def _json_payload(body: Mapping[str, Any]) -> Tuple[bool, Any]:
    """A payload body as a JSON value.

    Args:
        body: The exchange body (``json``, ``text`` or ``base64``).

    Returns:
        ``(True, value)``, or ``(False, None)`` when the body is not JSON.
    """
    if "json" in body:
        return True, body["json"]
    try:
        return True, json.loads(body_bytes(body).decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return False, None


def _value_at(value: Any, pointer: str) -> Tuple[bool, Any]:
    """Read a JSON Pointer inside a value.

    Args:
        value: The JSON value.
        pointer: The pointer (empty for the value itself).

    Returns:
        ``(True, found)`` or ``(False, None)``.
    """
    current = value
    for token in pointer_tokens(pointer):
        if isinstance(current, dict) and token in current:
            current = current[token]
        elif isinstance(current, list) and token.isdigit() and int(token) < len(current):
            current = current[int(token)]
        else:
            return False, None
    return True, current


class MessageChecker:
    """Resolves and checks messages against one AsyncAPI document.

    Build it once per document and check any number of messages; the document is never mutated.
    """

    def __init__(self, document: Mapping[str, Any], *, proto_compiler: Optional[ProtoCompiler] = None) -> None:
        """Prepare a document.

        Args:
            document: The parsed AsyncAPI 2.x or 3.x document.
            proto_compiler: Compiles a Protobuf payload's ``.proto`` text (tests inject a fake;
                default ``buf``).
        """
        self.document: Dict[str, Any] = dict(document)
        self.schemas = ProviderSchemas(self.document, asyncapi=True)
        self.index = AsyncApiIndex(self.document, self.schemas.index)
        self.proto_compiler = proto_compiler
        self._by_pointer: Dict[str, AsyncApiMessage] = {message.pointer: message for message in self.index.messages}

    # -----------------------------------------------------------------------------------------
    # The document's messages
    # -----------------------------------------------------------------------------------------

    def messages(self) -> List[MessageRef]:
        """Every message the document declares, in document order (for coverage).

        Returns:
            One reference per message listing.
        """
        return [_ref_of(message) for message in self.index.messages]

    # -----------------------------------------------------------------------------------------
    # Resolution
    # -----------------------------------------------------------------------------------------

    def resolve(self, exchange: Mapping[str, Any], *, mode: str = PROVIDER) -> Resolution:
        """Land one message exchange on a message of the document.

        Args:
            exchange: A normalized ``protocol: message`` exchange.
            mode: The reading used when candidates are told apart by the payload.

        Returns:
            The resolution: ``matched`` with a :class:`MessageRef`, or ``no-channel``,
            ``no-message`` or ``ambiguous`` with the reason (and the candidates).
        """
        message = _mapping(exchange.get("message"))
        channel = message.get("channel")
        wanted = message.get("messageId")
        source = SOURCE_HINT if wanted else SOURCE_REQUEST
        if not self.index.messages:
            return Resolution(OUTCOME_NO_CHANNEL, "The spec declares no messages on any channel.", source=source)
        if channel:
            candidates = self.index.on_channel(str(channel))
            if not candidates:
                return Resolution(
                    OUTCOME_NO_CHANNEL,
                    f"No channel of the spec has the id or an address matching '{channel}'.",
                    source=source,
                    path=str(channel),
                )
        else:
            candidates = list(self.index.messages)
        if wanted:
            named = [candidate for candidate in candidates if str(wanted).strip().lower() in candidate.names]
            if not named:
                where = f"Channel '{channel}'" if channel else "The spec"
                return Resolution(
                    OUTCOME_NO_MESSAGE,
                    f"{where} declares no message called '{wanted}'; it declares {_names(candidates[:8])}.",
                    source=source,
                    candidates=tuple(_ref_of(candidate) for candidate in candidates[:8]),
                    path=str(channel) if channel else None,
                )
            candidates = named
        how = "its messageId" if wanted else "its channel"
        if len(candidates) > 1:
            correlated = [candidate for candidate in candidates if self._correlates(candidate, message)]
            if correlated:
                candidates, how = correlated, "its correlation id"
        if len(candidates) > 1 and isinstance(message.get("payload"), Mapping):
            fitting = [candidate for candidate in candidates if self._payload_fits(candidate, message, mode)]
            if len(fitting) == 1:
                candidates, how = fitting, "its payload, which fits this message only"
        if len(candidates) == 1:
            chosen = candidates[0]
            return Resolution(
                OUTCOME_MATCHED,
                f"Matched message '{chosen.key}' on channel '{chosen.channel}' by {how}.",
                source=source,
                operation=_ref_of(chosen),
                path=str(channel) if channel else None,
            )
        return Resolution(
            OUTCOME_AMBIGUOUS,
            f"{len(candidates)} messages could be this one ({_names(candidates[:8])}), and neither the correlation "
            "id nor the payload tells them apart; name one with `messageId`"
            + ("." if channel else ", or give the `channel`."),
            source=source,
            candidates=tuple(_ref_of(candidate) for candidate in candidates[:8]),
            path=str(channel) if channel else None,
        )

    def _correlation(self, target: AsyncApiMessage, message: Mapping[str, Any]) -> Tuple[Optional[str], bool, Any]:
        """Read a declared message's correlation id out of a recorded message.

        Args:
            target: The declared message.
            message: The exchange's ``message``.

        Returns:
            ``(location, found, value)``: the declared ``location`` (``None`` when the message
            declares no readable one), whether the recorded message holds a value there, and it.
        """
        node, _ = self.schemas.index.resolve_reference(target.node.get("correlationId"))
        location = node.get("location") if isinstance(node, Mapping) else None
        parsed = _LOCATION.match(location.strip()) if isinstance(location, str) else None
        if parsed is None:
            return None, False, None
        part, pointer = parsed.group(1), parsed.group(2) or ""
        if part == "header":
            headers = {str(pair.get("name")): pair.get("value") for pair in message.get("headers") or []}
            found, value = _value_at(headers, pointer)
        else:
            body = message.get("payload")
            readable, payload = _json_payload(body) if isinstance(body, Mapping) else (False, None)
            found, value = _value_at(payload, pointer) if readable else (False, None)
        return str(location).strip(), found, value

    def _correlates(self, target: AsyncApiMessage, message: Mapping[str, Any]) -> bool:
        """Whether a recorded message carries the correlation id a declared message asks for."""
        location, found, value = self._correlation(target, message)
        if location is None or not found:
            return False
        named = message.get("correlationId")
        return named is None or str(value) == str(named)

    def _payload_fits(self, target: AsyncApiMessage, message: Mapping[str, Any], mode: str) -> bool:
        """Whether a recorded payload fits a declared message's payload with nothing left unchecked."""
        run = _Run(self, {"message": {"payload": message.get("payload"), "headers": []}}, target, mode)
        run.check_payload()
        return not run.findings and not run.unchecked

    # -----------------------------------------------------------------------------------------
    # The check
    # -----------------------------------------------------------------------------------------

    def check(self, exchange: Mapping[str, Any], resolution: Resolution, *, mode: str = PROVIDER) -> MessageCheck:
        """Check one message against the message it resolved to.

        Args:
            exchange: A normalized ``protocol: message`` exchange.
            resolution: Its resolution, from :meth:`resolve`.
            mode: ``provider`` (the message must satisfy the schema) or ``consumer`` (only what
                the message carries is checked: a missing required field is not a finding).

        Returns:
            The check. An unresolved message is unchecked.

        Raises:
            ValueError: When ``mode`` is neither ``provider`` nor ``consumer``.
        """
        if mode not in (PROVIDER, CONSUMER):
            raise ValueError(f"mode must be one of {PROVIDER}, {CONSUMER}, not {mode!r}")
        target = self._by_pointer.get(resolution.operation.pointer) if resolution.operation is not None else None
        if not resolution.resolved or target is None:
            return MessageCheck(mode=mode, unchecked=[Unchecked("message", "", resolution.reason)])
        return _Run(self, exchange, target, mode).run()


class _Run(CheckRun):
    """The check of one message: content type, headers, key, correlation id, payload."""

    def __init__(
        self, checker: MessageChecker, exchange: Mapping[str, Any], target: AsyncApiMessage, mode: str
    ) -> None:
        """Bind a recorded message to the declared one.

        Args:
            checker: The document's checker.
            exchange: The exchange.
            target: The declared message.
            mode: The reading.
        """
        super().__init__(checker.schemas, lambda pointer: pointer)
        self.checker = checker
        self.message = _mapping(exchange.get("message"))
        self.target = target
        self.mode = mode
        self.side = REQUEST if mode == PROVIDER else RESPONSE
        self.headers: List[Tuple[int, str, str]] = [
            (position, str(pair.get("name")), str(pair.get("value")))
            for position, pair in enumerate(self.message.get("headers") or [])
        ]
        self.body_noun = "the payload"

    def run(self) -> MessageCheck:
        """Run every check of the message.

        Returns:
            The check.
        """
        self.check_content_type()
        self.check_headers()
        self.check_key()
        self.check_correlation()
        self.check_payload()
        return MessageCheck(
            mode=self.mode,
            findings=self.sorted_findings(),
            unchecked=self.sorted_unchecked(),
            checked=self.checked,
        )

    # -----------------------------------------------------------------------------------------
    # Content type
    # -----------------------------------------------------------------------------------------

    def _stated_content_type(self) -> Tuple[Optional[str], str]:
        """The media type the recorded message states, and where it states it."""
        body = _mapping(self.message.get("payload"))
        if isinstance(body.get("contentType"), str):
            return media_type(body["contentType"]), "/message/payload/contentType"
        for position, name, value in self.headers:
            if name.lower() in _CONTENT_TYPE_HEADERS:
                return media_type(value), f"/message/headers/{position}/value"
        return None, "/message/payload"

    def check_content_type(self) -> None:
        """Check the payload's media type against the one the message declares."""
        stated, where = self._stated_content_type()
        declared = self.checker.index.content_type(self.target)
        if stated is None or declared is None:
            return
        self.mark("content-type")
        if stated != declared:
            written = "contentType" in self.target.node
            self.add(
                "message.content-type.undeclared",
                f"the message's content type '{stated}' is not the one '{self.target.key}' declares",
                where,
                f"{self.target.resolved}/contentType" if written else "/defaultContentType",
                expected=declared,
                actual=stated,
            )

    # -----------------------------------------------------------------------------------------
    # Headers, key, correlation id
    # -----------------------------------------------------------------------------------------

    def check_headers(self) -> None:
        """Check the headers against the message's ``headers`` schema."""
        application = [entry for entry in self.headers if entry[1].lower() not in _CONTENT_TYPE_HEADERS]
        if not isinstance(self.target.node.get("headers"), Mapping):
            if application:
                self.skip(
                    "header",
                    "/message/headers",
                    f"'{self.target.key}' declares no headers, so the message's headers were not checked",
                    self.target.resolved,
                )
            return
        self.mark("header")
        site = self.schemas.follow(f"{self.target.resolved}/headers")
        seen: List[str] = []
        for position, name, value in application:
            seen.append(name)
            where = f"/message/headers/{position}"
            found, reason = self.schemas.descend(site, [name])
            if found is None and reason == "composition":
                self.skip("header", where, f"header '{name}' is described by a combination of schemas", site)
            elif found is None:
                self.add(
                    "message.header.undeclared",
                    f"the message carries header '{name}', which '{self.target.key}' does not declare",
                    where,
                    site,
                    actual=name,
                )
            else:
                problems = self.validate_readings(self.side, found, text_readings(value, self.types(found)))
                if problems is None:
                    self.skip("header", where, f"the schema of header '{name}' could not be evaluated", found)
                    continue
                for problem in problems[:1]:
                    self.add(
                        "message.header.schema",
                        f"header '{name}' does not satisfy its schema ({problem.keyword}): {problem.message}",
                        f"{where}/value",
                        self.schemas.locate(found, pointer_tokens(problem.schema_pointer)),
                        expected=problem.expected,
                        actual=value,
                        keyword=problem.keyword,
                    )
        required = self.schemas.node(f"{site}/required")
        missing = [str(name) for name in (required if isinstance(required, list) else []) if str(name) not in seen]
        if missing and self.mode == PROVIDER:
            names = ", ".join(f"'{name}'" for name in missing)
            self.add(
                "message.header.required",
                f"the message leaves out header {names}, which '{self.target.key}' requires",
                "/message/headers",
                f"{site}/required",
                expected=missing,
            )

    def check_key(self) -> None:
        """Check the record key against the Kafka message binding's ``key`` schema."""
        key = self.message.get("key")
        bindings, _ = self.index.resolve_reference(self.target.node.get("bindings"))
        kafka = _mapping(_mapping(bindings).get("kafka"))
        if not isinstance(key, str) or not isinstance(kafka.get("key"), Mapping):
            return
        site = self.schemas.follow(f"{self.target.resolved}/bindings/kafka/key")
        problems = self.validate_readings(self.side, site, text_readings(key, self.types(site)))
        if problems is None:
            self.skip("key", "/message/key", "the key's schema could not be evaluated", site)
            return
        self.mark("key")
        for problem in problems[:1]:
            self.add(
                "message.key.schema",
                f"the message key does not satisfy its schema ({problem.keyword}): {problem.message}",
                "/message/key",
                self.schemas.locate(site, pointer_tokens(problem.schema_pointer)),
                expected=problem.expected,
                actual=key,
                keyword=problem.keyword,
            )

    def check_correlation(self) -> None:
        """Check that the message carries a value where its correlation id is declared."""
        location, found, _ = self.checker._correlation(self.target, self.message)
        if location is None:
            return
        part = "payload" if location.startswith("$message.payload") else "header"
        if part == "payload" and not isinstance(self.message.get("payload"), Mapping):
            return  # No payload was recorded: the payload check says so.
        self.mark("correlation-id")
        if not found:
            self.add(
                "message.correlation-id.missing",
                f"the message carries no correlation id at {location}, where '{self.target.key}' declares it",
                "/message/payload" if part == "payload" else "/message/headers",
                f"{self.target.resolved}/correlationId",
                expected=location,
            )

    # -----------------------------------------------------------------------------------------
    # Payload
    # -----------------------------------------------------------------------------------------

    def _payload_site(self) -> Tuple[str, Any, Any]:
        """Where the payload schema is, its language and the schema itself.

        Returns:
            ``(pointer, schemaFormat, schema)`` — the pointer of the schema in the document (the
            ``schema`` of an AsyncAPI 3 Multi Format Schema Object, else the ``payload``).
        """
        site = f"{self.target.resolved}/payload"
        payload, real = self.index.resolve_reference(self.target.node.get("payload"))
        schema_format, schema = payload_of({**self.target.node, "payload": payload})
        if isinstance(payload, Mapping) and "schemaFormat" in payload and "schema" in payload:
            site = f"{real or site}/schema"
            schema, inner = self.index.resolve_reference(schema)
            site = inner or site
        elif real is not None:
            site = real
        return site, schema_format, schema

    def check_payload(self) -> None:
        """Check the payload against the message's payload schema, in the schema's own language."""
        body = self.message.get("payload")
        where = "/message/payload"
        if "payload" not in self.target.node:
            if isinstance(body, Mapping):
                self.skip("body", where, f"'{self.target.key}' declares no payload", self.target.resolved)
            return
        site, schema_format, schema = self._payload_site()
        if not isinstance(body, Mapping):
            self.mark("body")
            if self.mode == PROVIDER:
                self.add(
                    "message.payload.missing",
                    f"the message has no payload, but '{self.target.key}' declares one",
                    "/message",
                    site,
                )
            return
        family = schema_family(schema_format)
        if family == JSON_SCHEMA:
            self._check_json_schema(body, site)
        elif family in (AVRO, PROTOBUF):
            self._check_other_format(body, site, family, schema)
        else:
            self.skip(
                "body",
                where,
                f"the payload of '{self.target.key}' is written in '{schema_format_identity(schema_format)}', "
                "which a check does not read",
                site,
            )

    def _check_json_schema(self, body: Mapping[str, Any], site: str) -> None:
        """Validate a JSON payload against a JSON Schema payload schema."""
        stated, _ = self._stated_content_type()
        effective = stated or self.checker.index.content_type(self.target)
        if "json" not in body and effective is not None and not is_json_media_type(effective):
            self.skip("body", "/message/payload", f"the payload is '{effective}', which is not JSON", site)
            return
        readable, value = _json_payload(body)
        form = next(key for key in ("json", "text", "base64") if key in body)
        where = f"/message/payload/{form}"
        if not readable:
            self.skip("body", where, "the payload is not valid JSON, so it was not checked", site)
            return
        outcome = self.schemas.validate(self.side, site, value)
        if outcome is None:
            self.skip("body", where, "the payload's schema could not be evaluated", site)
            return
        self.mark("body")
        for finding in outcome[0]:
            self._add_payload_problem(
                PayloadProblem(
                    finding.pointer,
                    finding.keyword,
                    f"does not satisfy its schema ({finding.keyword}): {finding.message}",
                    self.schemas.locate(site, pointer_tokens(finding.schema_pointer)),
                    finding.expected,
                    finding.actual,
                ),
                where,
                inside=form == "json",
            )

    def _check_other_format(self, body: Mapping[str, Any], site: str, family: str, schema: Any) -> None:
        """Check a payload against an Avro or Protobuf payload schema."""
        form = next(key for key in ("json", "text", "base64") if key in body)
        where = f"/message/payload/{form}"
        try:
            if family == AVRO:
                problems = check_avro_payload(schema, body, complete=self.mode == PROVIDER)
            else:
                problems = check_protobuf_payload(schema, self.target.names, body, compiler=self.checker.proto_compiler)
        except PayloadUnusableError as exc:
            self.skip("body", where, f"{exc}", site)
            return
        self.mark("body")
        for problem in problems:
            located = PayloadProblem(
                problem.pointer,
                problem.keyword,
                problem.message,
                f"{site}{problem.schema_pointer}" if family == AVRO else site,
                problem.expected,
                problem.actual,
            )
            self._add_payload_problem(located, where, inside=form == "json")

    def _add_payload_problem(self, problem: PayloadProblem, where: str, *, inside: bool) -> None:
        """Record one payload problem as a ``message.payload.schema`` finding.

        Args:
            problem: The problem (its ``schema_pointer`` already in the document's pointers).
            where: JSON Pointer of the payload in the exchange.
            inside: Whether ``where`` can be extended with the problem's pointer.
        """
        at = f" at {problem.pointer}" if problem.pointer else ""
        self.add(
            "message.payload.schema",
            f"{self.body_noun}{at} {problem.message}",
            f"{where}{problem.pointer}" if inside else where,
            problem.schema_pointer,
            expected=problem.expected,
            actual=problem.actual,
            keyword=problem.keyword,
        )
