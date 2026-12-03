"""Avro and Protobuf message payloads, checked against their own schema — SCT-8.1 (#7418).

An AsyncAPI message says which language its payload schema is written in (``schemaFormat``). A
JSON Schema payload is validated by the check engine's JSON Schema validator; this module checks
the two other languages a message check reads (:func:`app.asyncapi_payload_compatibility.schema_family`):

* **Avro** (:func:`check_avro_payload`) — the schema is parsed by ``fastavro`` (the parser the
  Avro emitter and the Avro compatibility check use), then the payload is checked against it.
  A JSON payload is read as the value the record describes, field by field: a field's type, a
  field the record requires (no default) and is missing, a field the record does not declare, an
  enum symbol, a union no branch of which fits. A union value may be written plainly (``"x"``)
  or in Avro's JSON encoding (``{"string": "x"}``). A binary payload is decoded with the schema
  (a 5-byte schema-registry prefix is skipped); bytes that decode fit by construction.
* **Protobuf** (:func:`check_protobuf_payload`) — the ``.proto`` text is compiled with ``buf``
  (:func:`app.proto_descriptor.compile_proto_descriptor_set`), the message type is found by
  name, and the payload is parsed into it: JSON through the proto3 JSON mapping (an unknown
  field or a value of the wrong type is a problem), bytes through the wire format (bytes that do
  not parse, or fields the type does not declare, are problems).

Both return :class:`PayloadProblem` rows the message check turns into findings. What cannot be
judged — a schema that does not parse, no ``buf`` in this runtime, a ``.proto`` file whose message
type cannot be told — raises :class:`PayloadUnusableError` with the reason, and the payload is then
reported ``unchecked``: never passed, never failed.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

__all__ = [
    "MAX_PAYLOAD_PROBLEMS",
    "PayloadProblem",
    "PayloadUnusableError",
    "ProtoCompiler",
    "check_avro_payload",
    "check_avro_value",
    "check_protobuf_payload",
    "compile_proto_text",
]

#: The most problems one payload reports.
MAX_PAYLOAD_PROBLEMS = 50

#: Compiles ``.proto`` text into a serialized ``FileDescriptorSet``.
ProtoCompiler = Callable[[str], bytes]

_INT_RANGE = (-(2**31), 2**31 - 1)
_LONG_RANGE = (-(2**63), 2**63 - 1)
_AVRO_PRIMITIVES = ("null", "boolean", "int", "long", "float", "double", "bytes", "string")


@dataclass(frozen=True)
class PayloadProblem:
    """One way a payload does not fit its schema.

    Attributes:
        pointer: JSON Pointer of the value inside the payload (empty for the whole payload).
        keyword: What failed, named like the JSON Schema keyword it is closest to (``type``,
            ``required``, ``additionalProperties``, ``enum``, ``anyOf``) or ``encoding``.
        message: What is wrong, as a clause that follows the payload's name.
        schema_pointer: JSON Pointer inside the schema to the rule, when the schema is JSON.
        expected: What the schema asked for.
        actual: What the payload holds.
    """

    pointer: str
    keyword: str
    message: str
    schema_pointer: str = ""
    expected: Any = None
    actual: Any = None


class PayloadUnusableError(Exception):
    """A payload that could not be judged; the message is the reason, as one clause."""


def _escape(token: Any) -> str:
    """A JSON Pointer reference token."""
    return str(token).replace("~", "~0").replace("/", "~1")


def _json_type(value: Any) -> str:
    """The JSON type name of a value."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    return "array" if isinstance(value, list) else "object"


# =============================================================================================
# Avro
# =============================================================================================


