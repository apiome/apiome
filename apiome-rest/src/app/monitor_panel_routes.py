"""The monitor API: the dashboard's questions, answered for the monitor session (OPS-1.6, #8177).

Every route here is a read under ``/v1/monitor``, opened by a monitor session
(:func:`app.monitor_session.require_monitor_session`) and by nothing else: an admin session, an
API key or a user's sign-in are not read. They answer ``404`` while ``MONITOR_PASSWORD`` is unset.

* ``GET /v1/monitor/panels``: the panels there are, and the ranges.
* ``GET /v1/monitor/series/{panel}``, ``/heatmap/{panel}``, ``/table/{panel}``,
  ``/events/{panel}``: one panel of that kind.
* ``GET /v1/monitor/batch?panel=a&panel=b``: the panels in view, in one request.

**Named panels only.** A caller sends a panel's name, a time range and whether to compare with
the period before. The queries are the server's (:mod:`app.monitor_panels`); no parameter here
reaches the metrics database as text.

**Each panel answers on its own**: ``ok``, ``no_data`` or ``unavailable``, with status ``200``.
One panel that cannot be answered never fails the request, so it never blanks the page.

The batch is a ``GET``: the monitor site is read-only, and its guard refuses every other method
under ``/v1/monitor`` (:class:`app.monitor_routes.MonitorReadOnlyMiddleware`).
"""

from __future__ import annotations

import re
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait
from datetime import datetime
from typing import Any, Dict, List, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .backup_status import collect_backup_history, collect_backup_status
from .config import settings
from .logging_config import get_logger
from .monitor_metrics import metrics_store
from .monitor_panels import (
    DEFAULT_RANGE,
    MAX_POINTS,
    PANELS,
    RANGES,
    STATUS_UNAVAILABLE,
    PanelContext,
    RangeError,
    TimeWindow,
    catalogue,
    evaluate,
    parse_retention,
    resolve_window,
    unknown_panel,
)
from .monitor_routes import MONITOR_PREFIX
from .monitor_session import require_monitor_session
from .ops_events import MAX_EVENT_LIMIT, list_events
from .ops_incidents import read_record, read_rule_periods

__all__ = ["MAX_BATCH_PANELS", "router"]

_log = get_logger("app.monitor_panel_routes")

#: The most panels one batch request may name.
MAX_BATCH_PANELS = 40

#: The longest a batch is held for a panel that reads PostgreSQL itself, in seconds. It answers in
#: milliseconds or not at all, and the charts must not wait for it.
POSTGRES_WAIT_SECONDS = 2.0

_PANEL_NAME = re.compile(r"^[a-z0-9_]{1,64}$")

_RESPONSES: Dict[Union[int, str], Dict[str, Any]] = {
    401: {"description": "No monitor session"},
    403: {"description": "Forged, expired, signed out, or not a monitor session"},
    404: {"description": "The monitor site is off (MONITOR_PASSWORD unset), or no panel of this kind has this name"},
    422: {"description": "The time range cannot be answered"},
}

#: The same, for a route that takes no panel in its path.
_RESPONSES_NO_PANEL: Dict[Union[int, str], Dict[str, Any]] = {
    **_RESPONSES,
    404: {"description": "The monitor site is off (MONITOR_PASSWORD unset)"},
}

_PANEL = Path(..., description="The panel's name, as `GET /v1/monitor/panels` lists it.")

router = APIRouter(
    prefix=MONITOR_PREFIX,
    tags=["monitor"],
    dependencies=[Depends(require_monitor_session)],
)


# --------------------------------------------------------------------------------------------
# What is answered (the documented shape; the answers are built in app.monitor_panels)
# --------------------------------------------------------------------------------------------


class MonitorLimit(BaseModel):
    """A line a chart draws."""

    value: float = Field(..., description="Where the line is, in the panel's unit.")
    label: str = Field(..., description="What it is: `Alert`, `Warn`, `Target p99`, `max_connections`.")


class MonitorSeriesName(BaseModel):
    """A series of a panel whose series are fixed."""

    id: str
    name: str


class MonitorColumn(BaseModel):
    """A column of a `table` panel."""

    id: str
    name: str
    unit: str = Field(..., description="`text`, `bytes`, `date` (epoch milliseconds), or the unit of its numbers.")


