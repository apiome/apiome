"""``POST /v1/admin/probe-readings``: where the outside probe reports (OPS-1.14, #8187).

The probe runs on another machine, so this route is public, like the rest of the API, and is
guarded by a token of its own:

* **``X-Probe-Token``** must equal ``APIOME_PROBE_TOKEN``, compared in constant time. No token:
  ``401``. A wrong one: ``403``. Neither records anything. The token opens this route and nothing
  else; no session, API key or internal service token does.
* **Unset, it is closed.** Without ``APIOME_PROBE_TOKEN`` the route answers ``503``.
  :func:`probe_settings_problem` refuses a token under 32 characters, or one that is also another
  secret, when the service starts.
* **Only numbers go through.** An address and a step are each one of a fixed list, and the rest of a
  reading is numbers: nothing the caller sent is written to the metrics database as text. A report
  holds at most :data:`MAX_READINGS` readings.
* **``503`` when the metrics database did not take them:** the probe keeps the readings and sends
  them again.
"""

from __future__ import annotations

import hmac
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from .config import settings
from .logging_config import get_logger
from .monitor_metrics import MetricsUnavailableError, metrics_store
from .probe_readings import record_readings

__all__ = ["MAX_READINGS", "MIN_TOKEN_LENGTH", "probe_settings_problem", "router", "validate_probe_settings"]

_log = get_logger("app.probe_routes")

#: The shortest token accepted as ``APIOME_PROBE_TOKEN``.
MIN_TOKEN_LENGTH = 32
#: The most readings in one report: the probe sends 600 at most.
MAX_READINGS = 1000
#: The longest time of one step that is still a number worth keeping, in seconds.
_MAX_STEP_SECONDS = 120.0


def probe_settings_problem() -> Optional[str]:
    """Say what is wrong with ``APIOME_PROBE_TOKEN``, if anything.

    Returns:
        A message when the token is shorter than :data:`MIN_TOKEN_LENGTH` characters or is also the
        value of another secret; ``None`` when it is unset or fine.
    """
    token = (settings.probe_token or "").strip()
    if not token:
        return None
    if len(token) < MIN_TOKEN_LENGTH:
        return (
            f"APIOME_PROBE_TOKEN is shorter than {MIN_TOKEN_LENGTH} characters. "
            "Make one with `openssl rand -hex 32`."
        )
    others = {
        "INTERNAL_SERVICE_TOKEN": settings.internal_service_token,
        "ADMIN_PASSWORD": settings.admin_password,
        "MONITOR_PASSWORD": settings.monitor_password,
    }
    for name, value in others.items():
        if (value or "").strip() == token:
            return f"APIOME_PROBE_TOKEN is the same as {name}. Give the probe a token of its own."
    return None


def validate_probe_settings() -> None:
    """Refuse to start with a probe token that is too short or shared with another secret.

    Raises:
        RuntimeError: Naming what to change.
    """
    problem = probe_settings_problem()
    if problem:
        raise RuntimeError(f"Refusing to start: {problem}")


def require_probe_token(
    x_probe_token: Optional[str] = Header(
        default=None, alias="X-Probe-Token", description="The probe's token: the value of `APIOME_PROBE_TOKEN`."
    ),
) -> None:
    """FastAPI dependency: let only the holder of ``APIOME_PROBE_TOKEN`` through.

    Raises:
        HTTPException: ``503`` while no token is set; ``401`` without the header; ``403`` when it
            does not match.
    """
    configured = (settings.probe_token or "").strip()
    if not configured:
        raise HTTPException(status_code=503, detail="The outside probe is not set up: APIOME_PROBE_TOKEN is not set.")
    if not x_probe_token:
        raise HTTPException(status_code=401, detail="A probe token is required.")
    if not hmac.compare_digest(x_probe_token.encode("utf-8"), configured.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Invalid probe token.")


router = APIRouter(prefix="/v1/admin/probe-readings", tags=["ops"])


class ProbeReading(BaseModel):
    """One request the probe made to one public address."""

    model_config = {"extra": "forbid"}

    address: Literal["app", "browse", "api", "mcp", "mock", "docs"] = Field(..., description="Which public address.")
    at: int = Field(..., ge=0, description="When the request began, in epoch seconds.")
    status: Optional[int] = Field(None, ge=100, le=599, description="The HTTP status; null when nothing answered.")
    failed_at: Optional[Literal["lookup", "connect", "handshake", "wait"]] = Field(
        None, description="The step that failed; null when the request was answered."
    )
    error: Optional[str] = Field(
        None, max_length=64, description="The kind of failure, for the probe's own log. Not stored."
    )
    lookup_seconds: Optional[float] = Field(
        None, ge=0, le=_MAX_STEP_SECONDS, description="Finding the address of the name."
    )
    connect_seconds: Optional[float] = Field(None, ge=0, le=_MAX_STEP_SECONDS, description="Opening the connection.")
    handshake_seconds: Optional[float] = Field(
        None, ge=0, le=_MAX_STEP_SECONDS, description="The secure handshake; absent over plain HTTP."
    )
    wait_seconds: Optional[float] = Field(
        None, ge=0, le=_MAX_STEP_SECONDS, description="From the request sent to the first byte of the answer."
    )


class ProbeReport(BaseModel):
    """The readings of one or more rounds of the probe."""

    model_config = {"extra": "forbid"}

    readings: List[ProbeReading] = Field(
        ..., min_length=1, max_length=MAX_READINGS, description="One for each request made, oldest first."
    )


class ProbeReportResult(BaseModel):
    """What was done with a report."""

    recorded: int = Field(..., description="Readings written to the metrics database.")
    refused: int = Field(
        ..., description="Readings left out: their time is more than a day back, or more than two minutes ahead."
    )


@router.post(
    "",
    response_model=ProbeReportResult,
    summary="Report what the outside probe saw",
    responses={
        401: {"description": "No probe token"},
        403: {"description": "Invalid probe token"},
        503: {"description": "APIOME_PROBE_TOKEN is not set, or the metrics database did not take the readings"},
    },
)
def post_probe_readings(report: ProbeReport, _: None = Depends(require_probe_token)) -> ProbeReportResult:
    """Record whether each public address answered, and where the time went.

    For the outside probe (`deploy/probe/outside_probe.py`), which sends `X-Probe-Token`. Each reading
    is written to the metrics database at its own time, as *answered in time*, *answered slowly* or
    *failed*; the Operations dashboard reads them from there. A `503` means nothing was recorded and
    the report should be sent again.
    """
    try:
        recorded, refused = record_readings(metrics_store(), [reading.model_dump() for reading in report.readings])
    except MetricsUnavailableError as exc:
        _log.warning("probe.readings_not_recorded", error=str(exc), readings=len(report.readings))
        raise HTTPException(status_code=503, detail="The readings could not be recorded. Send them again.") from exc
    if refused:
        _log.warning("probe.readings_refused", refused=refused, recorded=recorded)
    return ProbeReportResult(recorded=recorded, refused=refused)
