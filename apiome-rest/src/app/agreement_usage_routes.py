"""``/v1/tenants/{tenant}/agreements/{id}/usage…`` — data usage monitoring, CAG-2.4 (#6984).

Tracks what the receiving party actually does with an agreement's shared data against its data
sharing (:mod:`app.agreement_usage_model`, :mod:`app.agreement_usage_store`):

* ``POST …/usage/events`` — a gateway or the provider's service reports access events (class,
  ``read`` / ``write`` / ``export``, party, quantity, time). Reaching 80 % of a daily limit emails a
  warning; reaching 100 % (or any use of a type the class does not permit) emails and opens a breach
  of the data-sharing clause.
* ``GET  …/usage`` — daily totals per shared class and access type, with the limits.
* ``GET  …/usage/logs`` — the access log, filterable by day range, access type, party and class.
* ``GET  …/usage/compliance`` — green, yellow or red, with each deviation.
* ``GET`` / ``PUT …/usage/settings`` — how long the log is kept after the agreement ends.

* **Permissions** (``docs/agreements-permission-matrix.json``): ``agreements:view`` reads,
  ``agreements:edit`` reports and sets. API keys: ``agreements:read`` / ``agreements:write``.
* **Audit**: a report appends one ``access_audit`` row per batch; saving the settings one
  (:mod:`app.agreements_audit`).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from .agreement_data_sharing_model import AccessLevel, DataSharingUsageLimits
from .agreement_lifecycle_model import utc_today
from .agreement_routes import _CURSOR, _ERRORS, _ID, _LIMIT, AgreementOut, Status, _http_error, _page, _tenant_id
from .agreement_usage_email import email_usage_alert
from .agreement_usage_model import (
    DEFAULT_RANGE_DAYS,
    MAX_EVENTS_PER_REPORT,
    MAX_RANGE_DAYS,
    AccessType,
    AgreementUsageEventsBody,
    AgreementUsageSettingsBody,
    UsageLevel,
    resolve_range,
)
from .agreement_usage_store import (
    AgreementUsageError,
    list_usage_events,
    read_usage_settings,
    report_usage,
    save_usage_settings,
    usage_compliance,
    usage_summary,
)
from .agreements_audit import record_agreement_audit
from .auth import validate_authentication
from .consumer_contract_store import actor_from_auth
from .database import db
from .keyset_pagination import encode_time_id_cursor, parse_time_id_cursor
from .permissions import Action, Resource, enforce_permission

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["agreements"])


# ---------------------------------------------------------------------------------------- models


class AgreementUsageTypeCounts(BaseModel):
    """A number per access type."""

    read: int
    write: int
    export: int


class AgreementUsageTypeLimits(BaseModel):
    """The daily limit each access type is held to: `0` = not permitted, `null` = no limit."""

    read: Optional[int] = None
    write: Optional[int] = None
    export: Optional[int] = None


class AgreementUsageTypeLevels(BaseModel):
    """The worst level each access type reached in the range."""

    read: UsageLevel
    write: UsageLevel
    export: UsageLevel


class AgreementUsageDayOut(BaseModel):
    """One day's use of a class, per access type."""

    day: date
    read: int
    write: int
    export: int


class AgreementUsageThresholds(BaseModel):
    """Where the levels start, in percent of a daily limit."""

    warning_percent: int = Field(description="Yellow from this share of the limit (80).")
    exceeded_percent: int = Field(description="Red from this share of the limit (100).")


class AgreementUsageClassOut(BaseModel):
    """One shared class's use against its limits."""

    class_schema_id: str
    project_slug: str
    version_label: str
    class_name: str
    access_level: AccessLevel
    permitted_types: List[AccessType] = Field(
        description="The access types the class permits: reads always, writes for `write`, exports unless `no_export`."
    )
    usage_limits: DataSharingUsageLimits = Field(description="The limits the data sharing sets.")
    limits: AgreementUsageTypeLimits = Field(description="The effective daily limit per access type.")
    series: List[AgreementUsageDayOut] = Field(
        description="Every day of the range, oldest first (days without use read 0)."
    )
    totals: AgreementUsageTypeCounts
    peaks: AgreementUsageTypeCounts = Field(description="The busiest day's use per access type.")
    levels: AgreementUsageTypeLevels
    status: UsageLevel = Field(description="The worst level of the class in the range.")