class MonitorPanelInfo(BaseModel):
    """A panel a caller can ask for."""

    id: str = Field(..., description="The name to ask for.")
    kind: str = Field(..., description="`series`, `heatmap`, `table` or `events`.")
    title: str
    section: str = Field(
        ...,
        description="The dashboard section: `overview`, `traffic`, `product`, `jobs`, `database`, `machines`, "
        "`safety`, `record`, `cost`.",
    )
    unit: str = Field(
        ...,
        description=(
            "`n`, `ms`, `s`, `pct`, `perSec`, `x` (times), `mbs` (megabytes a second), `mb` (megabytes), "
            "`gb` (gigabytes), "
            "or `level` (0 healthy, 1 slow, 2 failing)."
        ),
    )
    source: str = Field(
        ..., description="`metrics` (the metrics database), `postgres` or `backups` (the backup directory)."
    )
    chart: Optional[str] = Field(None, description="For `series`: `line`, `stack` or `strip`.")
    series: Optional[List[MonitorSeriesName]] = Field(
        None, description="For `series`: its series when they are fixed; empty when they come from the data."
    )
    columns: Optional[List[MonitorColumn]] = Field(None, description="For `table`: its columns.")
    limit: Optional[MonitorLimit] = None


class MonitorPanelList(BaseModel):
    """The panels and the ranges."""

    panels: List[MonitorPanelInfo]
    ranges: List[str] = Field(..., description="The named ranges, shortest first.")
    default_range: str
    max_points: int = Field(..., description="About the most points a series has, whatever the range.")
    retention_days: int = Field(..., description="Days of history kept; a range may not start before it.")


class MonitorSeries(BaseModel):
    """One series of a `series` panel."""

    id: str
    name: str
    values: List[Optional[float]] = Field(..., description="One value per time; `null` is a gap, never a zero.")
    previous: Optional[List[Optional[float]]] = Field(
        None, description="With `compare`: the period before, at the same offsets."
    )
    latest: Optional[float] = Field(
        None, description="A product-use count: the last good one, whatever range is asked for."
    )
    too_few: Optional[bool] = Field(
        None, description="A product-use count: the last one covers too few workspaces to say."
    )
    count: Optional[float] = Field(
        None, description="A share (`retention_after_first_import`): how many workspaces `latest` is, out of `of`."
    )
    of: Optional[float] = Field(
        None,
        description=(
            "A share: how many workspaces it is a share of. `cost_per_active_workspace`: how many workspaces "
            "the hosting bill is divided by."
        ),
    )


class MonitorRow(BaseModel):
    """One row of a `table` panel."""

    id: str
    unit: Optional[str] = Field(None, description="The unit of this row's numbers, when rows differ.")
    cells: Dict[str, Union[float, str, None]] = Field(..., description="The cells, by column id.")
    trend: Optional[List[Optional[float]]] = Field(
        None,
        description=(
            "`slowest_routes`: the row's p99 over the range; `top_statements`: its database time per second. "
            "About 24 evenly spaced values; `null` is a gap."
        ),
    )
    too_few: Optional[bool] = Field(
        None, description="A product-use count: it covers too few workspaces, or people, to say. Its cell is `null`."
    )
    counts: Optional[Dict[str, Optional[float]]] = Field(
        None,
        description=(
            "`retention_by_first_import`: behind each share in `cells`, by column id, how many workspaces it is, "
            "out of the row's `workspaces`."
        ),
    )


class MonitorEvent(BaseModel):
    """One event of the operations timeline."""

    id: str
    t: int = Field(..., description="When, in epoch milliseconds.")
    kind: str = Field(..., description="`deploy`, `change` or `threshold`.")
    service: str
    summary: str
    version: Optional[str] = None
    note: Optional[str] = Field(None, description="A note an administrator added in the admin console.")


class MonitorRestore(BaseModel):
    """The last practised restore, from the record `backup drill` writes beside the backup."""

    backup_id: Optional[str] = Field(None, description="The backup that was restored.")
    practised_at: str = Field(..., description="When it finished, ISO 8601.")
    result: Optional[str] = Field(None, description="`pass`, `warn` (over the time or data-loss target) or `fail`.")