class _AvroWalk:
    """One walk of a JSON value against a parsed Avro schema."""

    def __init__(self, named: Mapping[str, Any], complete: bool) -> None:
        """Start a walk.

        Args:
            named: Full name → definition of every named type of the schema.
            complete: Whether a field without a default must be present (the provider reading).
        """
        self.named = named
        self.complete = complete
        self.problems: List[PayloadProblem] = []

    def add(
        self, pointer: str, keyword: str, message: str, site: str, expected: Any = None, actual: Any = None
    ) -> None:
        """Record a problem (up to :data:`MAX_PAYLOAD_PROBLEMS`)."""
        if len(self.problems) < MAX_PAYLOAD_PROBLEMS:
            self.problems.append(PayloadProblem(pointer, keyword, message, site, expected, actual))

    def branch_name(self, schema: Any) -> str:
        """The name a union branch goes by in Avro's JSON encoding."""
        if isinstance(schema, str):
            return schema
        if isinstance(schema, Mapping):
            kind = schema.get("type")
            if kind in ("record", "error", "enum", "fixed"):
                return str(schema.get("name"))
            return self.branch_name(kind) if not isinstance(kind, str) else kind
        return "union"

    def walk(self, schema: Any, value: Any, pointer: str, site: str) -> None:
        """Check one value against one schema node.

        Args:
            schema: The schema node (a type name, a union list, or a definition).
            value: The JSON value.
            pointer: JSON Pointer of the value in the payload.
            site: JSON Pointer of the node in the schema.
        """
        if isinstance(schema, list):
            self._union(schema, value, pointer, site)
            return
        if isinstance(schema, str):
            if schema in _AVRO_PRIMITIVES:
                self._primitive(schema, value, pointer, site)
            elif schema in self.named:
                self.walk(self.named[schema], value, pointer, site)
            return
        if not isinstance(schema, Mapping):
            return
        kind = schema.get("type")
        if kind in ("record", "error"):
            self._record(schema, value, pointer, site)
        elif kind == "enum":
            symbols = list(schema.get("symbols") or [])
            if value not in symbols or not isinstance(value, str):
                self.add(pointer, "enum", "is not one of the enum's symbols", f"{site}/symbols", symbols, value)
        elif kind == "array":
            if not isinstance(value, list):
                self._wrong_type(pointer, site, "array", value)
                return
            for position, item in enumerate(value):
                self.walk(schema.get("items"), item, f"{pointer}/{position}", f"{site}/items")
        elif kind == "map":
            if not isinstance(value, dict):
                self._wrong_type(pointer, site, "map", value)
                return
            for key, item in value.items():
                self.walk(schema.get("values"), item, f"{pointer}/{_escape(key)}", f"{site}/values")
        elif kind == "fixed":
            size = schema.get("size")
            if not isinstance(value, str):
                self._wrong_type(pointer, site, "fixed", value)
            elif isinstance(size, int) and len(value) != size:
                self.add(
                    pointer, "size", f"is {len(value)} bytes long; the fixed type holds {size}", f"{site}/size", size
                )
        elif isinstance(kind, str) and kind in _AVRO_PRIMITIVES:
            self._primitive(kind, value, pointer, f"{site}/type")
        else:
            self.walk(kind, value, pointer, f"{site}/type")  # A nested definition, union or name.

    def _wrong_type(self, pointer: str, site: str, expected: str, value: Any) -> None:
        """Record a value of the wrong type."""
        self.add(pointer, "type", f"is a JSON {_json_type(value)}, not an Avro {expected}", site, expected, value)

    def _primitive(self, kind: str, value: Any, pointer: str, site: str) -> None:
        """Check a primitive value; integers must also fit their width."""
        number = isinstance(value, (int, float)) and not isinstance(value, bool)
        integer = isinstance(value, int) and not isinstance(value, bool)
        fits = {
            "null": value is None,
            "boolean": isinstance(value, bool),
            "int": integer,
            "long": integer,
            "float": number,
            "double": number,
            "bytes": isinstance(value, str),
            "string": isinstance(value, str),
        }[kind]
        if not fits:
            self._wrong_type(pointer, site, kind, value)
            return
        if kind in ("int", "long"):
            low, high = _INT_RANGE if kind == "int" else _LONG_RANGE
            if not low <= value <= high:
                self.add(pointer, "maximum", f"does not fit an Avro {kind}", site, kind, value)

    def _record(self, schema: Mapping[str, Any], value: Any, pointer: str, site: str) -> None:
        """Check a record: every field's value, the fields it requires and the ones it does not declare."""
        if not isinstance(value, dict):
            self._wrong_type(pointer, site, "record", value)
            return
        declared: List[str] = []
        missing: List[str] = []
        for position, field in enumerate(schema.get("fields") or []):
            if not isinstance(field, Mapping):
                continue
            names = [str(field.get("name")), *(str(alias) for alias in field.get("aliases") or [])]
            declared.extend(names)
            present = next((name for name in names if name in value), None)
            if present is not None:
                self.walk(
                    field.get("type"), value[present], f"{pointer}/{_escape(present)}", f"{site}/fields/{position}/type"
                )
            elif "default" not in field and self.complete:
                missing.append(names[0])
        if missing:
            names_text = ", ".join(f"'{name}'" for name in missing)
            self.add(
                pointer, "required", f"leaves out {names_text}, which the record requires", f"{site}/fields", missing
            )
        for key in value:
            if key not in declared:
                self.add(
                    f"{pointer}/{_escape(key)}",
                    "additionalProperties",
                    f"is a field the record '{schema.get('name')}' does not declare",
                    f"{site}/fields",
                )

    def _attempt(self, schema: Any, value: Any, pointer: str, site: str) -> List[PayloadProblem]:
        """The problems of a value against one union branch, without recording them."""
        probe = _AvroWalk(self.named, self.complete)
        probe.walk(schema, value, pointer, site)
        return probe.problems

    def _union(self, branches: Sequence[Any], value: Any, pointer: str, site: str) -> None:
        """Check a union: some branch must fit, written plainly or as ``{"<branch>": value}``."""
        names = [self.branch_name(branch) for branch in branches]
        if isinstance(value, dict) and len(value) == 1:
            wrapped = next(iter(value))
            for position, branch in enumerate(branches):
                short = names[position].rsplit(".", 1)[-1]
                if wrapped in (names[position], short) and names[position] != "null":
                    inner = f"{pointer}/{_escape(wrapped)}"
                    if not self._attempt(branch, value[wrapped], inner, f"{site}/{position}"):
                        return
        attempts = [
            self._attempt(branch, value, pointer, f"{site}/{position}") for position, branch in enumerate(branches)
        ]
        if any(not problems for problems in attempts):
            return
        real = [problems for name, problems in zip(names, attempts) if name != "null"]
        if len(real) == 1 and value is not None:
            for problem in real[0]:  # A nullable type: the one real branch says what is wrong.
                self.add(
                    problem.pointer,
                    problem.keyword,
                    problem.message,
                    problem.schema_pointer,
                    problem.expected,
                    problem.actual,
                )
            return
        self.add(pointer, "anyOf", f"fits no branch of the union ({', '.join(names)})", site, names, value)


