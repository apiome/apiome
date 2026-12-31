"""Health, readiness, and the minimal ops dashboard (RC1-3.2, #3617).

Two planes of endpoints:

* **Probes** (unauthenticated, used by compose/deploy orchestration):
    - ``GET /livez``  — liveness: the process is up and serving. Never touches the database, so a
      transient DB outage does not get the container killed.
    - ``GET /readyz`` — readiness: dependencies (the database) are reachable. Returns 503 when not,
      so a load balancer / ``depends_on … condition: service_healthy`` holds traffic until ready.
    - ``GET /health`` — retained for backward compatibility (existing compose healthcheck); behaves
      like readiness, and additionally reports the **bundled-toolchain** verdict (FMT-1.3): which
      hard-required tools resolved and the version each reported, so a deployment that lost a
      shipped format is visible without an authenticated call, and the **document store** as a
      dependency (COA-5.9): its status (``ok`` / ``degraded`` / ``unavailable``) and backend.

* **Ops dashboard** (platform-admin only — it exposes operational internals and backup metadata):
    - ``GET /v1/ops/metrics``  — request rate, error rate, latency percentiles, uptime, in-flight.
    - ``GET /v1/ops/backups``  — latest backup status read from RC1-1.3 manifests.
    - ``GET /v1/ops/backups/history`` — the backups of the last days, nights missed, last practised
      restore (OPS-1.5, #8176).
    - ``GET /v1/ops/events``   — the timeline: deploys, changes, threshold crossings; ``PUT
      /v1/ops/events/{id}/note`` adds a note (admin session; OPS-1.5, #8176).
    - ``GET /v1/ops/status``   — combined metrics + backup status + the job queue (one call for the
      dashboard).
    - ``GET /v1/ops/jobs``     — the shared job queue (JOB-1.9, #7907): per kind, per kind and
      tenant and per schedule, with its alerts (see :mod:`app.job_metrics`).
    - ``GET /v1/ops/dashboard``— a tiny self-contained HTML view of the above.
    - ``GET /v1/ops/toolchain``— bundled tool packaging/availability (MFI-5.2, #3751) plus the
      active sandbox posture every tool runs under (MFI-5.3, #3752) and, per gated tool, the
      formats it gates and whether it is a hard dependency (FMT-1.3, #5414).
    - ``GET /v1/ops/mcp-discovery-sweep`` — MCP re-discovery sweep health (MCAT-5.4, #3676): the
      sweep's settings, the last run and recent runs with checked / changed / failed counts
      (aggregated from the jobs each run created) and durations.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from uuid import UUID

from .analysis_telemetry import analysis_telemetry
from .auth import validate_authentication
from .auth_provider_config_routes import require_super_admin
from .backup_status import DEFAULT_HISTORY_DAYS, MAX_HISTORY_DAYS, collect_backup_history, collect_backup_status
from .config import settings
from .database import db
from .document_store_health import health_detail as document_store_health_detail
from .export_job_health import export_job_health
from .import_export_metrics import import_export_metrics
from .job_metrics import DEFAULT_TENANT_LIMIT, MAX_TENANT_LIMIT, job_queue_snapshot
from .logging_config import get_logger
from .mcp_discovery_sweep import SWEEP_RUN_RETENTION_DAYS
from .mcp_sweep_status import DEFAULT_RUN_LIMIT, MAX_RUN_LIMIT, sweep_status_payload
from .observability import metrics
from .ops_events import EVENT_KINDS, MAX_EVENT_LIMIT, add_note, list_events
from .permissions import enforce_platform_admin
from .toolchain_packaging import probe_all, verify_tool
from .toolchain_runner import default_runner
from .toolchain_selfcheck import (
    REQUIRED_TOOL_KEYS,
    latest_toolchain_selfcheck,
    run_toolchain_selfcheck,
    toolchain_health_detail,
)

# Liveness/readiness probes live at the root (no /v1 prefix) so orchestration health checks stay
# stable and unauthenticated.
health_router = APIRouter(tags=["ops"])
# The dashboard plane is platform-admin gated.
ops_router = APIRouter(prefix="/v1/ops", tags=["ops"])

_log = get_logger("app.ops_routes")


@health_router.get("/livez")
async def liveness() -> JSONResponse:
    """Liveness probe: confirms the process is up. Deliberately does not check the database."""
    return JSONResponse(content={"status": "alive"})


def _readiness_payload() -> tuple[int, Dict[str, Any]]:
    """Shared readiness check: report DB reachability with an appropriate status code."""
    try:
        # A trivial round-trip proves the connection is actually usable, not merely opened.
        db.execute_query("SELECT 1 AS ok")
        return 200, {"status": "ready", "database": "connected"}
    except Exception as exc:  # noqa: BLE001 - report any failure as not-ready
        return 503, {"status": "not_ready", "database": "unavailable", "error": str(exc)}


@health_router.get("/readyz")
async def readiness() -> JSONResponse:
    """Readiness probe: 200 when the database is reachable, 503 otherwise."""
    # The round-trip runs on the event loop's own executor (``asyncio.to_thread``), not the request
    # thread pool, so the probe still answers when every request thread is busy (#7187).
    status_code, payload = await asyncio.to_thread(_readiness_payload)
    return JSONResponse(status_code=status_code, content=payload)


@health_router.get("/health")
async def health_check() -> JSONResponse:
    """Backward-compatible health endpoint (compose healthcheck). Equivalent to readiness.

    The ``status``/``database`` keys are unchanged. The response additionally carries a
    ``toolchain`` block (FMT-1.3) reporting the bundled-toolchain verdict this runtime booted
    with: ``status`` (``ok`` / ``degraded`` / ``failed``), whether the deployment ``enforced``
    the toolchain, how many hard-required tools there are, how many resolved, and the keys of
    any that are ``missing``. Availability only — resolved paths, the optional tools and the
    exact third-party versions stay on the platform-admin ``GET /v1/ops/toolchain``, because
    this endpoint is unauthenticated.

    The ``document_store`` block (COA-5.9, #7085) reports the store as a dependency:
    ``status`` (``ok``; ``degraded`` when running on the ``db`` fallback; ``unavailable`` when
    the store did not answer its last check), the active ``backend`` and whether a ``fallback``
    is in effect. The check is cached for 30 seconds; error details and settings stay on the
    platform-admin ``GET /v1/ops/document-store``. ``tenant_buckets_unavailable`` (COA-5.15,
    #7092) is how many tenants' own buckets are down — ``status`` is ``degraded`` when any is;
    which tenants, and why, are on ``GET /v1/ops/document-store``.

    The HTTP status reflects database readiness only: an enforcing deployment cannot serve at
    all with a required tool missing (startup refuses), a non-enforcing one is degraded
    deliberately, and a store outage fails the writes that need it without making the server
    unready.
    """
    # Off the request thread pool, like ``/readyz``: a probe must not queue behind requests.
    status_code, payload = await asyncio.to_thread(_readiness_payload)
    # Preserve the historical key shape while reporting the same readiness signal.
    body = {
        "status": "healthy" if status_code == 200 else "unhealthy",
        "database": payload["database"],
        # Bundled-toolchain verdict (FMT-1.3): the startup self-check's cached result, or a
        # resolution-only probe before startup ran one. Counts and missing keys only — no paths
        # and no third-party versions, which stay on the platform-admin ``/v1/ops/toolchain``.
        # The HTTP status is deliberately unchanged: an enforcing deployment never reaches here
        # with a missing tool (startup refuses), and a non-enforcing one is degraded on purpose,
        # not unready.
        "toolchain": toolchain_health_detail(),
        # Document store as a dependency (COA-5.9): status and backend only, no error text.
        # ``tenant_buckets_unavailable`` (COA-5.15) counts tenants whose own bucket is down.
        "document_store": await asyncio.to_thread(document_store_health_detail, None, database=db),
    }
    if "error" in payload:
        body["error"] = payload["error"]
    return JSONResponse(status_code=status_code, content=body)


def _metrics_payload() -> Dict[str, Any]:
    """Render the in-process metrics snapshot as a plain dict."""
    snap = metrics.snapshot()
    import_export = import_export_metrics.snapshot()
    return {
        "uptime_seconds": snap.uptime_seconds,
        "total_requests": snap.total_requests,
        "requests_per_second": snap.requests_per_second,
        "requests_by_status_class": snap.requests_by_status_class,
        "error_count": snap.error_count,
        "error_rate": snap.error_rate,
        "in_flight": snap.in_flight,
        "latency_ms": snap.latency_ms,
        # Catalog analysis guardrail counters (CPDO-4.2): analyzer completions/failures by
        # reason category, sensitive reads, page serves. Counts only — never payload content —
        # so the ops dashboard can reveal analyzer failures without seeing what was analysed.
        "catalog_analysis": analysis_telemetry.snapshot(),
        # Import/export pipeline observability (IXH-6.6): per-stage duration histograms and
        # byte totals, job totals by adapter/target×format×outcome, and failure counters by
        # taxonomy code. Closed-vocabulary tags only — never a tenant, job, or free-text tag.
        "import_export": import_export,
        # Export job health (X8, #6229): success and failure rate, per-target failures, the
        # whole-job p95 and the failure-rate alert, read before Export studio's gate opens.
        "export_health": export_job_health.summary(import_export),
    }


def _backup_payload() -> Dict[str, Any]:
    """Render backup status from the configured manifest directory."""
    return collect_backup_status(
        settings.backup_dir,
        stale_after_hours=settings.backup_stale_after_hours,
    )


@ops_router.get("/metrics")
def ops_metrics(auth_data: Dict[str, Any] = Depends(validate_authentication)) -> JSONResponse:
    """Operational request metrics (request rate, error rate, latency). Platform-admin only."""
    enforce_platform_admin(db, auth_data)
    return JSONResponse(content=_metrics_payload())


@ops_router.get("/import-export")
def ops_import_export(
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> JSONResponse:
    """Import/export pipeline observability aggregates (IXH-6.6). Platform-admin only.

    The full operator view of the three metric families — per-stage duration histograms
    and byte totals, terminal job totals keyed by adapter/target × format × outcome, and
    failure counters keyed by the IXH-6.4 taxonomy code — plus the complete documented
    tag set every key is drawn from, and the export health summary (X8) — success and failure
    rate, per-target failures, the whole-job p95 and the failure-rate alert. Aggregates are
    in-process: per replica, reset on restart (same posture as ``/v1/ops/metrics``); durable
    per-job timing evidence lives in each job's ``PHASE_TIMING`` events in the shared job store.
    """
    enforce_platform_admin(db, auth_data)
    import_export = import_export_metrics.snapshot()
    return JSONResponse(
        content={
            "import_export": import_export,
            "export_health": export_job_health.summary(import_export),
            "documented_tags": import_export_metrics.documented_tags(),
            "scope": {"per_replica": True, "resets_on_restart": True},
        }
    )


@ops_router.get("/backups")
def ops_backups(auth_data: Dict[str, Any] = Depends(validate_authentication)) -> JSONResponse:
    """Latest backup status (from RC1-1.3 manifests). Platform-admin only."""
    enforce_platform_admin(db, auth_data)
    return JSONResponse(content=_backup_payload())


@ops_router.get("/backups/history")
def ops_backup_history(
    days: int = Query(DEFAULT_HISTORY_DAYS, ge=1, le=MAX_HISTORY_DAYS),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> JSONResponse:
    """Backups taken in the last ``days`` days (time, size, duration), the nights missed and the last practised restore. Platform-admin only."""
    enforce_platform_admin(db, auth_data)
    return JSONResponse(content=collect_backup_history(settings.backup_dir, days=days))


@ops_router.get("/events")
def ops_events(
    since: Optional[datetime] = Query(None, description="Only events at or after this time."),
    until: Optional[datetime] = Query(None, description="Only events before this time."),
    kind: Optional[str] = Query(None, description="deploy, change or threshold."),
    limit: int = Query(200, ge=1, le=MAX_EVENT_LIMIT),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> JSONResponse:
    """The operations timeline, newest first. Platform-admin only; read-only."""
    enforce_platform_admin(db, auth_data)
    if kind is not None and kind not in EVENT_KINDS:
        raise HTTPException(status_code=422, detail=f"kind must be one of: {', '.join(EVENT_KINDS)}")
    events = list_events(db, since=since, until=until, kind=kind, limit=limit)
    return JSONResponse(content={"events": events})


class OpsEventNote(BaseModel):
    """The note to put on an event; an empty text clears it."""

    note: str = Field("", max_length=2000, description="The note, at most 2000 characters.")


@ops_router.put("/events/{event_id}/note")
def ops_event_note(
    event_id: UUID,
    body: OpsEventNote,
    _: None = Depends(require_super_admin),
) -> JSONResponse:
    """Add, change or clear the note of an event. Needs an admin session (the admin console's); the monitor site cannot call it."""
    event = add_note(db, str(event_id), body.note)
    if event is None:
        raise HTTPException(status_code=404, detail="No such event.")
    return JSONResponse(content=event)


def _jobs_payload(tenant_limit: int) -> Dict[str, Any]:
    """The job queue snapshot, or ``{"status": "unavailable"}`` when the queue cannot be read.

    The dashboard must still render requests and backups when the job table is unreachable, so a
    failed read is reported, not raised. The error text stays in the log.
    """
    try:
        return job_queue_snapshot(db, tenant_limit=tenant_limit)
    except Exception as exc:  # noqa: BLE001 - one unreadable card must not fail the dashboard
        _log.warning("job.queue_snapshot_failed", error=str(exc))
        return {"status": "unavailable", "kinds": [], "tenants": [], "schedules": [], "alerts": []}


@ops_router.get("/status")
def ops_status(auth_data: Dict[str, Any] = Depends(validate_authentication)) -> JSONResponse:
    """Combined metrics, backup status and job queue — one call backing the dashboard. Platform-admin only.

    ``jobs`` is the snapshot of ``GET /v1/ops/jobs`` without the per-tenant rows; it is
    ``{"status": "unavailable"}`` when the job table cannot be read.
    """
    enforce_platform_admin(db, auth_data)
    return JSONResponse(
        content={"metrics": _metrics_payload(), "backups": _backup_payload(), "jobs": _jobs_payload(0)}
    )


@ops_router.get("/jobs")
def ops_jobs(
    tenant_limit: int = Query(
        default=DEFAULT_TENANT_LIMIT,
        ge=0,
        le=MAX_TENANT_LIMIT,
        description="Most (kind, tenant) rows to return, busiest first. 0 returns none.",
    ),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> JSONResponse:
    """The shared job queue: metrics per kind, tenant and schedule, and its alerts (JOB-1.9). Platform-admin only.

    Read from the job table, so the numbers are the whole installation's, not this replica's:

    * ``kinds`` — every job kind, with ``queued``, ``queued_due``, ``running``,
      ``oldest_queued_seconds`` (how long the oldest due job has waited) and, over the last
      ``window_seconds``, ``succeeded``, ``failed``, ``cancelled``, ``attempts``, ``retried``,
      ``lease_expiries`` and ``duration_seconds`` (``p50``, ``p95``, ``p99``, ``max``), plus the
      state of its ``queue_age``, ``lease_expiries`` and ``no_worker`` alerts;
    * ``tenants`` — the same numbers per kind and tenant, busiest first (``tenant_id`` is ``null``
      for installation-wide work), with ``tenants_total`` and ``tenants_truncated``;
    * ``schedules`` — each schedule's ``enabled``, ``next_run_at``, ``last_run_at``, ``lag_seconds``
      and the state of its ``scheduler_lag`` alert;
    * ``alerts`` — the alerts firing now; ``status`` is ``firing`` when there is one, else ``ok``;
    * ``thresholds`` — the settings the alerts use.

    Each alert that starts or stops firing logs one ``job.queue_alert`` line.
    """
    enforce_platform_admin(db, auth_data)
    return JSONResponse(content=job_queue_snapshot(db, tenant_limit=tenant_limit))


@ops_router.get("/mcp-discovery-sweep")
def ops_mcp_discovery_sweep(
    limit: int = Query(
        default=DEFAULT_RUN_LIMIT,
        ge=1,
        le=MAX_RUN_LIMIT,
        description="How many recent sweep runs to return, newest first.",
    ),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> JSONResponse:
    """MCP re-discovery sweep health (MCAT-5.4, #3676). Platform-admin only.

    Reports the sweep's settings (enabled, tick, cadence, concurrency cap, per-endpoint timeout),
    the most recent run, the recent runs newest first, and their totals. Each run carries its timing
    and tick counters (due, dispatched, coalesced, enqueue failures) and outcome counts — checked,
    changed, unchanged, failed, in flight — aggregated from the discovery jobs that run created, so
    they reconcile with the job log by construction. See :mod:`app.mcp_sweep_status`.
    """
    enforce_platform_admin(db, auth_data)
    rows = db.list_mcp_discovery_sweep_runs(limit)
    return JSONResponse(
        content=sweep_status_payload(rows, settings, retention_days=SWEEP_RUN_RETENTION_DAYS)
    )


@ops_router.get("/toolchain")
async def ops_toolchain(
    verify: bool = Query(
        default=False,
        description="Also invoke each available tool's version probe to confirm it runs "
        "(slower — spawns one subprocess per available tool).",
    ),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> JSONResponse:
    """Bundled toolchain packaging & availability + sandbox posture. Platform-admin only.

    Reports every declared external tool (buf, tsp, smithy, drafter, amf, asyncapi, rover),
    its pinned version, and whether its binary resolves in this runtime — the "format
    unavailable" signal a missing tool produces (MFI-5.2). Each tool additionally carries
    ``required`` (is it a hard dependency of this runtime?) and ``gated_formats`` (which
    registered import/export formats vanish without it), so the answer to "what did this
    deployment lose?" is on the same response as "what is missing?" (FMT-1.3). With
    ``?verify=true`` each *available* tool is additionally invoked with its version probe to
    confirm it actually runs. The ``sandbox`` block reports the active security/resource posture
    (MFI-5.3) every tool subprocess runs under (no-network default, rlimit clamps, input/output
    caps).
    """
    await run_in_threadpool(enforce_platform_admin, db, auth_data)
    availability = probe_all()
    tools = [a.model_dump() for a in availability]
    by_key = {t["key"]: t for t in tools}

    # Per gated tool (FMT-1.3): whether it is a hard dependency of this runtime and which
    # registered formats disappear without it. The startup self-check already computed both, so
    # reuse its cached verdict rather than walking the registries again; before startup has run
    # one (a bare TestClient), fall back to a resolution-only pass so the fields are still there.
    selfcheck = latest_toolchain_selfcheck()
    if selfcheck is None:
        selfcheck = await run_toolchain_selfcheck(verify=False)
    for status in selfcheck.tools:
        entry = by_key.get(status.key)
        if entry is None:
            continue
        entry["required"] = status.required
        entry["gated_formats"] = list(status.gated_formats)
        if status.reported_version is not None:
            entry["reported_version"] = status.reported_version

    if verify:
        # Only bother spawning version probes for tools that resolve; an unavailable tool is
        # already known to be non-invocable.
        for entry in availability:
            if not entry.available:
                continue
            report = await verify_tool(entry.key)
            if report is not None:
                by_key[entry.key]["verification"] = report.model_dump()
    summary = {
        "total": len(tools),
        "available": sum(1 for t in tools if t["available"]),
        "unavailable": sum(1 for t in tools if not t["available"]),
        # The hard-dependency slice: what a missing entry here costs is a shipped format, not a
        # degraded one, so it is summarized separately from the optional tools.
        "required": len(REQUIRED_TOOL_KEYS),
        "required_missing": list(selfcheck.missing_required),
        "toolchain_status": selfcheck.status,
        "enforced": selfcheck.enforced,
    }
    # Surface the active sandbox posture (MFI-5.3) every tool subprocess runs under.
    sandbox = default_runner.default_policy.describe()
    return JSONResponse(content={"summary": summary, "sandbox": sandbox, "tools": tools})


@ops_router.get("/dashboard", response_class=HTMLResponse)
def ops_dashboard(
    request: Request,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> HTMLResponse:
    """A minimal, self-contained HTML ops dashboard. Platform-admin only.

    The page server-renders the current metrics + backup status and polls ``/v1/ops/status`` for
    live refresh. It is intentionally dependency-free (no external JS/CSS) so it works in locked-down
    environments and never reaches out to a CDN.
    """
    enforce_platform_admin(db, auth_data)
    snapshot = {"metrics": _metrics_payload(), "backups": _backup_payload(), "jobs": _jobs_payload(0)}
    return HTMLResponse(content=_render_dashboard_html(snapshot, settings.request_id_header))


def _render_dashboard_html(snapshot: Dict[str, Any], request_id_header: str) -> str:
    """Render the minimal dashboard HTML. Kept inline to avoid a templating dependency."""
    import html
    import json

    initial = html.escape(json.dumps(snapshot))
    rid_header = html.escape(request_id_header)
    # The client-side script re-renders from JSON it fetches; all dynamic values go through
    # textContent (never innerHTML) so backup ids / error strings cannot inject markup.
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Apiome — Ops Dashboard</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 0; padding: 1.5rem; background: #0f172a; color: #e2e8f0; }}
  h1 {{ font-size: 1.25rem; margin: 0 0 1rem; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 1rem; }}
  .card {{ background: #1e293b; border: 1px solid #334155; border-radius: 8px; padding: 1rem; }}
  .card h2 {{ font-size: 0.8rem; text-transform: uppercase; letter-spacing: 0.05em;
              color: #94a3b8; margin: 0 0 0.5rem; }}
  .metric {{ font-size: 1.75rem; font-weight: 600; }}
  .row {{ display: flex; justify-content: space-between; padding: 0.15rem 0; font-size: 0.9rem; }}
  .row span:first-child {{ color: #94a3b8; }}
  .badge {{ display: inline-block; padding: 0.1rem 0.5rem; border-radius: 999px;
            font-size: 0.75rem; font-weight: 600; }}
  .ok {{ background: #14532d; color: #bbf7d0; }}
  .warn {{ background: #713f12; color: #fde68a; }}
  .bad {{ background: #7f1d1d; color: #fecaca; }}
  .wide {{ grid-column: 1 / -1; }}
  .firing span:last-child {{ color: #fecaca; font-weight: 600; }}
  footer {{ margin-top: 1.5rem; font-size: 0.75rem; color: #64748b; }}
</style>
</head>
<body>
  <h1>Apiome — Ops Dashboard</h1>
  <div class="grid" id="cards"></div>
  <footer>Auto-refreshes every 5s · request id header: <code>{rid_header}</code></footer>
<script>
  const INITIAL = JSON.parse("{initial}"
    .replace(/&quot;/g, '"').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
    .replace(/&#x27;/g, "'").replace(/&amp;/g, '&'));
  function badgeClass(status) {{
    if (status === 'ok' || status === 'ready' || status === 'alive') return 'ok';
    if (['stale', 'empty', 'unconfigured', 'no-data', 'off'].includes(status)) return 'warn';
    return 'bad';
  }}
  function card(title, bodyNodes, extraClass) {{
    const c = document.createElement('div'); c.className = extraClass ? 'card ' + extraClass : 'card';
    const h = document.createElement('h2'); h.textContent = title; c.appendChild(h);
    bodyNodes.forEach(n => c.appendChild(n)); return c;
  }}
  function row(label, value) {{
    const r = document.createElement('div'); r.className = 'row';
    const a = document.createElement('span'); a.textContent = label;
    const b = document.createElement('span'); b.textContent = value;
    r.appendChild(a); r.appendChild(b); return r;
  }}
  function bigMetric(value) {{
    const d = document.createElement('div'); d.className = 'metric'; d.textContent = value; return d;
  }}
  function render(data) {{
    const m = data.metrics || {{}}, b = data.backups || {{}}, lat = m.latency_ms || {{}};
    const cards = document.getElementById('cards'); cards.textContent = '';
    cards.appendChild(card('Requests', [bigMetric(m.total_requests ?? 0),
      row('per second', (m.requests_per_second ?? 0).toFixed(2)), row('in flight', m.in_flight ?? 0)]));
    cards.appendChild(card('Errors (5xx)', [bigMetric(((m.error_rate ?? 0) * 100).toFixed(2) + '%'),
      row('count', m.error_count ?? 0)]));
    cards.appendChild(card('Latency (ms)', [row('p50', lat.p50 ?? 0), row('p95', lat.p95 ?? 0),
      row('p99', lat.p99 ?? 0), row('max', lat.max ?? 0)]));
    const backupNodes = [];
    const badge = document.createElement('span');
    badge.className = 'badge ' + badgeClass(b.status); badge.textContent = b.status || 'unknown';
    backupNodes.push(badge);
    backupNodes.push(row('count', b.backup_count ?? 0));
    if (b.latest_age_seconds != null) backupNodes.push(row('latest age (h)', (b.latest_age_seconds / 3600).toFixed(1)));
    if (b.latest && b.latest.created_at) backupNodes.push(row('latest', b.latest.created_at));
    cards.appendChild(card('Backups', backupNodes));
    cards.appendChild(card('Uptime', [bigMetric(Math.round((m.uptime_seconds ?? 0)) + 's')]));
    // Import/export pipeline aggregates (IXH-6.6): job counts by kind and outcome, byte
    // totals, and the top failure codes. All values via textContent, like every card above.
    const ie = m.import_export || {{}};
    const jobNodes = [];
    let jobTotal = 0;
    for (const kind of ['import', 'export']) {{
      const outcomes = {{}};
      let bytesIn = 0, bytesOut = 0;
      for (const byFormat of Object.values((ie.jobs || {{}})[kind] || {{}})) {{
        for (const byOutcome of Object.values(byFormat)) {{
          for (const [outcome, cell] of Object.entries(byOutcome)) {{
            outcomes[outcome] = (outcomes[outcome] || 0) + (cell.count || 0);
            jobTotal += cell.count || 0;
            bytesIn += cell.bytes_in_total || 0;
            bytesOut += cell.bytes_out_total || 0;
          }}
        }}
      }}
      for (const [outcome, count] of Object.entries(outcomes)) {{
        jobNodes.push(row(kind + ' ' + outcome, count));
      }}
      if (bytesIn) jobNodes.push(row(kind + ' bytes in', bytesIn));
      if (bytesOut) jobNodes.push(row(kind + ' bytes out', bytesOut));
    }}
    cards.appendChild(card('Import/Export jobs', [bigMetric(jobTotal), ...jobNodes]));
    const failNodes = [];
    const failCounts = [];
    for (const kind of ['import', 'export']) {{
      for (const [code, byAdapter] of Object.entries((ie.failures || {{}})[kind] || {{}})) {{
        const total = Object.values(byAdapter).reduce((a, b) => a + b, 0);
        failCounts.push([kind + ' ' + code, total]);
      }}
    }}
    failCounts.sort((a, b) => b[1] - a[1]);
    for (const [label, total] of failCounts.slice(0, 8)) failNodes.push(row(label, total));
    const failTotal = failCounts.reduce((a, [, n]) => a + n, 0);
    cards.appendChild(card('Import/Export failures', [bigMetric(failTotal), ...failNodes]));
    // Export health (X8): failure rate, the alert, the whole-job p95 and the targets that fail.
    const eh = m.export_health || {{}}, alert = eh.alert || {{}}, dur = eh.job_duration_ms || {{}};
    const pct = (v) => v == null ? '—' : (v * 100).toFixed(1) + '%';
    const healthNodes = [];
    const alertBadge = document.createElement('span');
    alertBadge.className = 'badge ' + (alert.state === 'firing' ? 'bad' : badgeClass(alert.state));
    alertBadge.textContent = 'alert: ' + (alert.state || 'unknown');
    healthNodes.push(alertBadge);
    healthNodes.push(row('success rate', pct(eh.success_rate)));
    healthNodes.push(row('last ' + Math.round((alert.window_seconds ?? 0) / 60) + ' min',
      (alert.window_failed ?? 0) + ' of ' + (alert.window_jobs ?? 0) + ' failed'));
    healthNodes.push(row('alert at', pct(alert.threshold_rate) + ' of ' + (alert.min_jobs ?? 0) + '+ jobs'));
    healthNodes.push(row('p95 job time', dur.p95_upper_ms == null ? '—'
      : (dur.p95_over_last_bucket ? '> ' : '≤ ') + (dur.p95_upper_ms / 1000) + ' s'));
    for (const t of (eh.per_target || []).filter((t) => t.failed > 0).slice(0, 5)) {{
      healthNodes.push(row(t.target + ' failed', t.failed + ' (' + pct(t.failure_rate) + ')'));
    }}
    cards.appendChild(card('Export health', [bigMetric(pct(eh.failure_rate) + ' failed'), ...healthNodes]));
    // Job queue (JOB-1.9): totals, the alerts firing now, and every kind's queue. Read from the
    // job table, so these are the whole installation's numbers, not this replica's.
    const jq = data.jobs || {{}}, jt = jq.totals || {{}}, jobAlerts = jq.alerts || [];
    const age = (s) => s == null ? '—' : (s < 120 ? Math.round(s) + ' s' : (s / 60).toFixed(1) + ' min');
    const queueBadge = document.createElement('span');
    queueBadge.className = 'badge ' + (jq.status === 'firing' ? 'bad' : badgeClass(jq.status));
    queueBadge.textContent = jq.status === 'unavailable' ? 'queue unavailable'
      : 'alerts: ' + jobAlerts.length + ' firing';
    cards.appendChild(card('Job queue', [bigMetric((jt.queued ?? 0) + ' queued'), queueBadge,
      row('running', jt.running ?? 0), row('oldest wait', age(jt.oldest_queued_seconds)),
      row('last ' + Math.round((jq.window_seconds ?? 0) / 60) + ' min', (jt.succeeded ?? 0) + ' ok · '
        + (jt.failed ?? 0) + ' failed'),
      row('lease expiries', jt.lease_expiries ?? 0)]));
    const alertNodes = jobAlerts.length ? jobAlerts.map((a) => {{
      const r = row(a.alert, a.message); r.className = 'row firing'; return r;
    }}) : [row('firing', 'none')];
    alertNodes.push(row('schedules running late', (jq.schedules || []).filter((s) => s.alert === 'firing').length));
    cards.appendChild(card('Job alerts', alertNodes));
    const kindNodes = (jq.kinds || []).map((k) => {{
      const r = row(k.kind, (k.queued ?? 0) + ' queued · ' + (k.running ?? 0) + ' running · oldest '
        + age(k.oldest_queued_seconds) + ' · ' + (k.failed ?? 0) + ' failed · p95 '
        + age((k.duration_seconds || {{}}).p95));
      if (Object.values(k.alerts || {{}}).includes('firing')) r.className = 'row firing';
      return r;
    }});
    cards.appendChild(card('Jobs by kind', kindNodes, 'wide'));
  }}
  render(INITIAL);
  async function refresh() {{
    try {{ const r = await fetch('/v1/ops/status', {{ headers: {{ 'Accept': 'application/json' }} }});
      if (r.ok) render(await r.json()); }} catch (e) {{ /* keep last good render */ }}
  }}
  setInterval(refresh, 5000);
</script>
</body>
</html>
"""
