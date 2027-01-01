"""The incidents in the admin console: read them, and write their three lines (OPS-1.17, #8190).

* ``GET /v1/admin/incidents``: the latest incidents.
* ``PUT /v1/admin/incidents/{id}/lines``: what people saw, the cause and what changed.

Both need the admin console's session (:func:`app.auth_provider_config_routes.require_super_admin`).
The monitor site is read-only (owner, 2026-12-30): it shows the lines
(``GET /v1/monitor/table/incidents``), and a write that carries a monitor session is refused with
``405`` before it gets here (:class:`app.monitor_routes.MonitorReadOnlyMiddleware`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from .auth_provider_config_routes import require_super_admin
from .database import db
from .ops_incidents import MAX_LINE_LENGTH, list_incidents, set_lines

__all__ = ["router"]

router = APIRouter(
    prefix="/v1/admin/incidents",
    tags=["ops"],
    dependencies=[Depends(require_super_admin)],
    responses={401: {"description": "No admin session"}, 403: {"description": "Invalid or expired admin session"}},
)


class OpsIncidentRule(BaseModel):
    """An alert rule that fired in an incident."""

    id: str
    name: str = Field(..., description="Its name, with this installation's limit in it.")


class OpsIncident(BaseModel):
    """A period off target in which an alert rule fired."""

    id: UUID
    started_at: datetime = Field(..., description="The first minute a rule's line was crossed.")
    noticed_at: datetime = Field(..., description="When the first rule fired.")
    ended_at: Optional[datetime] = Field(None, description="When the last rule was back; null while it goes on.")
    rules: List[OpsIncidentRule] = Field(..., description="The rules that fired.")
    saw: Optional[str] = Field(None, description="What people saw.")
    cause: Optional[str] = Field(None, description="The cause.")
    changed: Optional[str] = Field(None, description="What changed because of it.")
    lines_updated_at: Optional[datetime] = Field(None, description="When one of the three lines was last written.")


class OpsIncidentList(BaseModel):
    """The latest incidents, newest first."""

    incidents: List[OpsIncident]


_LINE = f"At most {MAX_LINE_LENGTH} characters, on one line. Empty clears it; left out, it stays as it is."


class OpsIncidentLines(BaseModel):
    """The lines to write on an incident. Give at least one."""

    saw: Optional[str] = Field(None, max_length=MAX_LINE_LENGTH, description=f"What people saw. {_LINE}")
    cause: Optional[str] = Field(None, max_length=MAX_LINE_LENGTH, description=f"The cause. {_LINE}")
    changed: Optional[str] = Field(None, max_length=MAX_LINE_LENGTH, description=f"What changed. {_LINE}")


@router.get("", response_model=OpsIncidentList, summary="List incidents")
def get_incidents(
    limit: int = Query(100, ge=1, le=500, description="The most incidents to return."),
) -> Dict[str, Any]:
    """The latest incidents, newest first, with their three lines. Needs an admin console session."""
    return {"incidents": list_incidents(db, limit)}


@router.put(
    "/{incident_id}/lines",
    response_model=OpsIncident,
    summary="Write an incident's lines",
    responses={404: {"description": "No such incident"}, 405: {"description": "The request carries a monitor session"}},
)
def put_incident_lines(incident_id: UUID, body: OpsIncidentLines) -> Dict[str, Any]:
    """Add, change or clear an incident's three lines; the time is recorded.

    Needs an admin console session. The monitor site shows the lines and cannot write them.
    """
    try:
        incident = set_lines(db, str(incident_id), body.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if incident is None:
        raise HTTPException(status_code=404, detail="No such incident.")
    return incident