def _parse_avro(schema: Any) -> Tuple[Any, Dict[str, Any]]:
    """Parse an Avro schema with ``fastavro``.

    Args:
        schema: The schema as JSON (an object, a union list or a type name) or as JSON text.

    Returns:
        ``(parsed schema, named types by full name)``.

    Raises:
        PayloadUnusableError: When the schema is not a valid Avro schema.
    """
    from fastavro import parse_schema  # noqa: PLC0415 - only for Avro payloads

    if isinstance(schema, str) and schema.strip()[:1] in ("{", "[", '"'):
        try:
            schema = json.loads(schema)
        except ValueError:
            pass
    named: Dict[str, Any] = {}
    try:
        return parse_schema(schema, named_schemas=named), named
    except Exception as exc:  # noqa: BLE001 - fastavro raises several error types for a bad schema
        raise PayloadUnusableError(f"the payload's Avro schema is not valid ({exc})") from exc


def _decode_avro(parsed: Any, data: bytes) -> Optional[str]:
    """Decode Avro binary with a schema.

    Args:
        parsed: The parsed schema.
        data: The payload bytes, with or without a 5-byte schema-registry prefix.

    Returns:
        ``None`` when the bytes are one datum of the schema, else why they are not.
    """
    from fastavro import schemaless_reader  # noqa: PLC0415 - only for Avro payloads

    candidates = [data]
    if len(data) > 5 and data[:1] == b"\x00":
        candidates.append(data[5:])  # Magic byte + 4-byte schema id (the schema-registry framing).
    reason = "the bytes are empty"
    for candidate in candidates:
        stream = io.BytesIO(candidate)
        try:
            schemaless_reader(stream, parsed)
        except Exception as exc:  # noqa: BLE001 - any decoding error means the bytes do not fit
            reason = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
            continue
        left = len(candidate) - stream.tell()
        if left == 0:
            return None
        reason = f"{left} bytes are left over after one value"
    return reason


