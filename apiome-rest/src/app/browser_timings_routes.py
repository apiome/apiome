"""``POST /v1/internal/browser-timings``: two timings of one page view (OPS-1.15, #8188).

The browser does not call this. It reports to the app it is on (``/api/browser-timings`` of the web app or
of Browse), whose server checks the report, limits it by visitor and passes it on here without anything
about the visitor: no address, no cookie, no header of theirs.

* **Private path.** It is under ``/v1/internal``, which the public proxy answers 404 for
  (``deploy/Caddyfile``). It asks for no credential: Browse holds none, and giving the public site
  ``INTERNAL_SERVICE_TOKEN`` would open far more than this. What a caller could do here is add timings,
  which any visitor's browser can do too.
* **Only the two timings.** The body is an app, a page template and the timings. Any other field is a
  ``422``, and so is a route that is not written like a template.
* **Rate limited by caller**, on a budget of its own (``APIOME_BROWSER_TIMINGS_RATE_LIMIT_PER_MINUTE``). The
  global limit does not count these requests (:data:`app.rate_limit._EXEMPT_PATHS`): they come from the
  app's server, and would use up what its other calls share.
"""

from __future__ import annotations

import time
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, model_validator

from .browser_timings import MAX_TIMING_MS, browser_metrics
from .config import settings
from .rate_limit import FixedWindowRateLimiter, _client_ip

__all__ = ["BrowserTimingsReport", "enforce_browser_timings_limit", "router"]

#: A page template as Next.js writes one: `/`, `/login`, `/tenant/[tenantSlug]`, `/docs/[...missing]`. No
#: percent sign, query or `@`, so an encoded address or an email address does not pass.
_ROUTE_PATTERN = r"^/(?:[A-Za-z0-9_\-\[\].]+(?:/[A-Za-z0-9_\-\[\].]+)*)?$"

_limiter = FixedWindowRateLimiter()


def enforce_browser_timings_limit(request: Request) -> None:
    """FastAPI dependency: this route's budget, by the address of the calling server.

    Raises:
        HTTPException: ``429`` with ``Retry-After`` once the window's budget is spent.
    """
    if not settings.rate_limit_enabled:
        return
    allowed, _, _, retry_after = _limiter.check(
        _client_ip(request),
        settings.browser_timings_rate_limit_per_minute,
        max(1, settings.rate_limit_window_seconds),
        time.monotonic(),
    )
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many browser timings. Slow down and retry later.",
            headers={"Retry-After": str(retry_after)},
        )


router = APIRouter(prefix="/v1/internal/browser-timings", tags=["ops"])


class BrowserTimingsReport(BaseModel):
    """The timings of one page view. Nothing in it names a person, a workspace or an address."""

    model_config = {"extra": "forbid"}

    app: Literal["ui", "browse"] = Field(..., description="Which app the page is of: `ui` is the web app.")
    route: str = Field(
        ...,
        max_length=160,
        pattern=_ROUTE_PATTERN,
        description="The page's route template, such as `/tenant/[tenantSlug]`. Never the path visited.",
        examples=["/tenant/[tenantSlug]"],
    )
    page_load_ms: Optional[float] = Field(
        None,
        ge=0,
        le=MAX_TIMING_MS,
        strict=True,
        allow_inf_nan=False,
        description="Largest contentful paint, in milliseconds; absent when the browser did not measure it.",
    )
    click_delay_ms: Optional[float] = Field(
        None,
        ge=0,
        le=MAX_TIMING_MS,
        strict=True,
        allow_inf_nan=False,
        description="Interaction to next paint, in milliseconds; absent when nobody clicked or typed.",
    )

    @model_validator(mode="after")
    def _has_a_timing(self) -> "BrowserTimingsReport":
        if self.page_load_ms is None and self.click_delay_ms is None:
            raise ValueError("Give page_load_ms, click_delay_ms or both.")
        return self


@router.post(
    "",
    status_code=204,
    summary="Count the timings a browser measured",
    responses={429: {"description": "Too many reports from this server"}},
    dependencies=[Depends(enforce_browser_timings_limit)],
)
def post_browser_timings(report: BrowserTimingsReport) -> None:
    """Count the page load and the delay after a click of one page view.

    For the servers of the web app and of Browse, over the private network: the public proxy answers `404`.
    The timings are kept as counts by app and page template, and nothing else about the page view is.
    """
    browser_metrics.record(report.app, report.route, report.page_load_ms, report.click_delay_ms)
