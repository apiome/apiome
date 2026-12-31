"""``GET /v1/internal/metrics``: REST's metrics in the Prometheus format (OPS-1.2, #8173).

Read every 15 seconds by the private metrics database (``deploy/metrics/scrape.yml``, job ``rest``)
over the internal network. What it holds is described in :mod:`app.prometheus_metrics`.

Security posture:

* **Private path.** It is under ``/v1/internal``, which the public proxy answers 404 for
  (``deploy/Caddyfile``, ``deploy/nginx/apiome.conf``; tested in ``deploy/tests/test_caddy_rules.py``).
* **No credential**, like the worker's and scheduler's health port: the metrics database calls it
  inside the Compose network, and the numbers name no workspace, user, URL or error.
* **Not in the published API.** It answers text for a collector, not JSON for a client, so it is
  left out of the OpenAPI document.
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import Response

from .prometheus_metrics import CONTENT_TYPE, render, rest_registry

router = APIRouter(prefix="/v1/internal/metrics", tags=["internal-metrics"])


@router.get("", include_in_schema=False)
def internal_metrics() -> Response:
    """This replica's metrics in the Prometheus text format."""
    return Response(content=render(rest_registry), media_type=CONTENT_TYPE)
