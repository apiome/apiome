"""Protobuf encoding for gRPC interactions of a generated pact — PFX-9.8 (#7326).

A gRPC call the hosted mock captured is stored as protobuf-JSON (the request it decoded and the
reply it sent). The pact the protobuf plugin reads (:mod:`app.pact_plugin_grpc`, PFX-3.7) carries
binary messages instead, base64-encoded, plus the ``FileDescriptorSet`` they were encoded with,
filed once under ``metadata.plugins[name=protobuf].configuration[<descriptorKey>]``.

:class:`GrpcDescriptors` holds the mocked version's descriptor set
(:func:`app.canonical_proto_descriptors.build_descriptor_set`) and answers the three things the
engine needs: which message types a method takes and returns, the base64 encoding of a
protobuf-JSON message, and the pact metadata entry. The ``descriptorKey`` is the MD5 of the
descriptor bytes, as the plugin computes it, so two pacts from the same version share it.

Pure: descriptors are parsed in memory.
"""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

__all__ = ["PLUGIN_VERSION", "GrpcDescriptors", "GrpcMethod"]

#: The protobuf plugin version the generated pact declares (the configuration shape it writes).
PLUGIN_VERSION = "0.4.0"


@dataclass(frozen=True)
class GrpcMethod:
    """One method the descriptors declare.

    Attributes:
        service: Fully-qualified service (``billing.Invoices``).
        name: Method name (``Get``).
        input_type: Fully-qualified request message type.
        output_type: Fully-qualified response message type.
        streaming: Whether either side streams (a unary replay cannot express it).
    """

    service: str
    name: str
    input_type: str
    output_type: str
    streaming: bool

    @property
    def plugin_service(self) -> str:
        """The plugin's ``service`` value: ``Invoices/Get`` (the short service name)."""
        return f"{self.service.rsplit('.', 1)[-1]}/{self.name}"


class GrpcDescriptors:
    """A version's protobuf descriptors, for encoding captured gRPC calls.

    Args:
        descriptor_set: The serialized ``FileDescriptorSet``.

    Raises:
        ValueError: When the bytes are not a loadable descriptor set.
    """

    def __init__(self, descriptor_set: bytes) -> None:
        from google.protobuf import descriptor_pb2, descriptor_pool

        self.raw = descriptor_set
        parsed = descriptor_pb2.FileDescriptorSet.FromString(descriptor_set)
        self._pool = descriptor_pool.DescriptorPool()
        try:
            for file_proto in parsed.file:
                self._pool.Add(file_proto)
        except Exception as exc:  # noqa: BLE001 - surfaced as one reason
            raise ValueError(f"the protobuf descriptors do not load: {exc}") from exc
        self._services = [
            f"{item.package}.{service.name}" if item.package else service.name
            for item in parsed.file
            for service in item.service
        ]
        self.key = hashlib.md5(descriptor_set, usedforsecurity=False).hexdigest()

    def method(self, procedure: str) -> Optional[GrpcMethod]:
        """The method a captured path names (``/billing.Invoices/Get``), or ``None``."""
        service_name, _, method_name = procedure.strip().lstrip("/").partition("/")
        if not method_name:
            return None
        candidates = [name for name in self._services if name == service_name or name.endswith(f".{service_name}")]
        if len(candidates) != 1:
            return None
        method = self._pool.FindServiceByName(candidates[0]).methods_by_name.get(method_name)
        if method is None:
            return None
        return GrpcMethod(
            service=method.containing_service.full_name,
            name=method.name,
            input_type=method.input_type.full_name,
            output_type=method.output_type.full_name,
            streaming=bool(method.client_streaming or method.server_streaming),
        )

    def contents(self, type_name: str, value: Any) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """A plugin ``contents`` block for a protobuf-JSON message.

        Args:
            type_name: The fully-qualified message type.
            value: The message in protobuf-JSON (a dict; ``None`` is the empty message).

        Returns:
            ``(contents, None)``, or ``(None, why)`` when the value does not fit the type.
        """
        from google.protobuf import json_format, message_factory

        try:
            message = message_factory.GetMessageClass(self._pool.FindMessageTypeByName(type_name))()
            json_format.ParseDict(value or {}, message)
        except Exception as exc:  # noqa: BLE001 - a captured value that no longer fits
            return None, f"the captured message does not fit '{type_name}': {exc}"
        return (
            {
                "content": base64.b64encode(message.SerializeToString()).decode("ascii"),
                "contentType": f"application/protobuf;message=.{type_name}",
                "contentTypeHint": "BINARY",
                "encoded": "base64",
            },
            None,
        )

    def plugin_metadata(self) -> Dict[str, Any]:
        """The ``metadata.plugins`` entry that files the descriptors under :attr:`key`."""
        return {
            "name": "protobuf",
            "version": PLUGIN_VERSION,
            "configuration": {
                self.key: {
                    "protoDescriptors": base64.b64encode(self.raw).decode("ascii"),
                    "protoDescriptorsChecksum": self.key,
                }
            },
        }