class MonitorPanelAnswer(BaseModel):
    """One panel's answer. The fields after `step` depend on `kind`."""

    panel: str = Field(..., description="The name asked for.")
    kind: str = Field(..., description="`series`, `heatmap`, `table`, `events`; `unknown` for a name that is no panel.")
    status: str = Field(
        ...,
        description=(
            "`ok`; `no_data`: the range holds no reading; `unavailable`: the panel's source did not "
            "answer (`detail` says which)."
        ),
    )
    detail: Optional[str] = Field(None, description="With `unavailable`: why, in words.")
    title: Optional[str] = None
    unit: Optional[str] = None
    start: Optional[int] = Field(None, description="The first time of the grid, in epoch milliseconds.")
    end: Optional[int] = Field(None, description="The last time of the grid: the step in progress.")
    step: Optional[int] = Field(None, description="Milliseconds between two times, chosen from the range.")
    chart: Optional[str] = None
    limit: Optional[MonitorLimit] = None
    previous_offset: Optional[int] = Field(
        None, description="With `compare`: how many milliseconds earlier the period before is."
    )
    stopped_at: Optional[int] = Field(
        None,
        description=(
            "`series` fed by PostgreSQL, while PostgreSQL cannot be reached: its last reading, in epoch "
            "milliseconds. Every value after it is `null`."
        ),
    )
    counted_at: Optional[int] = Field(
        None, description="Product use, counted once an hour: when the last good count was made, in epoch milliseconds."
    )
    old: Optional[bool] = Field(
        None,
        description=(
            "Product use: a run has failed since the last good count, or the next one is overdue. The numbers are "
            "still that count's."
        ),
    )
    of: Optional[float] = Field(
        None,
        description=(
            "`active_workspaces_did`: how many workspaces were active, which each row's share is of. Absent when "
            "that is too few to say."
        ),
    )
    times: Optional[List[int]] = Field(None, description="`series`, `heatmap`: the times, in epoch milliseconds.")
    series: Optional[List[MonitorSeries]] = Field(None, description="`series`: the series.")
    uppers: Optional[List[float]] = Field(None, description="`heatmap`: each bucket's upper bound, ascending.")
    counts: Optional[List[Optional[List[float]]]] = Field(
        None, description="`heatmap`: `counts[time][bucket]`; a `null` column is a gap."
    )
    over: Optional[List[Optional[float]]] = Field(
        None, description="`heatmap`: per time, the count above the last upper bound."
    )
    columns: Optional[List[MonitorColumn]] = Field(None, description="`table`: the columns.")
    rows: Optional[List[MonitorRow]] = Field(None, description="`table`: the rows.")
    events: Optional[List[MonitorEvent]] = Field(None, description="`events`: the events, oldest first.")
    restore: Optional[MonitorRestore] = Field(
        None, description="`backups`: the last practised restore; absent when none was ever practised."
    )


class MonitorBatchAnswer(BaseModel):
    """The panels of one batch request, in the order asked for."""

    panels: List[MonitorPanelAnswer]


# --------------------------------------------------------------------------------------------
# The time range of a request
# --------------------------------------------------------------------------------------------


class _Asked:
    """What a request asked for: its window and whether to compare."""

    def __init__(self, window: TimeWindow, compare: bool) -> None:
        self.window = window
        self.compare = compare


def _asked(
    range_name: Optional[str] = Query(
        None,
        alias="range",
        description=f"A named range that ends now: {', '.join(RANGES)}. Default `{DEFAULT_RANGE}`.",
    ),
    start: Optional[datetime] = Query(
        None, description="Start of a zoomed range (ISO 8601 or epoch seconds). Give `end` too, and no `range`."
    ),
    end: Optional[datetime] = Query(None, description="End of a zoomed range. A time after now is now."),
    compare: bool = Query(False, description="Also return the period of the same length before the range."),
) -> _Asked:
    """FastAPI dependency: the request's time range on its grid.

    Raises:
        HTTPException: ``422`` when the range cannot be answered (:class:`RangeError`).
    """
    try:
        window = resolve_window(
            range_name=range_name,
            start=start,
            end=end,
            retention_seconds=parse_retention(settings.metrics_retention),
        )
    except RangeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _Asked(window, compare)