def check_avro_payload(schema: Any, body: Mapping[str, Any], *, complete: bool = True) -> List[PayloadProblem]:
    """Check a message payload against an Avro schema.

    Args:
        schema: The Avro schema (JSON, or JSON text).
        body: The payload as an exchange body (``json``, ``text`` or ``base64``).
        complete: Whether a field without a default must be present. True for the provider
            reading; False for the consumer reading, which checks only the fields relied on.

    Returns:
        The problems, in payload order (empty when the payload fits).

    Raises:
        PayloadUnusableError: When the schema is not valid Avro, or a text payload is not JSON.
    """
    parsed, named = _parse_avro(schema)
    if "base64" in body:
        reason = _decode_avro(parsed, base64.b64decode(str(body["base64"])))
        if reason is None:
            return []
        return [PayloadProblem("", "encoding", f"is not the Avro binary encoding of its schema ({reason})")]
    if "json" in body:
        value = body["json"]
    else:
        try:
            value = json.loads(str(body.get("text") or ""))
        except ValueError as exc:
            reason = "the payload is text that is not JSON, so it was not read as an Avro value"
            raise PayloadUnusableError(reason) from exc
    walk = _AvroWalk(named, complete)
    walk.walk(parsed, value, "", "")
    return walk.problems


def check_avro_value(
    schema: Any, type_name: str, value: Any, *, complete: bool = True
) -> Optional[Tuple[str, List[PayloadProblem]]]:
    """Check a JSON value against one named type of an Avro schema — SCT-9.10 (#7485).

    A message check reads the schema's own type; a schema check names one of the types the schema
    declares (a record nested in another, an enum, a fixed).

    Args:
        schema: The Avro schema (JSON, or JSON text).
        type_name: The type's full name (``shop.Order``), or its short name when only one named
            type has it.
        value: The parsed JSON payload.
        complete: Whether a field without a default must be present (the provider reading).

    Returns:
        ``(full name, problems)`` — the problems in payload order, their ``schema_pointer`` a path
        from the type (``/fields/0/type``) — or ``None`` when the schema declares no such named
        type.

    Raises:
        PayloadUnusableError: When the schema is not valid Avro.
    """
    _, named = _parse_avro(schema)
    full = type_name if type_name in named else None
    if full is None:
        short = [name for name in named if name.rsplit(".", 1)[-1] == type_name]
        full = short[0] if len(short) == 1 else None
    if full is None:
        return None
    walk = _AvroWalk(named, complete)
    walk.walk(named[full], value, "", "")
    return full, walk.problems


# =============================================================================================
# Protobuf
# =============================================================================================

_COMPILED: Dict[str, bytes] = {}
_MAX_COMPILED = 64


