"""What visitors' browsers measured: page load, and the delay after a click (OPS-1.15, #8188).

Server response time is not what a person feels. For 1 page view in 10, the web app and Browse have the
browser report how long the page took to show its largest part (*largest contentful paint*) and how long it
took to react to a click or a key (*interaction to next paint*). The app's own server takes the report,
limits it by visitor, and passes it on to ``POST /v1/internal/browser-timings``
(:mod:`app.browser_timings_routes`), which counts it here. The metrics database reads the counts with the
rest of REST's numbers, and the Operations dashboard draws the 75th percentile of each.

* ``apiome_browser_page_load_seconds{app}`` and ``apiome_browser_click_delay_seconds{app}``: histograms, one
  for each app.
* ``apiome_browser_route_page_load_seconds{app, route}`` and
  ``apiome_browser_route_click_delay_seconds{app, route}``: a count and a sum for each page, to find the
  slow one. Not a histogram: that would be twenty series for each page instead of two.

**Labels are bounded.** An app is one of :data:`APPS`; a route is a page's template
(``/ade/dashboard/projects/[projectId]/consumers``), which each app checks against its own list of pages.
This process keeps at most :data:`MAX_ROUTES` of them and counts the rest as ``other``. Nothing here
holds a user, a workspace, a visitor's address or a URL.
"""

from __future__ import annotations

import threading
from typing import Any, List, Optional, Set, Tuple

from prometheus_client import Histogram, Summary

__all__ = [
    "APPS",
    "CLICK_DELAY_BUCKETS",
    "MAX_ROUTES",
    "MAX_TIMING_MS",
    "OTHER_ROUTE",
    "PAGE_LOAD_BUCKETS",
    "BrowserMetrics",
    "browser_metrics",
]

#: The apps that report, in the design's order: id and name.
APPS: Tuple[Tuple[str, str], ...] = (("ui", "Web app"), ("browse", "Browse"))

#: The longest timing accepted, in milliseconds. The browsers send anything longer as this.
MAX_TIMING_MS = 60_000

#: Page load bucket bounds in seconds, closest together around the "good" line of 2.5 s.
PAGE_LOAD_BUCKETS: Tuple[float, ...] = (
    0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.25, 2.5, 3, 4, 5, 7.5, 10, 20, 60,
)  # fmt: skip

#: Click delay bucket bounds in seconds, closest together around the "good" line of 200 ms.
CLICK_DELAY_BUCKETS: Tuple[float, ...] = (
    0.016, 0.025, 0.05, 0.075, 0.1, 0.125, 0.15, 0.175, 0.2, 0.25, 0.3, 0.4, 0.5, 0.75, 1, 2, 5, 60,
)  # fmt: skip

#: The most page templates this process keeps apart, both apps together (they have about 170).
MAX_ROUTES = 400

#: The route of a template past :data:`MAX_ROUTES`.
OTHER_ROUTE = "other"


class BrowserMetrics:
    """The browsers' timings, as metrics. They belong to no registry until one registers them."""

    def __init__(self) -> None:
        self.page_load = Histogram(
            "apiome_browser_page_load_seconds",
            "Time until the largest part of a page was shown, as the visitor's browser measured it.",
            ("app",),
            buckets=PAGE_LOAD_BUCKETS,
            registry=None,
        )
        self.click_delay = Histogram(
            "apiome_browser_click_delay_seconds",
            "Time from a click or a key to the next paint, as the visitor's browser measured it.",
            ("app",),
            buckets=CLICK_DELAY_BUCKETS,
            registry=None,
        )
        self.route_page_load = Summary(
            "apiome_browser_route_page_load_seconds",
            "Page load by page template: how many were reported, and their sum.",
            ("app", "route"),
            registry=None,
        )
        self.route_click_delay = Summary(
            "apiome_browser_route_click_delay_seconds",
            "Delay after a click by page template: how many were reported, and their sum.",
            ("app", "route"),
            registry=None,
        )
        # Each app has its series from the start, at 0, so the first report is an increase.
        for app_id, _ in APPS:
            self.page_load.labels(app_id)
            self.click_delay.labels(app_id)
        self._routes: Set[Tuple[str, str]] = set()
        self._lock = threading.Lock()

    def collectors(self) -> List[Any]:
        """The metric objects, to register in a registry."""
        return [self.page_load, self.click_delay, self.route_page_load, self.route_click_delay]

    def _route_label(self, app_id: str, route: str) -> str:
        """The template, or :data:`OTHER_ROUTE` once :data:`MAX_ROUTES` others are kept."""
        with self._lock:
            if (app_id, route) not in self._routes:
                if len(self._routes) >= MAX_ROUTES:
                    return OTHER_ROUTE
                self._routes.add((app_id, route))
        return route

    def record(
        self,
        app_id: str,
        route: str,
        page_load_ms: Optional[float] = None,
        click_delay_ms: Optional[float] = None,
    ) -> None:
        """Count one page view's timings.

        Args:
            app_id: One of :data:`APPS`.
            route: The page's template.
            page_load_ms: Largest contentful paint, in milliseconds; ``None`` when it was not measured.
            click_delay_ms: Interaction to next paint, in milliseconds; ``None`` when nobody clicked.
        """
        label = self._route_label(app_id, route)
        for value, by_app, by_route in (
            (page_load_ms, self.page_load, self.route_page_load),
            (click_delay_ms, self.click_delay, self.route_click_delay),
        ):
            if value is not None:
                by_app.labels(app_id).observe(value / 1000)
                by_route.labels(app_id, label).observe(value / 1000)


#: This process's timings, served with REST's other metrics (:data:`app.prometheus_metrics.rest_registry`).
browser_metrics = BrowserMetrics()