def _read_events(since: datetime, until: datetime) -> List[Dict[str, Any]]:
    """The timeline's events in a range, newest first, from PostgreSQL."""
    from .database import db

    return list_events(db, since=since, until=until, limit=MAX_EVENT_LIMIT)


def _read_backups() -> Dict[str, Any]:
    """The last backup's age and the nights missed, from the manifests in ``APIOME_BACKUP_DIR``."""
    status = collect_backup_status(settings.backup_dir, stale_after_hours=settings.backup_stale_after_hours)
    history = collect_backup_history(settings.backup_dir)
    return {
        "age_seconds": status.get("latest_age_seconds"),
        "missed_nights": len(history["missed_nights"]),
        "days": history["days"],
    }


def _read_backup_history(now: datetime) -> Dict[str, Any]:
    """The backups of the last 30 days and the last practised restore, from ``APIOME_BACKUP_DIR``."""
    return collect_backup_history(settings.backup_dir, now=now)


def _read_rules(since: datetime) -> Optional[Dict[str, Any]]:
    """The alert rules' recorded periods, from PostgreSQL, waited for as long as the timeline is.

    Raises:
        TimeoutError: PostgreSQL did not answer in time.
    """
    from .database import db

    return _postgres_executor().submit(read_rule_periods, db, since).result(timeout=POSTGRES_WAIT_SECONDS)


def _read_record() -> Dict[str, Any]:
    """The track record of the last 90 days, from PostgreSQL."""
    from .database import db

    return read_record(db)


def _context() -> PanelContext:
    """What the panels of a request answer from."""
    return PanelContext(
        metrics_store(),
        read_events=_read_events,
        read_backups=_read_backups,
        read_backup_history=_read_backup_history,
        read_rules=_read_rules,
        read_record=_read_record,
    )


def _one(kind: str, name: str, asked: _Asked) -> JSONResponse:
    """Answer one panel of ``kind``.

    Raises:
        HTTPException: ``404`` when no panel of this kind has this name.
    """
    panel = PANELS.get(name)
    if panel is None or panel.kind != kind:
        raise HTTPException(status_code=404, detail=f"There is no {kind} panel of this name.")
    return JSONResponse(content=evaluate(_context(), panel, asked.window, asked.compare))


# --------------------------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------------------------


@router.get(
    "/panels",
    response_model=MonitorPanelList,
    response_model_exclude_none=True,
    summary="List the dashboard's panels",
    responses={key: _RESPONSES_NO_PANEL[key] for key in (401, 403, 404)},
)
def list_monitor_panels() -> Dict[str, Any]:
    """List every panel a caller can ask for, with how it is drawn, and the ranges.

    A panel's query is never part of the answer.
    """
    return {
        "panels": catalogue(),
        "ranges": list(RANGES),
        "default_range": DEFAULT_RANGE,
        "max_points": MAX_POINTS,
        "retention_days": parse_retention(settings.metrics_retention) // 86400,
    }


@router.get(
    "/series/{panel}",
    response_model=MonitorPanelAnswer,
    summary="Read a series panel",
    responses=_RESPONSES,
)
def get_monitor_series(panel: str = _PANEL, asked: _Asked = Depends(_asked)) -> JSONResponse:
    """Read the lines, stack or health strip of a named panel over a time range.

    The step is chosen from the range, so a series has about 300 points at most. A time without a
    reading is ``null``.
    """
    return _one("series", panel, asked)


@router.get(
    "/heatmap/{panel}",
    response_model=MonitorPanelAnswer,
    summary="Read a heatmap panel",
    responses=_RESPONSES,
)
def get_monitor_heatmap(panel: str = _PANEL, asked: _Asked = Depends(_asked)) -> JSONResponse:
    """Read the counts per time and bucket of a named heatmap panel. `compare` changes nothing here."""
    return _one("heatmap", panel, asked)