def _run(coroutine: Any) -> Any:
    """Run a coroutine from synchronous code, inside or outside an event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coroutine).result()


def compile_proto_text(text: str) -> bytes:
    """Compile one ``.proto`` file's text to a serialized ``FileDescriptorSet`` with ``buf``.

    The result is kept for the process (64 schemas), so a batch of messages compiles a payload
    schema once.

    Args:
        text: The ``.proto`` source.

    Returns:
        The descriptor set bytes.

    Raises:
        PayloadUnusableError: When ``buf`` is not available, or the text does not compile.
    """
    from .proto_descriptor import (  # noqa: PLC0415 - only for Protobuf payloads
        ProtoCompileError,
        ProtoDescriptorError,
        ProtoFile,
        compile_proto_descriptor_set,
    )

    key = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if key not in _COMPILED:
        try:
            compiled = _run(compile_proto_descriptor_set([ProtoFile(path="payload.proto", content=text)]))
        except (ProtoCompileError, ProtoDescriptorError) as exc:
            first = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
            raise PayloadUnusableError(f"the payload's .proto schema could not be compiled ({first})") from exc
        if len(_COMPILED) >= _MAX_COMPILED:
            _COMPILED.pop(next(iter(_COMPILED)))
        _COMPILED[key] = compiled.descriptor_set_bytes
    return _COMPILED[key]


def _message_type(pool: Any, files: Sequence[Any], names: Sequence[str]) -> Any:
    """The message type of a compiled ``.proto`` file a message's names point at.

    Args:
        pool: The descriptor pool holding the files.
        files: The ``FileDescriptorProto`` messages of the payload's own file(s).
        names: The message's identifiers in the spec (key, ``name``, ``messageId``, ``title``).

    Returns:
        The message descriptor.

    Raises:
        PayloadUnusableError: When the file declares no message, or several and none is named.
    """
    declared: List[str] = []
    for file_proto in files:
        prefix = f"{file_proto.package}." if file_proto.package else ""
        declared.extend(f"{prefix}{message.name}" for message in file_proto.message_type)
    if not declared:
        raise PayloadUnusableError("the payload's .proto schema declares no message type")
    wanted = {name.lower() for name in names}
    named = [full for full in declared if full.lower() in wanted or full.rsplit(".", 1)[-1].lower() in wanted]
    if len(named) == 1:
        return pool.FindMessageTypeByName(named[0])
    if len(declared) == 1:
        return pool.FindMessageTypeByName(declared[0])
    raise PayloadUnusableError(
        f"the payload's .proto schema declares {len(declared)} message types ({', '.join(declared)}) and none "
        "has the message's name, so which one the payload is cannot be told"
    )


def _unknown_fields(message: Any, pointer: str = "") -> List[str]:
    """Pointers of the messages that carry fields their type does not declare."""
    from google.protobuf.unknown_fields import UnknownFieldSet  # noqa: PLC0415 - only for Protobuf payloads

    found = [pointer or "/"] if len(UnknownFieldSet(message)) else []
    for field, value in message.ListFields():
        if field.message_type is None or field.message_type.GetOptions().map_entry:
            continue
        repeated = getattr(field, "is_repeated", None)
        if repeated is None:  # protobuf < 5.30 has no `is_repeated`
            repeated = field.label == field.LABEL_REPEATED
        for position, item in enumerate(value if repeated else [value]):
            suffix = f"/{position}" if repeated else ""
            found.extend(_unknown_fields(item, f"{pointer}/{field.json_name}{suffix}"))
    return found


def check_protobuf_payload(
    proto_text: Any,
    names: Sequence[str],
    body: Mapping[str, Any],
    *,
    compiler: Optional[ProtoCompiler] = None,
) -> List[PayloadProblem]:
    """Check a message payload against the message type of a ``.proto`` schema.

    Args:
        proto_text: The payload schema: ``.proto`` source text.
        names: The message's identifiers in the spec, used to pick the message type when the file
            declares several.
        body: The payload as an exchange body: ``json`` (the proto3 JSON mapping), ``text``
            (JSON text) or ``base64`` (the wire format).
        compiler: Compiles the text (tests inject a fake; default :func:`compile_proto_text`).

    Returns:
        The problems (empty when the payload fits).

    Raises:
        PayloadUnusableError: When the schema is not ``.proto`` text, cannot be compiled, or its
            message type cannot be told; or a text payload is not JSON.
    """
    from google.protobuf import descriptor_pb2, descriptor_pool, json_format, message_factory  # noqa: PLC0415
    from google.protobuf.message import DecodeError  # noqa: PLC0415

    if not isinstance(proto_text, str) or not proto_text.strip():
        raise PayloadUnusableError("the payload's Protobuf schema is not .proto text")
    descriptor_set = descriptor_pb2.FileDescriptorSet.FromString((compiler or compile_proto_text)(proto_text))
    pool = descriptor_pool.DescriptorPool()
    try:
        for file_proto in descriptor_set.file:
            pool.Add(file_proto)
    except Exception as exc:  # noqa: BLE001 - surfaced as one reason
        raise PayloadUnusableError(f"the payload's Protobuf descriptors do not load ({exc})") from exc
    own = [item for item in descriptor_set.file if item.name == "payload.proto"] or list(descriptor_set.file)[-1:]
    message = message_factory.GetMessageClass(_message_type(pool, own, names))()
    type_name = message.DESCRIPTOR.full_name
    if "base64" in body:
        try:
            message.ParseFromString(base64.b64decode(str(body["base64"])))
        except DecodeError as exc:
            return [PayloadProblem("", "encoding", f"is not the wire encoding of '{type_name}' ({exc})")]
        return [
            PayloadProblem(
                "" if pointer == "/" else pointer,
                "additionalProperties",
                f"carries fields '{type_name}' does not declare",
            )
            for pointer in _unknown_fields(message)[:MAX_PAYLOAD_PROBLEMS]
        ]
    if "json" in body:
        value = body["json"]
    else:
        try:
            value = json.loads(str(body.get("text") or ""))
        except ValueError as exc:
            raise PayloadUnusableError(
                "the payload is text that is not JSON, so it was not read as a Protobuf message"
            ) from exc
    try:
        json_format.ParseDict(value, message)
    except json_format.ParseError as exc:
        return [PayloadProblem("", "type", f"does not fit '{type_name}' in the proto3 JSON mapping ({exc})")]
    return []