class AgreementUsageSummaryOut(BaseModel):
    """An agreement's data usage against its limits."""

    agreement_id: str
    agreement_status: Status
    accepts_usage: bool = Field(description="Whether usage can be reported (the agreement is in effect).")
    from_: date = Field(alias="from", description="The first day of the range (UTC).")
    to: date = Field(description="The last day of the range (UTC).")
    as_of: date = Field(description="The current day (UTC).")
    status: UsageLevel = Field(description="The worst level of any class in the range.")
    thresholds: AgreementUsageThresholds
    totals: AgreementUsageTypeCounts
    classes: List[AgreementUsageClassOut]
    parties: List[str] = Field(description="Every accessing party in the log (at most 200), for the log's filter.")

    model_config = {"populate_by_name": True}


class AgreementUsageDeviationOut(BaseModel):
    """One day, class and access type at yellow or red."""

    day: date
    class_schema_id: str
    class_name: str
    access_type: AccessType
    used: int
    limit: Optional[int] = Field(default=None, description="`0` when the class does not permit the access type.")
    percent: Optional[int] = Field(default=None, description="`used` as a share of `limit`; `null` for a limit of 0.")
    permitted: bool
    level: UsageLevel


class AgreementUsageCounts(BaseModel):
    """How many deviations each level has."""

    yellow: int
    red: int


class AgreementUsageComplianceOut(BaseModel):
    """An agreement's usage compliance."""

    agreement_id: str
    agreement_status: Status
    from_: date = Field(alias="from")
    to: date
    as_of: date
    status: UsageLevel = Field(description="`green` (within limits), `yellow` (approaching) or `red` (exceeded).")
    today_status: UsageLevel = Field(description="Today's level.")
    thresholds: AgreementUsageThresholds
    counts: AgreementUsageCounts
    open_usage_breaches: int = Field(description="Open breaches of the data-sharing clause.")
    deviations: List[AgreementUsageDeviationOut] = Field(description="Newest first, at most 500.")
    truncated: bool

    model_config = {"populate_by_name": True}


class AgreementUsageEventOut(BaseModel):
    """One entry of the access log."""

    id: str
    class_schema_id: str
    class_name: str
    access_type: AccessType
    party: str
    quantity: int
    detail: Optional[str] = None
    external_id: Optional[str] = None
    occurred_at: datetime
    reported_by: Optional[str] = None
    reported_at: datetime


class AgreementUsageEventPage(BaseModel):
    """One page of the access log, newest first."""

    items: List[AgreementUsageEventOut]
    next_cursor: Optional[str] = Field(default=None, description="Send as `cursor` for the next page.")


class AgreementUsageAlertOut(BaseModel):
    """A level a report took one day's use to for the first time."""

    day: date
    class_schema_id: str
    class_name: str
    access_type: AccessType
    used: int
    limit: Optional[int] = None
    percent: Optional[int] = None
    level: UsageLevel
    alert_level: Literal["warning", "exceeded"]
    breach_id: Optional[str] = Field(default=None, description="The breach opened, for `exceeded`.")


class AgreementUsageReportOut(BaseModel):
    """What a usage report recorded."""

    accepted: int = Field(description="Events recorded.")
    duplicates: int = Field(description="Events skipped: their `external_id` was already reported.")
    alerts: List[AgreementUsageAlertOut]
    breaches: List[str] = Field(description="The ids of the breaches opened.")
    moved: Optional[Literal["violate", "restore", "suspend", "reinstate", "terminate"]] = Field(
        default=None,
        description=(
            "`violate` when the agreement became violated; another move when the report caught up with a "
            "change the engine had not applied yet (CAG-2.5); `null` when the status did not change."
        ),
    )
    agreement: AgreementOut


class AgreementUsageSettingsOut(BaseModel):
    """How long an agreement's access log is kept."""

    agreement_id: str
    archive_days: int = Field(description="Days the log is kept after the agreement ends.")
    is_default: bool = Field(description="Whether the default (365 days) applies: nothing was set.")
    ended_on: Optional[date] = Field(default=None, description="The day the agreement expired or was terminated.")
    retained_until: Optional[date] = Field(
        default=None, description="The last day the log is kept; `null` while the agreement has not ended."
    )
    updated_by: Optional[str] = None
    updated_at: Optional[datetime] = None


# ----------------------------------------------------------------------------------------- routes

_READ = "Requires `agreements:view`; API keys need `agreements:read`."
_WRITE = "Requires `agreements:edit`; API keys need `agreements:write`."