@router.get(
    "/table/{panel}",
    response_model=MonitorPanelAnswer,
    summary="Read a table panel",
    responses=_RESPONSES,
)
def get_monitor_table(panel: str = _PANEL, asked: _Asked = Depends(_asked)) -> JSONResponse:
    """Read the rows of a named table panel, worked out over the time range as a whole.

    `backups` has no range: it is always today and the 29 nights before it (UTC days), one row a night.
    `state` is `taken` (a full backup was made; the row has its size and how long it took), `missed`
    (the night is over and none was) or `none` (before the first backup, or today with none yet).
    `restore` is the last practised restore. It is read from the backup directory, and is
    `unavailable` when none is set or it cannot be read.

    `track_record`, `days_on_target`, `deploys_per_week` and `incidents` have no range either: they are
    always the last 90 days. They are read from PostgreSQL, and are `unavailable` while that is down.
    """
    return _one("table", panel, asked)


@router.get(
    "/events/{panel}",
    response_model=MonitorPanelAnswer,
    summary="Read an events panel",
    responses=_RESPONSES,
)
def get_monitor_events(panel: str = _PANEL, asked: _Asked = Depends(_asked)) -> JSONResponse:
    """Read the events of a named panel in the time range, oldest first.

    `timeline` is the operations timeline: deploys, changes and threshold marks, with the notes
    administrators added. It is read from PostgreSQL, and is `unavailable` while that is down.
    """
    return _one("events", panel, asked)


_pool: Optional[ThreadPoolExecutor] = None
_postgres_pool: Optional[ThreadPoolExecutor] = None
_pool_lock = threading.Lock()


def _executor() -> ThreadPoolExecutor:
    """The threads that answer the panels of a batch: ``APIOME_MONITOR_QUERY_CONCURRENCY`` of them."""
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(
                max_workers=settings.monitor_query_concurrency, thread_name_prefix="monitor-panel"
            )
        return _pool


def _postgres_executor() -> ThreadPoolExecutor:
    """The threads that read PostgreSQL for a batch. Their own, so a PostgreSQL that hangs holds no chart."""
    global _postgres_pool
    with _pool_lock:
        if _postgres_pool is None:
            _postgres_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="monitor-postgres")
        return _postgres_pool


@router.get(
    "/batch",
    response_model=MonitorBatchAnswer,
    summary="Read the panels in view",
    responses=_RESPONSES_NO_PANEL,
)
def get_monitor_batch(
    panel: List[str] = Query(
        ..., description="A panel's name; repeat it for each panel in view.", max_length=MAX_BATCH_PANELS
    ),
    asked: _Asked = Depends(_asked),
) -> JSONResponse:
    """Read several panels over one time range, in one request.

    Each panel answers on its own, in the order asked for: a panel whose source did not answer is
    `unavailable` and the others are unaffected; a name that is no panel is `unavailable` too. A
    panel still unanswered after twice the time limit of a query is `unavailable`; one that reads
    PostgreSQL (`timeline`, and the track record), after 2 seconds.
    """
    names = list(dict.fromkeys(panel))
    ctx = _context()
    answers: Dict[str, Dict[str, Any]] = {}
    pending: Dict[str, "Future[Dict[str, Any]]"] = {}
    for name in names:
        known = PANELS.get(name) if _PANEL_NAME.match(name) else None
        if known is None:
            answers[name] = unknown_panel(name[:64])
        else:
            executor = _postgres_executor() if known.source == "postgres" else _executor()
            pending[name] = executor.submit(evaluate, ctx, known, asked.window, asked.compare)
    began = time.monotonic()
    from_metrics = [future for name, future in pending.items() if PANELS[name].source != "postgres"]
    wait(from_metrics, timeout=2 * ctx.store.timeout_seconds + 1)
    wait(
        [f for name, f in pending.items() if PANELS[name].source == "postgres"],
        timeout=max(0.0, POSTGRES_WAIT_SECONDS - (time.monotonic() - began)),
    )
    for name, future in pending.items():
        if future.done() and future.exception() is None:
            answers[name] = future.result()
            continue
        future.cancel()
        _log.warning("monitor.panel_not_answered_in_time", panel=name)
        answers[name] = {
            "panel": name,
            "kind": PANELS[name].kind,
            "status": STATUS_UNAVAILABLE,
            "detail": "The panel was not answered in time.",
        }
    return JSONResponse(content={"panels": [answers[name] for name in names]})
