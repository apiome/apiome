"""Event channel control routes on the hosted mock — XPC-2.2 (#5736).

``GET  /{tenant}/{project}/{version}/__channels__``
    Every event channel of an AsyncAPI version: its address, the Kafka topic it publishes to, its
    broker ``support`` status (``supported``, ``unsupported: unresolved-address-parameter``,
    ``unsupported: invalid-topic``, ``not-kafka``), the encoding of each outbound message, and
    whether the version has a broker bound. This is the per-channel capability report XPC-5.5's
    protocol matrix reads.

The listing is the only channel route. The mock never sends what a caller sends it to a broker
(#7759): there is no on-demand publish, so ``POST …/__channels__/{channel}/publish`` is not a
route and answers ``404`` like any unknown path. A bound version's broker receives only the
records the periodic producer synthesises (:mod:`apiome_mock.broker_producer`).

The listing answers exactly as the version's other mock routes do for access: a disabled or missing
mock is ``404``, and a private draft needs its API key.
"""

from __future__ import annotations

from typing import Any

from fastapi.responses import JSONResponse, Response
from psycopg_pool import AsyncConnectionPool

from apiome_mock.api_key import ValidatedApiKey
from apiome_mock.broker_bindings import load_kafka_binding
from apiome_mock.canonical_compiler import CompiledCanonicalSpec
from apiome_mock.canonical_spec_cache import CanonicalSpecCache
from apiome_mock.event_payloads import encoding_for
from apiome_mock.event_transport import _resolve_canonical_spec

__all__ = ["CHANNELS_SEGMENT", "handle_list_channels"]

#: The reserved path segment for channel control routes.
CHANNELS_SEGMENT = "__channels__"


def _describe(compiled: CompiledCanonicalSpec, broker_bound: bool) -> dict[str, Any]:
    """The ``__channels__`` listing body."""
    channels = []
    for route in compiled.event_channels:
        channels.append(
            {
                "key": route.key,
                "address": route.address,
                "kafka": {
                    "support": route.kafka.support,
                    "topic": route.kafka.topic,
                    "unresolvedParameters": list(route.kafka.unresolved),
                },
                "messages": [
                    {"key": message.key, "name": message.name, "encoding": encoding_for(message)}
                    for message in route.outbound_messages()
                ],
                "intervalSeconds": route.periodic_interval_seconds,
                "websocket": route.supports_websocket,
                "sse": route.supports_sse,
            }
        )
    return {"brokerBound": broker_bound, "channels": channels}


async def handle_list_channels(
    *,
    tenant: str,
    project: str,
    version: str,
    pool: AsyncConnectionPool,
    cache: CanonicalSpecCache,
    api_key: ValidatedApiKey | None,
) -> Response:
    """Answer ``GET …/__channels__``."""
    resolved = await _resolve_canonical_spec(
        pool=pool, cache=cache, tenant=tenant, project=project, version=version, api_key=api_key
    )
    if isinstance(resolved, Response):
        return resolved
    bound = await load_kafka_binding(pool, resolved.loaded.revision_id) is not None
    return JSONResponse(_describe(resolved, bound))