_FROM = Query(None, alias="from", description=f"The first UTC day; {DEFAULT_RANGE_DAYS} days before `to` by default.")
_TO = Query(None, alias="to", description="The last UTC day; today by default.")
_RANGE = f"The range covers at most {MAX_RANGE_DAYS} days (`422 invalid_range`)."


def _usage_error(exc: Exception) -> HTTPException:
    """A store error as its HTTP error: ``422`` for a report that cannot be recorded, else the agreement's."""
    if isinstance(exc, AgreementUsageError):
        return HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc), **exc.details})
    return _http_error(exc)


def _range(since: Optional[date], until: Optional[date]) -> tuple:
    """The day range a read covers, or ``422 invalid_range``."""
    try:
        return resolve_range(since, until, today=utc_today())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "invalid_range", "message": str(exc)}) from exc


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/usage",
    summary="Read an agreement's data usage",
    description=(
        "Daily use of each class the agreement shares, per access type (`read`, `write`, `export`), against the "
        "daily limits its data sharing sets: every day of the range with the totals, the busiest day and the worst "
        "level per type. A type the class does not permit has a limit of `0`; one without a limit is `null` and "
        "always green. Levels: `green` below 80 % of a limit, `yellow` from 80 %, `red` from 100 %. "
        + _RANGE
        + " "
        + _READ
    ),
    response_model=AgreementUsageSummaryOut,
    response_model_by_alias=True,
)
def read_agreement_usage(
    tenant_slug: str,
    agreement_id: str = _ID,
    since: Optional[date] = _FROM,
    until: Optional[date] = _TO,
    class_schema_id: Optional[str] = Query(None, max_length=64, description="Keep only this shared class."),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Read the usage summary.

    Raises:
        HTTPException: 404 or 422.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    first, last = _range(since, until)
    try:
        return usage_summary(
            db.execute_query,
            _tenant_id(auth_data),
            agreement_id,
            since=first,
            until=last,
            class_schema_id=class_schema_id,
        )
    except _ERRORS as exc:
        raise _http_error(exc) from exc


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/usage/logs",
    summary="List an agreement's data access log",
    description=(
        "The reported access events, newest first: class, access type, accessing party, quantity, what was "
        "called and when. `from` / `to` keep a range of UTC days, `access_type` one type, `party` one accessing "
        "party (any case) and `class_schema_id` one class. " + _READ
    ),
    response_model=AgreementUsageEventPage,
)
def list_agreement_usage_logs(
    tenant_slug: str,
    agreement_id: str = _ID,
    since: Optional[date] = Query(None, alias="from", description="Keep events on or after this UTC day."),
    until: Optional[date] = Query(None, alias="to", description="Keep events on or before this UTC day."),
    access_type: Optional[AccessType] = Query(None, description="Keep only this access type."),
    party: Optional[str] = Query(None, max_length=200, description="Keep only this accessing party."),
    class_schema_id: Optional[str] = Query(None, max_length=64, description="Keep only this class."),
    limit: int = _LIMIT,
    cursor: Optional[str] = _CURSOR,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """List the access log.

    Raises:
        HTTPException: 400 (bad cursor), 404 or 422.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    if since is not None and until is not None and since > until:
        raise HTTPException(status_code=422, detail={"code": "invalid_range", "message": "from must not be after to."})
    try:
        rows = list_usage_events(
            db.execute_query,
            _tenant_id(auth_data),
            agreement_id,
            since=since,
            until=until,
            access_type=access_type,
            party=party,
            class_schema_id=class_schema_id,
            limit=limit + 1,
            after=parse_time_id_cursor(cursor),
        )
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    return _page(rows, limit, lambda row: encode_time_id_cursor(row["occurred_at"], row["id"]))


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/usage/compliance",
    summary="Read an agreement's usage compliance",
    description=(
        "Whether the reported use keeps within the data sharing: `green` (within limits), `yellow` (a day reached "
        "80 % of a limit) or `red` (a day reached 100 %, or used an access type the class does not permit) — the "
        "worst of the range, and today's. Each deviation is one day, class and access type at yellow or red, "
        "newest first (at most 500, `truncated`). `open_usage_breaches` counts the open breaches of the "
        "data-sharing clause. " + _RANGE + " " + _READ
    ),
    response_model=AgreementUsageComplianceOut,
    response_model_by_alias=True,
)
def read_agreement_usage_compliance(
    tenant_slug: str,
    agreement_id: str = _ID,
    since: Optional[date] = _FROM,
    until: Optional[date] = _TO,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Read the compliance status.

    Raises:
        HTTPException: 404 or 422.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    first, last = _range(since, until)
    try:
        return usage_compliance(db.execute_query, _tenant_id(auth_data), agreement_id, since=first, until=last)
    except _ERRORS as exc:
        raise _http_error(exc) from exc


@router.post(
    "/{tenant_slug}/agreements/{agreement_id}/usage/events",
    summary="Report data access events",
    description=(
        f"Report 1 to {MAX_EVENTS_PER_REPORT} accesses to the agreement's shared data — the integration point for a "
        "gateway or the provider's service. Each event names a `class_schema_id` the agreement's data sharing "
        "shares (`422 unknown_shared_class` with `ids`), the `access_type` (`read`, `write`, `export`), the "
        "accessing `party`, a `quantity` of records or calls (default 1), `occurred_at` (now when left out; "
        "`422 occurred_in_future`), an optional `detail` and an optional `external_id`: an event reported again "
        "with the same id counts once (`duplicates`). Only an agreement in effect takes reports "
        "(`409 agreement_not_in_effect`). The days the events touch are checked at once: the first time a day's "
        "use of a class and access type reaches 80 % of its daily limit the participants are emailed a warning; "
        "reaching 100 % — or any use of a type the class does not permit — emails them and opens a breach of the "
        "data-sharing clause (`term_id` `data-sharing/<class_schema_id>`, unless one is open for the class), "
        "which makes an active agreement `violated`. " + _WRITE
    ),
    response_model=AgreementUsageReportOut,
    status_code=201,
)
def report_agreement_usage(
    tenant_slug: str,
    background_tasks: BackgroundTasks,
    agreement_id: str = _ID,
    body: AgreementUsageEventsBody = Body(...),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Record a batch of access events.

    Raises:
        HTTPException: 404, 409 or 422.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.EDIT)
    try:
        result = report_usage(db, _tenant_id(auth_data), agreement_id, body, actor=actor_from_auth(auth_data, user_id))
    except _ERRORS + (AgreementUsageError,) as exc:
        raise _usage_error(exc) from exc
    record_agreement_audit(
        db,
        auth_data,
        "agreements.usage.report",
        agreement_id=agreement_id,
        version=result["agreement"]["version"],
        from_status=result.get("from_status") if result["moved"] else None,
        to_status=result["agreement"]["status"] if result["moved"] else None,
        events=result["accepted"],
        breach_ids=result["breaches"],
    )
    for alert in result["alerts"]:
        background_tasks.add_task(email_usage_alert, db, alert)
    return result


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/usage/settings",
    summary="Read an agreement's usage retention",
    description=(
        "How long the agreement's access log is kept after it expires or is terminated (`archive_days`, default "
        "365), and — once it has ended — the last day it is kept (`retained_until`). The lifecycle engine deletes "
        "the log and its alerts after that. " + _READ
    ),
    response_model=AgreementUsageSettingsOut,
)
def read_agreement_usage_settings(
    tenant_slug: str,
    agreement_id: str = _ID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Read the retention settings.

    Raises:
        HTTPException: 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        return read_usage_settings(db.execute_query, _tenant_id(auth_data), agreement_id)
    except _ERRORS as exc:
        raise _http_error(exc) from exc


@router.put(
    "/{tenant_slug}/agreements/{agreement_id}/usage/settings",
    summary="Set an agreement's usage retention",
    description=(
        "Set how many days the agreement's access log is kept after it expires or is terminated (`archive_days`, "
        "0 to 3650). Works at any status; shortening it on an agreement that has ended lets the next lifecycle "
        "pass delete the log. " + _WRITE
    ),
    response_model=AgreementUsageSettingsOut,
)
def set_agreement_usage_settings(
    tenant_slug: str,
    agreement_id: str = _ID,
    body: AgreementUsageSettingsBody = Body(...),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Save the retention settings.

    Raises:
        HTTPException: 404.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.EDIT)
    try:
        settings = save_usage_settings(
            db, _tenant_id(auth_data), agreement_id, body, actor=actor_from_auth(auth_data, user_id)
        )
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    record_agreement_audit(db, auth_data, "agreements.usage.configure", agreement_id=agreement_id)
    return settings
