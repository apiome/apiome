"""The mock's metrics in the Prometheus format (OPS-1.3, #8174).

What ``apiome-mock serve`` publishes on ``APIOME_MOCK_METRICS_PORT`` (unset: nothing):

* the request metrics every service publishes (:mod:`apiome_mcp.service_metrics`), with ``route``
  the template the request matched (``/{tenant}/{project}/{version}/{path:path}``, never the path
  asked for) or ``unmatched``, the event loop's delay (OPS-1.12, #8185), and the mock's release as
  ``apiome_build_info`` (OPS-1.13, #8186);
* ``apiome_mock_streams_open`` — event streams open now, SSE, WebSocket and gRPC alike, read from
  the stream budget (:func:`apiome_mock.stream_budget.open_stream_count`) at each scrape, so a stream
  that closes is no longer counted at the next one;
* ``apiome_mock_rate_limited`` — requests refused with 429 by a mock limit, by ``limit``
  (:data:`LIMITS`). A 429 a spec's own example or scenario answers is not counted.

No label holds a workspace, a project, a key, a client address or a URL.
"""

from __future__ import annotations

from collections.abc import Callable

from apiome_mcp.service_metrics import OTHER, HttpMetrics, HttpMetricsMiddleware
from app.prometheus_metrics import route_label
from prometheus_client import Counter
from prometheus_client.core import GaugeMetricFamily, Metric

from apiome_mock import __version__

__all__ = [
    "LIMITS",
    "HttpMetricsMiddleware",
    "StreamCollector",
    "count_rate_limited",
    "limit_label",
    "mock_metrics",
    "route_label",
]

#: The mock limits a 429 can come from (``limitType`` of the problem body); any other is ``other``.
LIMITS: frozenset[str] = frozenset({"rps", "monthly", "sessions", "streams"})


def limit_label(limit_type: str) -> str:
    """The ``limit`` label: the limit's name when it is one of :data:`LIMITS`, else ``other``."""
    return limit_type if limit_type in LIMITS else OTHER


def _open_streams() -> int:
    """Streams open in this process (:func:`apiome_mock.stream_budget.open_stream_count`)."""
    from apiome_mock.stream_budget import open_stream_count  # stream_budget imports guard → problems → this

    return open_stream_count()


class StreamCollector:
    """``apiome_mock_streams_open``, read at each scrape.

    Args:
        count: Gives the streams open now.
    """

    def __init__(self, count: Callable[[], int] = _open_streams) -> None:
        self._count = count

    def collect(self) -> list[Metric]:
        """The one gauge."""
        family = GaugeMetricFamily("apiome_mock_streams_open", "Event streams open now: SSE, WebSocket and gRPC.")
        family.add_metric([], float(self._count()))
        return [family]


#: This process's request metrics; its registry is what the metrics port serves.
mock_metrics = HttpMetrics(__version__)
mock_metrics.registry.register(StreamCollector())

_rate_limited = Counter(
    "apiome_mock_rate_limited",
    "Requests the mock refused with 429 because a limit was reached, by limit.",
    ("limit",),
    registry=mock_metrics.registry,
)
for _limit in sorted(LIMITS):
    _rate_limited.labels(_limit)  # every limit has a series from the start, at 0


def count_rate_limited(limit_type: str) -> None:
    """Count one request refused by a mock limit.

    Args:
        limit_type: The problem body's ``limitType`` (``rps``, ``monthly``, ``sessions``, ``streams``).
    """
    _rate_limited.labels(limit_label(limit_type)).inc()
