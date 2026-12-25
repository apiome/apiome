"""Resolve canonical event/RPC message payloads for the mock data plane (SIM-4.4)."""

from __future__ import annotations

import json
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

from app.canonical_model import CanonicalApi, Message, Type, TypeKind, TypeRef

from apiome_mock.schema_synthesizer import generate_example, validate_value


@dataclass(frozen=True)
class ResolvedMessage:
    """A synthesized mock message payload."""

    body: Any
    media_type: str
    validation_error: str | None = None


@dataclass(frozen=True)
class MessageFrame:
    """A message payload together with its wire text."""

    payload: ResolvedMessage
    text: str


MAX_CACHED_FRAMES = 256
"""Frames one :class:`FrameCache` keeps; the least recently used goes first."""

MAX_CACHED_FRAME_CHARS = 1_048_576
"""Characters of frame text one :class:`FrameCache` keeps (the newest frame is always kept)."""


class FrameCache:
    """The rendered frames of one compiled spec, one per ``(message, seed)`` (RMK-34, #7758).

    A message and a seed always synthesize the same payload, so every tick of every connection
    shares one frame. The cache lives on the compiled spec and goes with it, so a published change
    never serves an old frame. The seed is the caller's, hence the two bounds.
    """

    def __init__(self, *, max_frames: int = MAX_CACHED_FRAMES, max_chars: int = MAX_CACHED_FRAME_CHARS) -> None:
        self._max_frames = max_frames
        self._max_chars = max_chars
        self._chars = 0
        self._frames: OrderedDict[tuple[int, int], MessageFrame] = OrderedDict()

    def get(self, api: CanonicalApi, message: Message, *, seed: int | None = None) -> MessageFrame:
        """Return the frame for ``message``, synthesizing it on first use.

        Args:
            api: The compiled spec's canonical model.
            message: One of that model's messages (keyed by identity: the model outlives the cache).
            seed: The subscription's seed; ``None`` is seed ``0``.

        Returns:
            The shared frame. Its payload must not be mutated.
        """
        key = (id(message), seed or 0)
        frame = self._frames.get(key)
        if frame is not None:
            self._frames.move_to_end(key)
            return frame
        payload = resolve_message_body(api, message, seed=seed)
        frame = MessageFrame(payload=payload, text=encode_message_text(payload))
        self._frames[key] = frame
        self._chars += len(frame.text)
        while len(self._frames) > 1 and (len(self._frames) > self._max_frames or self._chars > self._max_chars):
            _, evicted = self._frames.popitem(last=False)
            self._chars -= len(evicted.text)
        return frame


def _scalar_json_type(name: str | None) -> dict[str, Any]:
    normalized = (name or "string").lower()
    if normalized in {"int32", "int64", "integer", "sint32", "sint64", "sfixed32", "sfixed64"}:
        return {"type": "integer"}
    if normalized in {"float", "double", "number"}:
        return {"type": "number"}
    if normalized in {"bool", "boolean"}:
        return {"type": "boolean"}
    if normalized == "bytes":
        return {"type": "string", "format": "byte"}
    return {"type": "string"}


def _type_ref_schema(api: CanonicalApi, type_ref: TypeRef) -> dict[str, Any]:
    if type_ref.is_list():
        assert type_ref.item is not None
        return {
            "type": "array",
            "items": _type_ref_schema(api, type_ref.item),
            "minItems": 1,
        }

    if type_ref.name:
        named = api.type_by_key(type_ref.name)
        if named is None:
            for candidate in api.types:
                if candidate.name == type_ref.name or candidate.key.endswith(f".{type_ref.name}"):
                    named = candidate
                    break
        if named is not None:
            return _canonical_type_schema(api, named)

        schema = _scalar_json_type(type_ref.name)
        if not type_ref.nullable:
            schema = dict(schema)
        return schema

    return {"type": "string"}


def _canonical_type_schema(api: CanonicalApi, type_: Type) -> dict[str, Any]:
    if type_.kind is TypeKind.ENUM:
        values = [entry.name for entry in type_.enum_values]
        return {"type": "string", "enum": values or ["UNKNOWN"]}

    if type_.kind is TypeKind.RECORD:
        properties: dict[str, Any] = {}
        required: list[str] = []
        for field in type_.fields:
            properties[field.name] = _type_ref_schema(api, field.type)
            if field.default is not None:
                properties[field.name]["default"] = field.default
            if not field.type.nullable:
                required.append(field.name)
        schema: dict[str, Any] = {"type": "object", "properties": properties}
        if required:
            schema["required"] = required
        return schema

    if type_.kind is TypeKind.MAP:
        return {
            "type": "object",
            "additionalProperties": _type_ref_schema(api, type_.value_type or TypeRef(name="string")),
        }

    if type_.kind is TypeKind.SCALAR:
        return _scalar_json_type(type_.name)

    return {"type": "object"}


def message_schema(api: CanonicalApi, message: Message) -> dict[str, Any]:
    """Return a JSON Schema fragment for a canonical message payload."""
    if isinstance(message.payload_schema, dict) and message.payload_schema:
        return message.payload_schema
    if message.payload is not None:
        return _type_ref_schema(api, message.payload)
    return {"type": "object"}


def resolve_message_body(
    api: CanonicalApi,
    message: Message,
    *,
    seed: int | None = None,
    media_type: str | None = None,
) -> ResolvedMessage:
    """Synthesize a schema-valid payload for a canonical message."""
    schema = message_schema(api, message)
    effective_seed = 0 if seed is None else seed
    body = generate_example(schema, seed=effective_seed, field=message.key)
    error = validate_value(body, schema)
    chosen_media_type = media_type or (message.content_types[0] if message.content_types else "application/json")
    return ResolvedMessage(body=body, media_type=chosen_media_type, validation_error=error)


def encode_message_text(resolved: ResolvedMessage) -> str:
    """Encode a resolved message for WebSocket/SSE transport."""
    if resolved.media_type.endswith("/json") or resolved.media_type == "application/json":
        return json.dumps(resolved.body, separators=(",", ":"), ensure_ascii=False)
    return str(resolved.body)
