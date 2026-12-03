"""Check a unary gRPC call against protobuf descriptors — SCT-8.3 (#7420). Pure.

Protobuf is forgiving on the wire: a field that was renumbered or retyped still decodes, into the
wrong place or into nothing. An exchange with ``protocol: grpc`` (SCT-1.3) is one unary call — the
service and method, the request and reply messages, their metadata and the status. This module lands
it on a method of the version's descriptors and checks both messages against their types.

**The descriptors** (:class:`GrpcSource`) are the ones the version was imported from: the protobuf
importer keeps the compiled ``FileDescriptorSet`` on the canonical model in its text form. Nothing is
re-derived from the model, which would lose presence, maps and JSON names. Descriptors that cannot be
built leave every call ``unchecked`` with the reason.

**Resolution** (:meth:`GrpcChecker.resolve`): ``matched``; ``no-descriptors`` (the caller's outcome
for a version without usable ones); ``no-service``; ``no-method``; ``ambiguous`` (a short service name
several packages declare); ``unsupported`` (a streaming method, which one request and one reply cannot
express). Only ``matched`` is checked; the others are ``unchecked`` with their reason.

**The check** (:meth:`GrpcChecker.check`) reports the ``grpc.*`` rule codes of
:mod:`app.contract_check_findings`. A message is read in either encoding:

* **JSON** — the proto3 JSON mapping, as ``google.protobuf.json_format`` reads it, field by field so
  that every problem is located: a name the type does not declare (or reserves), a value that does
  not fit its type, two members of one ``oneof``;
* **base64** — the wire format (a 5-byte gRPC frame prefix is skipped): bytes that do not decode,
  numbers the type does not declare (or reserves), and a declared number sent with another wire type.
  Changes that keep the wire type (``int32`` → ``int64``, ``string`` → ``bytes``) leave no trace there.

Both encodings then get the same checks: fields the language requires (proto2 ``required``, Editions
``LEGACY_REQUIRED``), fields required by convention (Protovalidate's ``required`` on a field or a
``oneof``; the severity depends on the profile) and enum numbers the enum does not declare.

Descriptors say nothing about metadata, so metadata is reported as an unchecked part. Descriptors
have no JSON Pointers either, so a finding's spec pointer is a path through their parts:
``/messages/acme.v1.Order/fields/order_id``.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple

from google.protobuf import descriptor_pb2, descriptor_pool, json_format, message_factory, text_format
from google.protobuf.message import DecodeError, Error
from google.protobuf.unknown_fields import UnknownFieldSet

from .contract_check_findings import Finding, Unchecked, sort_findings
from .contract_check_message import CONSUMER, PROVIDER, _escape, _json_payload
from .contract_check_payload_formats import _json_type
from .contract_check_resolve import (
    OUTCOME_AMBIGUOUS,
    OUTCOME_MATCHED,
    OUTCOME_NO_METHOD,
    OperationRef,
    Resolution,
)
from .contract_exchange import PROTOCOL_GRPC
from .proto_normalizer import default_json_name
from .proto_validate import ONEOFS_REQUIRED_EXTRA_KEY, is_protovalidate_required

__all__ = [
    "GRPC_SOURCE_FORMATS",
    "NO_GRPC_DESCRIPTORS",
    "OUTCOME_NO_DESCRIPTORS",
    "OUTCOME_NO_SERVICE",
    "OUTCOME_UNSUPPORTED",
    "GrpcCheck",
    "GrpcChecker",
    "GrpcRef",
    "GrpcSource",
    "grpc_checker",
    "grpc_source_of_model",
    "is_grpc_exchange",
]

#: The version has no protobuf descriptors to check the call against, or none that can be built.
OUTCOME_NO_DESCRIPTORS = "no-descriptors"
#: No service of the descriptors has the call's name.
OUTCOME_NO_SERVICE = "no-service"
#: The method streams.
OUTCOME_UNSUPPORTED = "unsupported"

#: Why a version that is not protobuf leaves a call unchecked, in one sentence.
NO_GRPC_DESCRIPTORS = "This version has no protobuf descriptors, so a gRPC call cannot be checked against it."

#: Source formats whose versions are protobuf: they are readable even when they declare no HTTP paths.
GRPC_SOURCE_FORMATS = frozenset({"protobuf", "grpc", "connectrpc"})

#: The most findings one message reports, so a long list stays readable.
_MAX_FINDINGS = 100

#: How deep messages may nest — protobuf's own limit.
_MAX_DEPTH = 100

_ANY = "google.protobuf.Any"

#: Well-known types with a JSON form of their own: one value, judged whole by the JSON parser.
_WELL_KNOWN = frozenset(
    f"google.protobuf.{name}"
    for name in (
        "Timestamp Duration FieldMask Struct Value ListValue StringValue BytesValue BoolValue "
        "Int32Value UInt32Value Int64Value UInt64Value FloatValue DoubleValue"
    ).split()
)

#: Well-known types whose JSON form may be ``null`` (elsewhere ``null`` means "not set").
_NULLABLE = frozenset({"google.protobuf.Value"})

_BASE64 = re.compile(r"^[A-Za-z0-9+/_-]*={0,2}$")

_FD = descriptor_pb2.FieldDescriptorProto

#: What the JSON parser raises for a value that does not fit, its own error and the runtime's alike.
_JSON_ERRORS = (json_format.ParseError, Error, RecursionError, TypeError, ValueError, AttributeError)

#: The wire type numbers as people call them.
_WIRE_TYPES = {0: "varint", 1: "64-bit", 2: "length-delimited", 3: "group", 5: "32-bit"}


class DescriptorsUnusableError(Exception):
    """Descriptors that cannot be built; the message is the reason, as one clause."""


def is_grpc_exchange(exchange: Mapping[str, Any]) -> bool:
    """Whether an exchange is a gRPC call (``protocol: grpc``).

    Args:
        exchange: A normalized exchange.

    Returns:
        True for a gRPC exchange.
    """
    return exchange.get("protocol") == PROTOCOL_GRPC


# =============================================================================================
# The descriptors
# =============================================================================================


@dataclass(frozen=True)
class GrpcSource:
    """The descriptors of a version, or why there are none.

    Attributes:
        descriptor_set: The compiled files (custom options left out), or ``None``.
        required: Message type → its fields Protovalidate declares ``required``.
        required_oneofs: Message type → its oneofs Protovalidate declares ``required``.
        reason: Why ``descriptor_set`` is ``None``, as one clause.
    """

    descriptor_set: Optional[descriptor_pb2.FileDescriptorSet] = None
    required: Mapping[str, Tuple[str, ...]] = field(default_factory=dict)
    required_oneofs: Mapping[str, Tuple[str, ...]] = field(default_factory=dict)
    reason: Optional[str] = None


def grpc_source_of_model(api: Any) -> Optional[GrpcSource]:
    """The descriptors of a canonical model, or ``None`` when it was not imported from protobuf.

    Args:
        api: The revision's canonical model.

    Returns:
        The descriptors the protobuf importer keeps on the model, with the fields required by
        convention, which the importer reads before custom options are dropped. A source with a
        ``reason`` when they are missing or unreadable.
    """
    raw = getattr(api, "raw", None)
    text = raw.get("descriptor_set") if isinstance(raw, Mapping) else None
    if not isinstance(text, str):
        if getattr(api, "format", None) in GRPC_SOURCE_FORMATS:
            return GrpcSource(reason="the version's source carries no compiled descriptors")
        return None
    try:
        # Custom options are written as extensions this pool does not know; no check reads them here.
        parsed = text_format.Parse(
            text, descriptor_pb2.FileDescriptorSet(), allow_unknown_extension=True, allow_unknown_field=True
        )
    except text_format.ParseError as exc:
        return GrpcSource(reason=f"the version's compiled descriptors are not readable ({exc})")
    required: Dict[str, Tuple[str, ...]] = {}
    oneofs: Dict[str, Tuple[str, ...]] = {}
    for type_ in api.types:
        fields = tuple(item.name for item in type_.fields if is_protovalidate_required(item))
        if fields:
            required[type_.key] = fields
        if type_.extras.get(ONEOFS_REQUIRED_EXTRA_KEY):
            oneofs[type_.key] = tuple(type_.extras[ONEOFS_REQUIRED_EXTRA_KEY])
    return GrpcSource(descriptor_set=parsed, required=required, required_oneofs=oneofs)


def _build_pool(descriptor_set: descriptor_pb2.FileDescriptorSet) -> descriptor_pool.DescriptorPool:
    """Load files into a pool of their own, each after the files it imports.

    Args:
        descriptor_set: The compiled files.

    Returns:
        The pool.

    Raises:
        DescriptorsUnusableError: A file does not load (a missing import, a broken reference).
    """
    files = {item.name: item for item in descriptor_set.file}
    pool = descriptor_pool.DescriptorPool()
    added: Set[str] = set()

    def add(name: str) -> None:
        if name in added or name not in files:
            return
        added.add(name)
        for dependency in files[name].dependency:
            add(dependency)
        pool.Add(files[name])

    try:
        for name in files:
            add(name)
        for item in descriptor_set.file:  # Files are linked lazily: look every service up now.
            for service in item.service:
                found = pool.FindServiceByName(f"{item.package}.{service.name}" if item.package else service.name)
                for method in found.methods:
                    _ = (method.input_type.full_name, method.output_type.full_name)
    except Exception as exc:  # noqa: BLE001 - protobuf raises TypeError, KeyError and others here
        raise DescriptorsUnusableError(f"the protobuf descriptors do not load ({exc})") from exc
    return pool


# =============================================================================================
# References and results
# =============================================================================================


@dataclass(frozen=True)
class GrpcRef(OperationRef):
    """One method, shaped like an operation.

    ``method`` is ``grpc``, ``path`` the procedure path (``/acme.v1.Orders/GetOrder``),
    ``operation_id`` the fully-qualified method (``acme.v1.Orders.GetOrder``) and ``pointer`` its
    place in the descriptors.

    Attributes:
        service: The fully-qualified service.
        rpc: The method's name.
    """

    service: str = ""
    rpc: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """The JSON form used in reports.

        Returns:
            The operation form (``operationId``, ``method``, ``path``, ``pointer``) plus
            ``protocol: "grpc"``, ``service`` and ``rpc``.
        """
        return {**super().to_dict(), "protocol": PROTOCOL_GRPC, "service": self.service, "rpc": self.rpc}


@dataclass
class GrpcCheck:
    """The check of one gRPC call.

    Attributes:
        mode: ``provider`` or ``consumer`` (how the reply was read).
        findings: What does not fit, in deterministic order.
        unchecked: The parts that could not be checked.
        checked: The parts that were (``request``, ``response``).
    """

    mode: str = PROVIDER
    findings: List[Finding] = field(default_factory=list)
    unchecked: List[Unchecked] = field(default_factory=list)
    checked: List[str] = field(default_factory=list)


def _ref(method: Any) -> GrpcRef:
    """The reference of a method descriptor."""
    service = method.containing_service.full_name
    return GrpcRef(
        method=PROTOCOL_GRPC,
        path=f"/{service}/{method.name}",
        pointer=f"/services/{service}/methods/{method.name}",
        operation_id=method.full_name,
        service=service,
        rpc=method.name,
    )


def _streams(method: Any) -> Optional[str]:
    """How a method streams (``server``, ``client``, ``bidirectional``), or ``None`` for a unary one."""
    if method.client_streaming and method.server_streaming:
        return "bidirectional"
    return "client" if method.client_streaming else "server" if method.server_streaming else None


# =============================================================================================
# The checker
# =============================================================================================


class GrpcChecker:
    """Resolves and checks gRPC calls against one set of descriptors.

    Build it once per version and check any number of calls.
    """

    def __init__(self, source: GrpcSource) -> None:
        """Load the descriptors.

        Args:
            source: The version's descriptors.

        Raises:
            DescriptorsUnusableError: When there are none, or they do not load.
        """
        if source.descriptor_set is None:
            raise DescriptorsUnusableError(source.reason or "the version has no protobuf descriptors")
        self.source = source
        self.pool = _build_pool(source.descriptor_set)
        self._services: Dict[str, Any] = {}
        for item in source.descriptor_set.file:
            for service in item.service:
                name = f"{item.package}.{service.name}" if item.package else service.name
                self._services[name] = self.pool.FindServiceByName(name)
        self._reserved: Dict[str, descriptor_pb2.DescriptorProto] = {}

    def methods(self) -> List[GrpcRef]:
        """Every unary method, for coverage. Streaming methods are left out: no call can reach them.

        Returns:
            One reference per method, in descriptor order.
        """
        return [_ref(method) for item in self._services.values() for method in item.methods if not _streams(method)]

    def declaration(self, descriptor: Any) -> descriptor_pb2.DescriptorProto:
        """A message type as it was declared, for its reserved and extension ranges.

        Args:
            descriptor: The message descriptor.

        Returns:
            The ``DescriptorProto`` (kept, since a repeated message asks for it every time).
        """
        if descriptor.full_name not in self._reserved:
            proto = descriptor_pb2.DescriptorProto()
            descriptor.CopyToProto(proto)
            self._reserved[descriptor.full_name] = proto
        return self._reserved[descriptor.full_name]

    def resolve(self, exchange: Mapping[str, Any]) -> Resolution:
        """Land one gRPC exchange on a method of the descriptors.

        Args:
            exchange: A normalized ``protocol: grpc`` exchange.

        Returns:
            The resolution: ``matched`` with a :class:`GrpcRef`, or ``no-service``, ``ambiguous``,
            ``no-method`` or ``unsupported`` with the reason.
        """
        operation = exchange.get("operation") or {}
        wanted, name = str(operation.get("service")), str(operation.get("method"))
        path = f"/{wanted}/{name}"
        services = [wanted] if wanted in self._services else [n for n in self._services if n.endswith(f".{wanted}")]
        if not services:
            declared = ", ".join(f"'{item}'" for item in list(self._services)[:8]) or "no service"
            return Resolution(
                OUTCOME_NO_SERVICE,
                f"The descriptors declare no service '{wanted}'; they declare {declared}.",
                path=path,
            )
        if len(services) > 1:
            return Resolution(
                OUTCOME_AMBIGUOUS,
                f"Several services are called '{wanted}' ({', '.join(services[:8])}); name one with its package.",
                path=path,
            )
        service = self._services[services[0]]
        method = service.methods_by_name.get(name)
        if method is None:
            return Resolution(
                OUTCOME_NO_METHOD,
                f"Service '{service.full_name}' declares no method '{name}'.",
                candidates=tuple(_ref(item) for item in list(service.methods)[:8]),
                path=path,
            )
        kind = _streams(method)
        if kind is not None:
            return Resolution(
                OUTCOME_UNSUPPORTED,
                f"unsupported: streaming — '{method.full_name}' is a {kind}-streaming method, which one request and "
                "one reply cannot express.",
                candidates=(_ref(method),),
                path=path,
            )
        return Resolution(OUTCOME_MATCHED, f"Matched method '{method.full_name}'.", operation=_ref(method), path=path)

    def check(self, exchange: Mapping[str, Any], resolution: Resolution, *, mode: str = PROVIDER) -> GrpcCheck:
        """Check one call against the method it resolved to.

        Args:
            exchange: A normalized ``protocol: grpc`` exchange.
            resolution: Its resolution, from :meth:`resolve`.
            mode: ``provider`` (the reply must be complete) or ``consumer`` (only what the reply
                carries is checked: a missing required field is not a finding).

        Returns:
            The check. An unresolved call is unchecked.

        Raises:
            ValueError: When ``mode`` is neither ``provider`` nor ``consumer``.
        """
        if mode not in (PROVIDER, CONSUMER):
            raise ValueError(f"mode must be one of {PROVIDER}, {CONSUMER}, not {mode!r}")
        ref = resolution.operation
        if not resolution.resolved or not isinstance(ref, GrpcRef):
            return GrpcCheck(mode=mode, unchecked=[Unchecked("call", "", resolution.reason)])
        method = self._services[ref.service].methods_by_name[ref.rpc]
        result = GrpcCheck(mode=mode)
        for side, descriptor in (("request", method.input_type), ("response", method.output_type)):
            part = exchange.get(side)
            if isinstance(part, Mapping):
                complete = side == "request" or mode == PROVIDER
                _Side(self, result, side, part, descriptor, ref, complete).run()
        result.findings = sort_findings(result.findings)
        result.unchecked.sort(key=lambda entry: (entry.exchange_pointer, entry.part, entry.reason))
        return result

    def check_message(self, type_name: str, value: Any, *, mode: str = PROVIDER) -> Optional[GrpcCheck]:
        """Check a bare JSON value against a message type, outside any call — SCT-9.10 (#7485).

        The value is read as a call's message is: in the proto3 JSON mapping, field by field, then
        for the fields the language or a convention requires and for undeclared enum numbers.

        Args:
            type_name: The fully-qualified message type (``acme.v1.Order``).
            value: The parsed JSON payload.
            mode: ``provider`` (required fields must be set) or ``consumer`` (only what the payload
                carries is checked).

        Returns:
            The check, with ``grpc.*`` findings whose pointers are into the payload; ``None`` when
            the descriptors declare no such message type.

        Raises:
            ValueError: When ``mode`` is neither ``provider`` nor ``consumer``.
        """
        if mode not in (PROVIDER, CONSUMER):
            raise ValueError(f"mode must be one of {PROVIDER}, {CONSUMER}, not {mode!r}")
        try:
            descriptor = self.pool.FindMessageTypeByName(type_name)
        except KeyError:
            return None
        result = GrpcCheck(mode=mode, checked=["payload"])
        ref = GrpcRef(method=PROTOCOL_GRPC, path="", pointer=f"/messages/{type_name}", operation_id=type_name)
        side = _Side(self, result, "payload", {}, descriptor, ref, mode == PROVIDER)
        side.noun, side.where, side.inside = "the payload", "", True
        side._walk_json(descriptor, value, "", 0)
        result.findings = sort_findings(result.findings)
        return result


def grpc_checker(source: Optional[GrpcSource]) -> Tuple[Optional[GrpcChecker], str]:
    """The checker of a version's descriptors.

    Args:
        source: The descriptors, or ``None`` for a version that is not protobuf.

    Returns:
        ``(checker, "")``, or ``(None, why calls cannot be checked, in one sentence)``.
    """
    if source is None:
        return None, NO_GRPC_DESCRIPTORS
    try:
        return GrpcChecker(source), ""
    except DescriptorsUnusableError as exc:
        return None, f"A gRPC call cannot be checked against this version: {exc}."


# =============================================================================================
# One side of a call
# =============================================================================================


def _is_repeated(descriptor: Any) -> bool:
    """Whether a field is repeated (maps included); ``label`` is read on protobuf < 5.30."""
    found = getattr(descriptor, "is_repeated", None)
    return bool(descriptor.label == _FD.LABEL_REPEATED if found is None else found)


def _is_required(descriptor: Any) -> bool:
    """Whether the language requires a field (proto2 ``required``, Editions ``LEGACY_REQUIRED``)."""
    found = getattr(descriptor, "is_required", None)
    return bool(descriptor.label == _FD.LABEL_REQUIRED if found is None else found)


def _is_map(descriptor: Any) -> bool:
    """Whether a field is a map."""
    return descriptor.message_type is not None and descriptor.message_type.GetOptions().map_entry


def _type_label(descriptor: Any) -> str:
    """A field's type as a ``.proto`` file writes it: ``int32``, ``repeated acme.v1.Line``, ``map<…>``."""
    if _is_map(descriptor):
        entry = descriptor.message_type.fields_by_name
        return f"map<{_type_label(entry['key'])}, {_type_label(entry['value'])}>"
    named = descriptor.message_type or descriptor.enum_type
    label = named.full_name if named is not None else _FD.Type.Name(descriptor.type).removeprefix("TYPE_").lower()
    return f"repeated {label}" if _is_repeated(descriptor) else label


def _field_site(descriptor: Any) -> str:
    """The spec pointer of a field."""
    return f"/messages/{descriptor.containing_type.full_name}/fields/{descriptor.name}"


def _unframed(data: bytes) -> Tuple[Optional[bytes], str]:
    """Take a gRPC length-prefixed frame off message bytes.

    A protobuf message never starts with the byte 0 or 1 (both would be a tag of field 0), so a frame
    prefix — a compressed flag and the length — cannot be mistaken for a message.

    Args:
        data: The recorded bytes.

    Returns:
        ``(message bytes, "")``, or ``(None, why)`` for a compressed frame.
    """
    if len(data) >= 5 and data[0] in (0, 1) and int.from_bytes(data[1:5], "big") == len(data) - 5:
        if data[0] == 1:
            return None, "the message is a compressed gRPC frame, whose encoding the call does not say"
        return data[5:], ""
    return data, ""


class _Side:
    """The check of the request or the reply of one call."""

    def __init__(
        self,
        checker: GrpcChecker,
        result: GrpcCheck,
        side: str,
        part: Mapping[str, Any],
        descriptor: Any,
        ref: GrpcRef,
        complete: bool,
    ) -> None:
        """Bind one side to its message type.

        Args:
            checker: The version's checker.
            result: The call's check, filled in place.
            side: ``request`` or ``response``.
            part: The exchange's side.
            descriptor: The side's message type.
            ref: The method.
            complete: Whether required fields must be set.
        """
        self.checker = checker
        self.result = result
        self.side = side
        self.part = part
        self.descriptor = descriptor
        self.ref = ref
        self.complete = complete
        self.noun = "the request message" if side == "request" else "the reply message"
        self.where = f"/{side}/body"
        self.inside = False
        self.count = 0

    # -- recording ----------------------------------------------------------------------------

    def add(self, code: str, pointer: str, message: str, site: str, expected: Any = None, actual: Any = None) -> None:
        """Record a finding at ``pointer`` inside the message (up to :data:`_MAX_FINDINGS`)."""
        self.count += 1
        if self.count > _MAX_FINDINGS:
            return
        at = f" at {pointer}" if pointer else ""
        self.result.findings.append(
            Finding.of(
                code,
                f"{self.noun}{at} {message}",
                exchange_pointer=f"{self.where}{pointer}" if self.inside else self.where,
                spec_pointer=site,
                expected=expected,
                actual=actual,
            )
        )

    def skip(self, part: str, pointer: str, reason: str, site: Optional[str] = None) -> None:
        """Record a part that could not be checked."""
        entry = Unchecked(part, pointer, reason, site)
        if entry not in self.result.unchecked:
            self.result.unchecked.append(entry)

    # -- the message --------------------------------------------------------------------------

    def run(self) -> None:
        """Check the side: its message, and that its metadata is not left unmentioned."""
        if self.part.get("headers"):
            reason = "protobuf descriptors declare no metadata, so it was not checked"
            self.skip("metadata", f"/{self.side}/headers", reason)
        body = self.part.get("body")
        status = self.part.get("status")
        if self.side == "response" and status != "OK":
            if isinstance(body, Mapping):
                self.skip("body", self.where, f"a call that ends with {status} has no reply message to check")
            return
        if not isinstance(body, Mapping):
            if self.side == "request":
                self.skip("body", "/request", "the request message was not recorded")
            elif self.complete:
                self.where = "/response"
                self.result.checked.append(self.side)
                self.add(
                    "grpc.message.missing", "", "is missing, and a call that ends with OK has one", self.ref.pointer
                )
            return
        if "base64" in body:
            self.where += "/base64"
            self._check_bytes(base64.b64decode(str(body["base64"])))
            return
        readable, value = _json_payload(body)
        self.inside = "json" in body
        self.where += "/json" if self.inside else "/text"
        if not readable:
            self.skip("body", self.where, "the message is text that is not JSON; give the wire bytes as base64")
            return
        self.result.checked.append(self.side)
        self._walk_json(self.descriptor, value, "", 0)

    def _check_bytes(self, recorded: bytes) -> None:
        """Check a message in the wire format."""
        data, why = _unframed(recorded)
        if data is None:
            self.skip("body", self.where, why)
            return
        self.result.checked.append(self.side)
        message = message_factory.GetMessageClass(self.descriptor)()
        try:
            message.ParseFromString(data)
        except DecodeError:
            name = self.descriptor.full_name
            self.add("grpc.message.encoding", "", f"is not the wire encoding of '{name}'", f"/messages/{name}", name)
            return
        self._walk_message(message, "", 0)

    # -- both encodings -----------------------------------------------------------------------

    def _check_required(self, descriptor: Any, present: Set[str], pointer: str) -> None:
        """Check the fields that must be set: by the language, then by convention.

        Args:
            descriptor: The message type.
            present: The fields that are set. One without presence is set when it is not its default.
            pointer: Where the message is.
        """
        if not self.complete:
            return
        by_language = [item.name for item in descriptor.fields if _is_required(item)]
        for name in by_language:
            if name not in present:
                site = _field_site(descriptor.fields_by_name[name])
                text = f"leaves out '{name}', which '{descriptor.full_name}' requires"
                self.add("grpc.field.required", pointer, text, site, name)
        for name in self.checker.source.required.get(descriptor.full_name, ()):
            if name not in present and name not in by_language:
                site = f"/messages/{descriptor.full_name}/fields/{name}"
                text = f"leaves '{name}' unset, which '{descriptor.full_name}' marks as required"
                self.add("grpc.field.expected", pointer, text, site, name)
        for name in self.checker.source.required_oneofs.get(descriptor.full_name, ()):
            members = [item.name for item in descriptor.oneofs_by_name[name].fields]
            if not present.intersection(members):
                site = f"/messages/{descriptor.full_name}/oneofs/{name}"
                text = f"sets no member of oneof '{name}', which '{descriptor.full_name}' marks as required"
                self.add("grpc.field.expected", pointer, text, site, members)

    def _check_enum(self, item: Any, message: Any, pointer: str) -> None:
        """Check the numbers of a set enum field (a list's or a map's too) against its enum."""
        value_field = item.message_type.fields_by_name["value"] if _is_map(item) else item
        enum = value_field.enum_type
        if enum is None:
            return
        held = getattr(message, item.name)
        values: Iterable[Tuple[str, Any]]
        if _is_map(item):
            values = [(f"/{_escape(_key_text(key))}", held[key]) for key in held]
        else:
            values = [(f"/{i}", value) for i, value in enumerate(held)] if _is_repeated(item) else [("", held)]
        for suffix, number in values:
            if number not in enum.values_by_number:
                self._undeclared_number(enum, number, f"{pointer}{suffix}")

    def _undeclared_number(self, enum: Any, number: Any, pointer: str) -> None:
        """Record an enum number its enum does not declare."""
        declared = [value.name for value in enum.values]
        text = f"holds {number}, which enum '{enum.full_name}' does not declare"
        self.add("grpc.enum.undeclared", pointer, text, f"/enums/{enum.full_name}", declared, number)

    def _any_type(self, url: Any, pointer: str) -> Any:
        """The message type a ``google.protobuf.Any`` names, or ``None`` (then it is an unchecked part)."""
        name = str(url).rsplit("/", 1)[-1]
        try:
            return self.checker.pool.FindMessageTypeByName(name)
        except KeyError:
            where = f"{self.where}{pointer}" if self.inside else self.where
            at = f" at {pointer}" if pointer else ""
            self.skip("body", where, f"the Any{at} holds '{name}', which the descriptors do not declare")
            return None

    # -- the wire format ----------------------------------------------------------------------

    def _walk_message(self, message: Any, pointer: str, depth: int) -> None:
        """Check a decoded message and the messages inside it."""
        descriptor = message.DESCRIPTOR
        self._check_unknown(message, pointer)
        if descriptor.full_name == _ANY:
            inner = self._any_type(message.type_url, pointer) if message.type_url else None
            if inner is not None and depth < _MAX_DEPTH:
                held = message_factory.GetMessageClass(inner)()
                try:
                    held.ParseFromString(message.value)
                except DecodeError:
                    text = f"holds bytes that are not the wire encoding of '{inner.full_name}'"
                    site = f"/messages/{inner.full_name}"
                    self.add("grpc.message.encoding", pointer, text, site, inner.full_name)
                    return
                self._walk_message(held, pointer, depth + 1)
            return
        fields = message.ListFields()
        self._check_required(descriptor, {item.name for item, _ in fields}, pointer)
        for item, value in fields:
            at = f"{pointer}/{_escape(item.json_name)}"
            if item.is_extension:
                continue  # Declared by an extension, not by the type: it decoded, and that is the check.
            self._check_enum(item, message, at)
            if item.message_type is None:
                continue
            if _is_map(item):
                if item.message_type.fields_by_name["value"].message_type is not None:
                    for key in value:
                        self._walk_message(value[key], f"{at}/{_escape(_key_text(key))}", depth + 1)
            elif _is_repeated(item):
                for position, entry in enumerate(value):
                    self._walk_message(entry, f"{at}/{position}", depth + 1)
            else:
                self._walk_message(value, at, depth + 1)

    def _check_unknown(self, message: Any, pointer: str) -> None:
        """Check the fields the decoder could not place: undeclared, reserved, or of another wire type."""
        descriptor = message.DESCRIPTOR
        name = descriptor.full_name
        seen: Set[Tuple[int, int]] = set()
        for unknown in UnknownFieldSet(message):
            number, wire = unknown.field_number, unknown.wire_type
            if (number, wire) in seen:
                continue
            seen.add((number, wire))
            declared = descriptor.fields_by_number.get(number)
            if declared is not None and declared.enum_type is not None and wire == 0:
                self._undeclared_number(declared.enum_type, unknown.data, f"{pointer}/{_escape(declared.json_name)}")
            elif declared is not None:
                label = _type_label(declared)
                text = (
                    f"sends field {number} as {_WIRE_TYPES.get(wire, wire)}, which does not fit '{declared.name}' "
                    f"({label})"
                )
                self.add("grpc.field.type", pointer, text, _field_site(declared), label, _WIRE_TYPES.get(wire, wire))
            else:
                proto = self.checker.declaration(descriptor)
                if any(span.start <= number < span.end for span in proto.reserved_range):
                    text = f"sends field {number}, which '{name}' reserves"
                    self.add("grpc.field.reserved", pointer, text, f"/messages/{name}/reserved", None, number)
                elif any(span.start <= number < span.end for span in proto.extension_range):
                    at = f" at {pointer}" if pointer else ""
                    reason = f"field {number}{at} is an extension of '{name}' that the descriptors do not declare"
                    self.skip("body", self.where, reason)
                else:
                    text = f"sends field {number}, which '{name}' does not declare"
                    self.add("grpc.field.unknown", pointer, text, f"/messages/{name}", None, number)

    # -- the JSON mapping ---------------------------------------------------------------------

    def _wrong(self, label: str, value: Any, pointer: str, site: str) -> None:
        """Record a JSON value that does not fit its type."""
        text = f"is a JSON {_json_type(value)} that does not fit '{label}'"
        self.add("grpc.field.type", pointer, text, site, label, value)

    def _parses(self, name: str, value: Any, message: Any) -> bool:
        """Whether the JSON parser accepts one member, set on ``message`` when it does."""
        try:
            json_format.ParseDict({name: value}, message, descriptor_pool=self.checker.pool)
        except _JSON_ERRORS:
            return False
        return True

    def _walk_json(self, descriptor: Any, value: Any, pointer: str, depth: int) -> None:
        """Check a JSON value against a message type, in the proto3 JSON mapping.

        Args:
            descriptor: The message type.
            value: The JSON value.
            pointer: Where it is in the message.
            depth: How deep it is nested.
        """
        name = descriptor.full_name
        site = f"/messages/{name}"
        if name in _WELL_KNOWN:
            # A method's own type (Timestamp, StringValue …): its JSON form is judged whole.
            try:
                json_format.ParseDict(value, message_factory.GetMessageClass(descriptor)())
            except _JSON_ERRORS:
                self._wrong(name, value, pointer, site)
            return
        if not isinstance(value, dict) or depth >= _MAX_DEPTH:
            self._wrong(name, value, pointer, site)
            return
        if name == _ANY:
            self._walk_any(value, pointer, depth)
            return
        message = message_factory.GetMessageClass(descriptor)()
        by_json = {item.json_name: item for item in descriptor.fields}
        written: Set[str] = set()
        present: Set[str] = set()
        oneofs: Dict[str, str] = {}
        for key, entry in value.items():
            at = f"{pointer}/{_escape(key)}"
            item = by_json.get(key) or descriptor.fields_by_name.get(key)
            if item is None:
                if not (key.startswith("[") and self._parses(key, entry, message)):  # "[acme.v1.extension]"
                    self._unknown_name(descriptor, key, at)
                continue
            if entry is None and not self._holds_null(item):
                continue  # null is "not set".
            if item.name in written:
                self.add("grpc.field.type", at, f"sets '{item.name}' twice, under both of its names", _field_site(item))
                continue
            written.add(item.name)
            if item.containing_oneof is not None:
                first = oneofs.setdefault(item.containing_oneof.name, item.name)
                if first != item.name:
                    oneof = item.containing_oneof.name
                    text = f"sets '{item.name}' beside '{first}', and oneof '{oneof}' holds one member"
                    self.add("grpc.oneof.multiple", at, text, f"{site}/oneofs/{oneof}", first, item.name)
                    continue
            if self._walk_field(item, key, entry, at, message, depth):
                present.add(item.name)
        present.update(item.name for item, _ in message.ListFields())
        self._check_required(descriptor, present, pointer)

    @staticmethod
    def _holds_null(item: Any) -> bool:
        """Whether ``null`` is a value of a field rather than "not set"."""
        if _is_repeated(item):
            return False
        named = item.message_type or item.enum_type
        return named is not None and (named.full_name in _NULLABLE or named.full_name == "google.protobuf.NullValue")

    def _unknown_name(self, descriptor: Any, key: str, at: str) -> None:
        """Record a JSON name a type does not declare, or reserves."""
        name = descriptor.full_name
        for reserved in self.checker.declaration(descriptor).reserved_name:
            if key in (reserved, default_json_name(reserved)):
                text = f"sets '{reserved}', a name '{name}' reserves"
                self.add("grpc.field.reserved", at, text, f"/messages/{name}/reserved", None, key)
                return
        self.add("grpc.field.unknown", at, f"is a field '{name}' does not declare", f"/messages/{name}", None, key)

    def _walk_any(self, value: Mapping[str, Any], pointer: str, depth: int) -> None:
        """Check the JSON form of a ``google.protobuf.Any``: the members of the type ``@type`` names."""
        if not value:
            return
        if not isinstance(value.get("@type"), str):
            self._wrong(_ANY, dict(value), pointer, f"/messages/{_ANY}")
            return
        inner = self._any_type(value["@type"], pointer)
        if inner is None:
            return
        if inner.full_name in _WELL_KNOWN or inner.full_name == _ANY:
            self._walk_json(inner, value.get("value"), f"{pointer}/value", depth + 1)
            return
        rest = {key: entry for key, entry in value.items() if key != "@type"}
        self._walk_json(inner, rest, pointer, depth + 1)

    def _walk_field(self, item: Any, key: str, value: Any, at: str, message: Any, depth: int) -> bool:
        """Check one member's value against its field.

        Args:
            item: The field.
            key: The member's name as written.
            value: Its value.
            at: Where it is.
            message: The message the member is set on, so presence and enum numbers can be read back.
            depth: How deep the message is nested.

        Returns:
            Whether the field counts as set although it was not set on ``message``: a message, whose
            problems are its own, or a value that does not fit.
        """
        site, label = _field_site(item), _type_label(item)
        is_map = _is_map(item)
        leaf = item.message_type.fields_by_name["value"] if is_map else item
        if (is_map and not isinstance(value, dict)) or (
            _is_repeated(item) and not is_map and not isinstance(value, list)
        ):
            self._wrong(label, value, at, site)
            return True
        entries: List[Tuple[str, Any, Any]]  # (pointer suffix, value, that value alone as the field's JSON)
        if is_map:
            entries = [(f"/{_escape(name)}", entry, {name: entry}) for name, entry in value.items()]
        elif _is_repeated(item):
            entries = [(f"/{position}", entry, [entry]) for position, entry in enumerate(value)]
        else:
            entries = [("", value, value)]
        if leaf.message_type is not None and leaf.message_type.full_name not in _WELL_KNOWN:
            for suffix, entry, alone in entries:
                if is_map and not self._parses(key, dict.fromkeys(alone, {}), type(message)()):
                    self._wrong(label, entry, f"{at}{suffix}", site)  # The key does not fit its type.
                    continue
                self._walk_json(leaf.message_type, entry, f"{at}{suffix}", depth + 1)
            return bool(entries)
        if leaf.type == _FD.TYPE_BYTES:
            bad = [entry for entry in entries if isinstance(entry[1], str) and not _BASE64.match(entry[1])]
        else:
            bad = []
        if not bad and self._parses(key, value, message):
            self._check_enum(item, message, at)
            return False
        message.ClearField(item.name)
        bad = bad or [entry for entry in entries if not self._parses(key, entry[2], type(message)())]
        for suffix, entry, _ in bad or entries[:1]:
            self._wrong(_type_label(leaf) if suffix else label, entry, f"{at}{suffix}", site)
        return True


def _key_text(key: Any) -> str:
    """A map key as the JSON mapping writes it."""
    return str(key).lower() if isinstance(key, bool) else str(key)
