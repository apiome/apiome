"""Every piece of scheduled work: its schedule row, its job kind and its handler (JOB-1.4, #7902).

Until this step each timed sweep was an ``asyncio`` loop in ``app.main``'s startup. Each is now one
:class:`ScheduledJob`:

* a row of ``apiome.job_schedule`` named :attr:`ScheduledJob.name`, seeded by the scheduler with the
  interval the settings give (:mod:`app.job_scheduler`); an operator's later edit of the row wins;
* a job kind (:attr:`ScheduledJob.kind`) the scheduler enqueues once per due slot;
* a handler the worker's runner calls for that job (:mod:`app.job_runner`). A handler is the body of
  the old loop's tick, unchanged: it takes a database handle and does one pass.

One slot is one installation-wide job (no tenant): the sweep's own due-selection still decides which
tenants and rows the pass touches. Per-tenant jobs come when each engine moves (JOB-1.6, #7904).

The module also holds the retention jobs of #7787 — purge functions that shipped as "run from cron"
and that nothing called, and the purges V502 added for tables that had no retention — and the
retention of the job table itself. Every purge deletes in batches (:func:`_purge`).

**Missed slots.** Every schedule follows one rule, :data:`MISSED_RUN_ONCE`: a slot that comes due
late (the scheduler was down) is enqueued once, and the next slot is one interval after that; and a
slot that comes due while the schedule's previous job is still waiting or running is skipped.
"""

from __future__ import annotations

import inspect
import logging
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from .config import settings
from .job_contract import PRIORITY_BACKGROUND, JobKind, JobKindRegistry

__all__ = [
    "MISSED_RUN_ONCE",
    "RETENTION_LANE",
    "RETENTION_PURGE_MAX_BATCHES",
    "SCHEDULED_JOBS",
    "ScheduledJob",
    "clamp_retention_days",
    "scheduled_job",
    "scheduled_jobs_in_service",
    "scheduled_kinds",
]

log = logging.getLogger(__name__)

#: The missed-slot rule every schedule uses (see the module text).
MISSED_RUN_ONCE = "run_once"

#: Lane shared by the daily purges: they run one after another on one database handle.
RETENTION_LANE = "retention"

_DAY = 24 * 60 * 60


@dataclass(frozen=True)
class ScheduledJob:
    """One scheduled piece of work.

    Attributes:
        name: The ``apiome.job_schedule`` row's name; stable across releases.
        kind_name: Name of the job kind the scheduler enqueues and the runner handles
            (:attr:`kind` builds the kind).
        handler: Does one pass. Takes a database handle; plain or ``async``. Its return value, when
            it is small JSON, becomes the job's result.
        interval: Returns the default seconds between runs from the settings. A value of ``0`` or
            less seeds the row **disabled** with :attr:`disabled_interval`.
        description: One line for the docs table and the logs.
        setting: The environment variable that gives the default interval, if there is one.
        first_delay: Returns seconds from seeding to the first run; ``None`` waits one interval.
        disabled_interval: Interval a row seeded disabled gets (an interval must be positive).
        lane: Jobs of one lane never run at the same time in one worker and share a database
            handle. Defaults to :attr:`name` (each sweep on its own).
        missed: The missed-slot rule (always :data:`MISSED_RUN_ONCE`).
        lease_seconds: The kind's lease; the runner heartbeats three times per lease.
    """

    name: str
    kind_name: str
    handler: Callable[[Any], Any]
    interval: Callable[[Any], float]
    description: str
    setting: Optional[str] = None
    first_delay: Optional[Callable[[Any], float]] = None
    disabled_interval: float = 3600.0
    lane: str = ""
    missed: str = MISSED_RUN_ONCE
    lease_seconds: int = 60

    @property
    def kind(self) -> JobKind:
        """The job kind: one attempt (the next slot is the retry), background priority."""
        return JobKind(
            name=self.kind_name,
            max_attempts=1,
            lease_seconds=self.lease_seconds,
            priority=PRIORITY_BACKGROUND,
        )

    @property
    def lane_name(self) -> str:
        """The lane, :attr:`name` when none was given."""
        return self.lane or self.name

    @property
    def is_async(self) -> bool:
        """Whether the handler is a coroutine function (runs on the event loop)."""
        return inspect.iscoroutinefunction(self.handler)

    def default_interval_seconds(self, source: Any = None) -> float:
        """The interval a new row gets.

        Args:
            source: The settings object (defaults to :data:`app.config.settings`).

        Returns:
            The settings' interval when it is positive, else :attr:`disabled_interval`.
        """
        value = float(self.interval(source if source is not None else settings))
        return value if value > 0 else float(self.disabled_interval)

    def default_enabled(self, source: Any = None) -> bool:
        """Whether a new row is enabled: the settings' interval is positive."""
        return float(self.interval(source if source is not None else settings)) > 0

    def first_delay_seconds(self, source: Any = None) -> float:
        """Seconds from seeding to the first run (one interval unless :attr:`first_delay` says so)."""
        source = source if source is not None else settings
        if self.first_delay is not None:
            return max(0.0, float(self.first_delay(source)))
        return self.default_interval_seconds(source)


def clamp_retention_days(value: Any, default: int) -> int:
    """A retention window that can never reach into the future.

    Several purge functions put their cutoff at ``now - days`` without checking the sign, so a
    negative value would delete every row (#7787). Every purge handler passes its setting through
    here.

    Args:
        value: The configured days.
        default: Used when ``value`` is not a number.

    Returns:
        At least ``1``.
    """
    try:
        days = int(value)
    except (TypeError, ValueError):
        days = int(default)
    return max(1, days)


def _setting_off(name: str) -> Optional[Dict[str, Any]]:
    """A "skipped" result when the interval setting ``name`` is ``0`` or less, else ``None``.

    The four sweeps an operator turns off with a ``0`` interval keep honouring the setting even
    after their schedule row was seeded enabled.
    """
    if int(getattr(settings, name, 1) or 0) <= 0:
        return {"skipped": f"{name} is 0"}
    return None


# ── Handlers: the bodies of the old lifespan loops' ticks ────────────────────────────────────────


def _repository_refresh(db: Any) -> Any:
    """Enqueue re-imports for stale repository files, then run the catalog connectors (RAR-3.2)."""
    from .catalog_connector_sync import process_connector_refresh_sweep
    from .repository_refresh_sweep import process_repository_refresh_sweep

    enqueued = process_repository_refresh_sweep(db)
    # Catalog connectors share the tick, the kill switch and the tenant quota (CDG-1.1): one
    # refresh engine, two kinds of source.
    try:
        process_connector_refresh_sweep(db)
    except Exception:
        log.exception("catalog connector sweep")
    return enqueued


async def _url_import_refresh(db: Any) -> Any:
    """Re-check URL-sourced imports and refresh the changed ones (RAR-6.1)."""
    from .url_import_refresh_sweep import process_url_import_refresh_sweep

    return await process_url_import_refresh_sweep(db)


def _repository_quality(db: Any) -> Any:
    """Score one batch of newly discovered repository specs (REPO-2.8)."""
    from .repository_quality_sweep import process_repository_spec_quality_batch

    return process_repository_spec_quality_batch(db)


def _mcp_health(db: Any) -> Any:
    """Queue a reachability check for each due MCP catalog endpoint (MCAT-13.3, JOB-1.19)."""
    from .mcp_health_sweep import process_mcp_health_sweep

    return process_mcp_health_sweep(db)


def _mcp_discovery(db: Any) -> Any:
    """Queue a re-discovery for each MCP catalog endpoint whose cadence elapsed (MCAT-5.1, JOB-1.19)."""
    from .mcp_discovery_sweep import process_mcp_discovery_sweep

    return process_mcp_discovery_sweep(db)


async def _catalog_refresh(db: Any) -> Any:
    """Re-check the catalog items whose refresh cadence has elapsed (MFI-31.1)."""
    off = _setting_off("catalog_refresh_tick_seconds")
    if off:
        return off
    from .catalog_refresh_sweep import process_catalog_refresh_sweep

    return await process_catalog_refresh_sweep(db)


def _mcp_catalog_digest(db: Any) -> Any:
    """Compile and deliver the due per-tenant catalog digests (MCAT-19.5)."""
    from .mcp_catalog_digest_sweep import process_mcp_catalog_digest_sweep

    return process_mcp_catalog_digest_sweep(db)


def _catalog_graph(db: Any) -> Any:
    """Re-derive every catalog graph edge family for every tenant (CDG-3.1)."""
    from .catalog_graph import sweep

    sweep(db)
    return None


def _usage_index(db: Any) -> Any:
    """Roll up, finalize and prune the usage index (RDG-1.1, #5759)."""
    off = _setting_off("usage_sweep_interval_seconds")
    if off:
        return off
    from .usage_sweep import run_usage_sweep_with_settings

    run_usage_sweep_with_settings(db, settings)
    return None


def _lint_waiver_expiry(db: Any) -> Any:
    """Notify soon-expiring lint waivers (CLX-4.2, #4860)."""
    from .lint_waiver_expiry_sweep import process_lint_waiver_expiry_sweep

    return process_lint_waiver_expiry_sweep(db)


def _sdk_regen(db: Any) -> Any:
    """Regenerate and deliver the subscribed SDKs that publishes queued (SDK-4.3, JOB-1.17 #8000)."""
    from .sdk_regen_worker import process_sdk_regen_sweep, worker_apiome_version

    return process_sdk_regen_sweep(db, apiome_version=worker_apiome_version())


def _verification_schedule(db: Any) -> Any:
    """Run the due deployment verification schedules and alert on drift (CTG-4.4)."""
    from .verification_schedule_sweep import process_verification_schedule_sweep

    return process_verification_schedule_sweep(db)


def _contract_automation(db: Any) -> Any:
    """Queue and check contract runs, then send what finished runs raised (SCT-3.4, SCT-7.3)."""
    from .contract_automation import process_contract_automation_sweep
    from .contract_events import process_contract_events

    counts = process_contract_automation_sweep(db)
    # SCT-7.3 (#7414): tell owners and webhooks, also about runs started by hand.
    return {**counts, "events": process_contract_events(db)}


def _contract_draft_changes(db: Any) -> Any:
    """Queue a contract run for each changed draft of an automatic contract (SCT-3.4, #7572)."""
    from .contract_automation import process_contract_draft_sweep

    return process_contract_draft_sweep(db)


def _pact_remediation(db: Any) -> Any:
    """Remediate stale pacts and run the due scheduled Pact verifications (PFX-6.2, #6954)."""
    from .pact_remediation_sweep import process_pact_remediation_sweep

    return process_pact_remediation_sweep(db)


def _pact_migration_sync(db: Any) -> Any:
    """Run the due keep-in-sync passes of broker migrations (PFX-8.17, #7314)."""
    if not settings.pact_migration_sync_enabled:
        return {"skipped": "pact_migration_sync_enabled is false"}
    from .pact_migration_sync import process_migration_sync_sweep

    return process_migration_sync_sweep(db, limit=max(1, int(settings.pact_migration_sync_batch_size)))


def _async_job_retention(db: Any) -> Any:
    """Reap expired ``async_job`` rows and the retention work that shares their tick (IXH-6.3).

    A fault in one step never stops the others.
    """
    from .async_job_retention_sweep import process_async_job_retention_sweep
    from .operational_retention_sweep import process_operational_retention_sweep

    counts = process_async_job_retention_sweep(db)
    # Finished discovery jobs and expired Slate request data (DBP-1.18, #7201).
    try:
        process_operational_retention_sweep(db)
    except Exception:
        log.exception("operational retention sweep")
    # Contract runs (SCT-3.3, #7387): close runs whose process stopped, then prune past each
    # workspace's retention; SCT-3.4 (#7388): stale queue rows and old verdict-change events.
    try:
        from .contract_automation import fail_stale_queue, prune_contract_automation
        from .contract_run_store import fail_stale_runs, prune_contract_runs

        fail_stale_runs(db, stale_minutes=settings.contracts_run_stale_minutes)
        prune_contract_runs(db)
        fail_stale_queue(db, stale_minutes=settings.contracts_run_stale_minutes)
        prune_contract_automation(db)
    except Exception:
        log.exception("contract run retention")
    # Each workspace with Pacts clean-up on runs its rules once a day after 02:00 UTC
    # (PFX-8.14, #7311), before the purge below.
    try:
        from .pact_retention_policy_store import run_nightly_clean_up

        run_nightly_clean_up(db)
    except Exception:
        log.exception("pact nightly clean-up")
    # Pacticipants and versions deleted longer ago than their workspace's restore window
    # (PFX-1.11, #6924; PFX-8.14).
    try:
        from .pact_cleanup_store import purge_deleted

        purge_deleted(db)
    except Exception:
        log.exception("pact deletion purge")
    return counts


def _document_lifecycle(db: Any) -> Any:
    """Run the document lifecycle job (COA-5.10, #7086)."""
    off = _setting_off("document_lifecycle_interval_seconds")
    if off:
        return off
    from .document_lifecycle import run_document_lifecycle

    return run_document_lifecycle(db).as_dict()


def _repository_webhook_secret(db: Any) -> Any:
    """Close webhook signing-secret rotation windows (REPO-4.7, #2785)."""
    from .repository_webhook_secret_sweep import process_repository_webhook_secret_sweep

    return process_repository_webhook_secret_sweep(db)


def _repository_webhook_ip_range(db: Any) -> Any:
    """Refresh the cached provider webhook IP ranges that are due (REPO-7.6, #2804)."""
    from .repository_webhook_ip_allowlist import refresh_due_provider_ip_ranges

    return refresh_due_provider_ip_ranges(db)


def _agreement_lifecycle(db: Any) -> Any:
    """Run the agreement lifecycle engine (CAG-1.6, #6980).

    While ``FEATURE_AGREEMENTS`` is off (SCP-6, #8041) the scheduler does not run this sweep; a job
    of it still queued from before ends ``cancelled`` with the reason, not retried.
    """
    from .agreements_feature import refuse_when_off

    refuse_when_off()
    off = _setting_off("agreement_lifecycle_interval_seconds")
    if off:
        return off
    from .agreement_lifecycle import process_agreement_lifecycle

    return process_agreement_lifecycle(db)


def _alert_rules(db: Any) -> Any:
    """Work out the alert rules since the last run; record their periods and incidents (OPS-1.17, #8190)."""
    from .ops_incidents import process_alert_rules

    return process_alert_rules(db)


def _product_use(db: Any) -> Any:
    """Count what people do with Apiome and write the counts to the metrics database (OPS-1.16, #8189)."""
    from .product_use import process_product_use

    return process_product_use(db)


# ── Retention (#7787) ────────────────────────────────────────────────────────────────────────────

#: Most batches one run of the job-table retention takes (each up to the batch size).
JOB_RETENTION_MAX_BATCHES = 20


def _job_retention(db: Any) -> Dict[str, int]:
    """Move finished jobs to ``apiome.job_history`` and prune old history (JOB-1.2, #7900).

    Calls ``apiome.prune_finished_jobs`` in batches until one comes back short.

    Returns:
        ``jobs_deleted`` and ``history_pruned``.
    """
    keep_hours = max(1, int(settings.job_retention_hours))
    history_days = clamp_retention_days(settings.job_history_retention_days, 30)
    batch = max(1, int(settings.job_retention_batch_size))
    deleted = pruned = 0
    for _ in range(JOB_RETENTION_MAX_BATCHES):
        rows = db.execute_query(
            "SELECT jobs_deleted, history_pruned FROM apiome.prune_finished_jobs("
            "make_interval(hours => %s), make_interval(days => %s), %s, NULL)",
            (keep_hours, history_days, batch),
        )
        row = rows[0] if rows else {}
        step_deleted = int(row.get("jobs_deleted") or 0)
        step_pruned = int(row.get("history_pruned") or 0)
        deleted += step_deleted
        pruned += step_pruned
        if step_deleted < batch and step_pruned < batch:
            break
    return {"jobs_deleted": deleted, "history_pruned": pruned}


#: Most batches one run of a purge takes (each up to ``retention_purge_batch_size`` rows). A
#: backlog larger than that is finished by the next runs.
RETENTION_PURGE_MAX_BATCHES = 50


def _purge(function: str, days_setting: Optional[str], default_days: int) -> Callable[[Any], Dict[str, int]]:
    """Build the handler that calls one batched ``apiome.purge_*`` function (V502).

    Each call deletes at most one batch and commits; the handler repeats it until a call comes
    back short or :data:`RETENTION_PURGE_MAX_BATCHES` were taken, so no purge holds one long
    transaction.

    Args:
        function: The SQL function's name without schema (a fixed name from this module).
        days_setting: The setting holding its retention days; ``None`` for a function without a
            retention argument (it works by the rows' own expiry or state).
        default_days: The function's own default, used when the setting is unreadable.

    Returns:
        A handler returning ``{"purged": n, "batches": b}``.
    """

    def handler(db: Any) -> Dict[str, int]:
        try:
            batch = max(1, int(getattr(settings, "retention_purge_batch_size", 10000)))
        except (TypeError, ValueError):
            batch = 10000
        if days_setting is None:
            query, params = f"SELECT apiome.{function}(%s) AS purged", (batch,)
        else:
            days = clamp_retention_days(getattr(settings, days_setting, default_days), default_days)
            query, params = f"SELECT apiome.{function}(%s, %s) AS purged", (days, batch)
        purged = batches = 0
        for _ in range(RETENTION_PURGE_MAX_BATCHES):
            rows = db.execute_query(query, params)
            step = int((rows[0].get("purged") if rows else 0) or 0)
            purged += step
            batches += 1
            if step < batch:
                break
        return {"purged": purged, "batches": batches}

    handler.__name__ = function
    handler.__doc__ = f"Call ``apiome.{function}`` in batches (#7787)."
    return handler


def _purge_job(slug: str, function: str, days_setting: Optional[str], default_days: int, what: str) -> ScheduledJob:
    """A daily retention job in the shared lane.

    Args:
        slug: Short name: the schedule is ``retention_<slug>``, the kind ``retention.<slug>``.
        function: The SQL purge function.
        days_setting: Its retention-days setting, or ``None``.
        default_days: Its default retention.
        what: What it deletes, for the docs table.
    """
    return ScheduledJob(
        name=f"retention_{slug}",
        kind_name=f"retention.{slug}",
        handler=_purge(function, days_setting, default_days),
        interval=lambda s: int(s.retention_purge_interval_seconds),
        description=what,
        setting="APIOME_RETENTION_PURGE_INTERVAL_SECONDS",
        disabled_interval=float(_DAY),
        lane=RETENTION_LANE,
        lease_seconds=300,
    )


#: Most tenants one run purges; the rest wait for the next run.
TENANT_PURGE_MAX_TENANTS = 20

#: Most ``purge_tenant`` steps one run takes, all tenants together. A tenant that needs more is
#: finished by the next runs: the purge goes on where it stopped.
TENANT_PURGE_MAX_STEPS = 2000


def _purge_deleted_tenants(db: Any) -> Dict[str, int]:
    """Permanently delete tenants whose restore window has ended (#7782, V514).

    ``apiome.purge_tenant`` deletes a bounded number of rows a call and each call commits, so no
    transaction is long. A tenant that fails is logged and does not stop the others.

    Args:
        db: Database handle.

    Returns:
        ``{"tenants_purged": n, "steps": s}``.

    Raises:
        RuntimeError: When a tenant could not be purged, after the others were, so that the job is
            recorded as failed.
    """
    days = clamp_retention_days(settings.tenant_purge_grace_days, 30)
    batch = max(1, int(settings.retention_purge_batch_size))
    due = db.execute_query(
        "SELECT tenant_id::text AS tenant_id FROM apiome.tenant_purges_due(%s, %s)",
        (days, TENANT_PURGE_MAX_TENANTS),
    )
    purged = steps = 0
    failed: List[str] = []
    for tenant_id in [row["tenant_id"] for row in due or []]:
        try:
            while steps < TENANT_PURGE_MAX_STEPS:
                steps += 1
                rows = db.execute_query("SELECT apiome.purge_tenant(%s::uuid, %s) AS done", (tenant_id, batch))
                if rows and rows[0]["done"]:
                    purged += 1
                    log.info("tenant %s permanently deleted", tenant_id)
                    break
        except Exception:
            log.exception("tenant purge of %s", tenant_id)
            failed.append(tenant_id)
    if failed:
        raise RuntimeError(f"{len(failed)} tenant(s) could not be purged: {', '.join(failed)}")
    return {"tenants_purged": purged, "steps": steps}


def _floor(setting: str, minimum: int) -> Callable[[Any], float]:
    """An interval read from ``setting`` and never below ``minimum`` seconds."""
    return lambda s: max(minimum, int(getattr(s, setting)))


def _raw(setting: str) -> Callable[[Any], float]:
    """An interval read from ``setting`` as it is (``0`` or less seeds the row disabled)."""
    return lambda s: int(getattr(s, setting))


def _fixed(seconds: float) -> Callable[[Any], float]:
    """A fixed interval."""
    return lambda _s: seconds


def _catalog_graph_interval(_s: Any) -> float:
    """The catalog graph's nightly interval (owned by :mod:`app.catalog_graph`)."""
    from .catalog_graph import SWEEP_INTERVAL_SECONDS

    return float(SWEEP_INTERVAL_SECONDS)


#: Every scheduled job, in the order of the docs table.
SCHEDULED_JOBS: List[ScheduledJob] = [
    ScheduledJob(
        "repository_refresh",
        "sweep.repository_refresh",
        _repository_refresh,
        _floor("refresh_min_interval_seconds", 1),
        "Queue re-imports for stale repository files; run due API sources",
        setting="APIOME_REFRESH_MIN_INTERVAL",
    ),
    ScheduledJob(
        "url_import_refresh",
        "sweep.url_import_refresh",
        _url_import_refresh,
        _floor("refresh_min_interval_seconds", 1),
        "Re-check URL imports and refresh the changed ones",
        setting="APIOME_REFRESH_MIN_INTERVAL",
    ),
    ScheduledJob(
        "repository_quality",
        "sweep.repository_quality",
        _repository_quality,
        _floor("repository_quality_interval_seconds", 1),
        "Score one batch of newly discovered repository specs",
        setting="APIOME_REPOSITORY_QUALITY_INTERVAL",
    ),
    ScheduledJob(
        "mcp_health",
        "sweep.mcp_health",
        _mcp_health,
        _floor("mcp_health_min_interval_seconds", 1),
        "Queue an uptime check for each MCP server whose check is due",
        setting="APIOME_MCP_HEALTH_MIN_INTERVAL",
    ),
    ScheduledJob(
        "mcp_discovery",
        "sweep.mcp_discovery",
        _mcp_discovery,
        _floor("mcp_discovery_min_interval_seconds", 1),
        "Queue a re-discovery for each MCP server whose cadence elapsed",
        setting="APIOME_MCP_DISCOVERY_MIN_INTERVAL",
    ),
    ScheduledJob(
        "catalog_refresh",
        "sweep.catalog_refresh",
        _catalog_refresh,
        _raw("catalog_refresh_tick_seconds"),
        "Re-check library items whose refresh is due",
        setting="APIOME_CATALOG_REFRESH_TICK",
        disabled_interval=60.0,
    ),
    ScheduledJob(
        "mcp_catalog_digest",
        "sweep.mcp_catalog_digest",
        _mcp_catalog_digest,
        _floor("mcp_digest_min_interval_seconds", 1),
        "Compile and send the API Library digests that are due",
        setting="APIOME_MCP_DIGEST_MIN_INTERVAL",
    ),
    ScheduledJob(
        "catalog_graph",
        "sweep.catalog_graph",
        _catalog_graph,
        _catalog_graph_interval,
        "Re-derive the API Library graph's edges for every workspace",
        lease_seconds=300,
    ),
    ScheduledJob(
        "usage_index",
        "sweep.usage_index",
        _usage_index,
        _raw("usage_sweep_interval_seconds"),
        "Roll up, finalize and prune the usage index",
        setting="APIOME_USAGE_SWEEP_INTERVAL_SECONDS",
        lease_seconds=300,
    ),
    ScheduledJob(
        "lint_waiver_expiry",
        "sweep.lint_waiver_expiry",
        _lint_waiver_expiry,
        _fixed(300),
        "Notify lint waivers that expire soon",
    ),
    ScheduledJob(
        "verification_schedule",
        "sweep.verification_schedule",
        _verification_schedule,
        _floor("verification_schedule_interval_seconds", 1),
        "Run the deployment verification schedules that are due",
        setting="APIOME_VERIFICATION_SCHEDULE_INTERVAL",
    ),
    ScheduledJob(
        "contract_automation",
        "sweep.contract_automation",
        _contract_automation,
        _floor("contracts_automation_interval_seconds", 1),
        "Queue and check contract runs; send their notifications",
        setting="APIOME_CONTRACTS_AUTOMATION_INTERVAL_SECONDS",
    ),
    ScheduledJob(
        "contract_draft_changes",
        "sweep.contract_draft_changes",
        _contract_draft_changes,
        _floor("contracts_draft_sweep_interval_seconds", 1),
        "Queue contract runs for drafts changed since the last pass",
        setting="APIOME_CONTRACTS_DRAFT_SWEEP_INTERVAL_SECONDS",
    ),
    ScheduledJob(
        "pact_remediation",
        "sweep.pact_remediation",
        _pact_remediation,
        _floor("pact_remediation_interval_seconds", 30),
        "Remediate stale pacts; run due scheduled Pact verifications",
        setting="APIOME_PACT_REMEDIATION_INTERVAL",
    ),
    ScheduledJob(
        "pact_migration_sync",
        "sweep.pact_migration_sync",
        _pact_migration_sync,
        _floor("pact_migration_sync_interval_seconds", 15),
        "Run the due keep-in-sync passes of broker migrations",
        setting="APIOME_PACT_MIGRATION_SYNC_INTERVAL",
    ),
    ScheduledJob(
        "async_job_retention",
        "sweep.async_job_retention",
        _async_job_retention,
        _fixed(300),
        "Reap expired import and export jobs, contract runs and deleted pacts",
        lease_seconds=300,
    ),
    ScheduledJob(
        "document_lifecycle",
        "sweep.document_lifecycle",
        _document_lifecycle,
        _raw("document_lifecycle_interval_seconds"),
        "Delete unused stored documents; re-hash a sample",
        setting="APIOME_DOCUMENT_LIFECYCLE_INTERVAL_SECONDS",
        disabled_interval=float(_DAY),
        lease_seconds=300,
    ),
    ScheduledJob(
        "repository_webhook_secret",
        "sweep.repository_webhook_secret",
        _repository_webhook_secret,
        _fixed(300),
        "Close webhook signing-secret rotation windows",
    ),
    ScheduledJob(
        "repository_webhook_ip_range",
        "sweep.repository_webhook_ip_range",
        _repository_webhook_ip_range,
        _fixed(3600),
        "Refresh the providers' webhook IP ranges that are due",
        # A fresh deployment has ranges to filter on within its first minute.
        first_delay=_fixed(20),
    ),
    ScheduledJob(
        "agreement_lifecycle",
        "sweep.agreement_lifecycle",
        _agreement_lifecycle,
        _raw("agreement_lifecycle_interval_seconds"),
        "Expire, flag and renew agreements; send renewal notices",
        setting="APIOME_AGREEMENT_LIFECYCLE_INTERVAL_SECONDS",
        first_delay=lambda s: min(60, max(0, int(s.agreement_lifecycle_interval_seconds))),
    ),
    ScheduledJob(
        "sdk_regen",
        "sweep.sdk_regen",
        _sdk_regen,
        _floor("sdk_regen_interval_seconds", 1),
        "Regenerate and deliver subscribed SDKs after a publish",
        setting="APIOME_SDK_REGEN_INTERVAL",
        lease_seconds=300,
    ),
    ScheduledJob(
        "alert_rules",
        "sweep.alert_rules",
        _alert_rules,
        _fixed(60),
        "Work out the alert rules from the metrics history; record incidents",
    ),
    ScheduledJob(
        "product_use",
        "sweep.product_use",
        _product_use,
        _fixed(3600),
        "Count projects, active workspaces, quality scores and sign-up steps for the dashboard",
        # A new installation has its first counts soon, not after an hour.
        first_delay=_fixed(60),
    ),
    ScheduledJob(
        "retention_jobs",
        "retention.jobs",
        _job_retention,
        _raw("job_retention_interval_seconds"),
        "Move finished jobs to the job history; prune old history",
        setting="APIOME_JOB_RETENTION_INTERVAL_SECONDS",
        disabled_interval=900.0,
        lane=RETENTION_LANE,
        lease_seconds=300,
    ),
    _purge_job(
        "verification_evidence",
        "purge_verification_evidence",
        "verification_evidence_retention_days",
        365,
        "Delete verification runs older than the retention",
    ),
    _purge_job(
        "verification_target_audit",
        "purge_verification_target_audit",
        "verification_target_audit_retention_days",
        365,
        "Delete verification-target audit entries older than the retention",
    ),
    _purge_job(
        "payload_analysis",
        "purge_payload_analysis",
        "payload_analysis_retention_days",
        90,
        "Delete superseded payload analyses older than the retention",
    ),
    _purge_job(
        "conversion_evidence_snapshots",
        "purge_conversion_evidence_snapshots",
        "conversion_evidence_snapshot_retention_days",
        90,
        "Delete conversion evidence snapshots nothing refers to",
    ),
    _purge_job(
        "preservation_claims",
        "purge_preservation_claims",
        "preservation_claim_retention_days",
        30,
        "Delete preservation claims removed longer ago than the retention",
    ),
    _purge_job(
        "mock_capture_exchanges",
        "purge_mock_capture_exchanges",
        None,
        0,
        "Delete captured mock traffic past its expiry",
    ),
    _purge_job(
        "provider_verification_reports",
        "purge_provider_verification_reports",
        "provider_verification_report_retention_days",
        365,
        "Delete provider verification reports older than the retention",
    ),
    _purge_job(
        "verification_schedule_runs",
        "purge_verification_schedule_runs",
        "verification_schedule_run_retention_days",
        365,
        "Delete verification schedule runs older than the retention",
    ),
    _purge_job(
        "security_probe_reports",
        "purge_security_probe_reports",
        "security_probe_report_retention_days",
        365,
        "Delete security probe reports older than the retention",
    ),
    _purge_job(
        "export_git_delivery_runs",
        "purge_export_git_delivery_runs",
        "export_run_retention_days",
        90,
        "Delete export git delivery runs older than the retention",
    ),
    _purge_job(
        "export_webhook_delivery_runs",
        "purge_export_webhook_delivery_runs",
        "export_run_retention_days",
        90,
        "Delete export webhook delivery runs older than the retention",
    ),
    _purge_job(
        "export_object_storage_delivery_runs",
        "purge_export_object_storage_delivery_runs",
        "export_run_retention_days",
        90,
        "Delete export object-storage delivery runs older than the retention",
    ),
    _purge_job(
        "export_auto_runs",
        "purge_export_auto_runs",
        "export_run_retention_days",
        90,
        "Delete auto-export runs older than the retention",
    ),
    _purge_job(
        "export_webhook_payloads",
        "scrub_export_webhook_delivery_runs",
        None,
        0,
        "Clear the body and URL token of finished export webhook deliveries",
    ),
    _purge_job(
        "portal_magic_links",
        "purge_portal_magic_links",
        "portal_magic_link_retention_days",
        7,
        "Delete portal sign-in links that expired longer ago than the retention",
    ),
    _purge_job(
        "portal_reader_sessions",
        "purge_portal_reader_sessions",
        "portal_reader_session_retention_days",
        30,
        "Delete portal reader sessions that expired longer ago than the retention",
    ),
    _purge_job(
        "email_verification_tokens",
        "purge_email_verification_tokens",
        "email_verification_token_retention_days",
        7,
        "Delete e-mail verification links that expired longer ago than the retention",
    ),
    _purge_job(
        "quality_snapshots",
        "purge_quality_snapshots",
        "quality_snapshot_retention_days",
        730,
        "Delete quality snapshots older than the retention, keeping each version's newest",
    ),
    ScheduledJob(
        "retention_deleted_tenants",
        "retention.deleted_tenants",
        _purge_deleted_tenants,
        _raw("retention_purge_interval_seconds"),
        "Permanently delete tenants whose restore window has ended",
        setting="APIOME_RETENTION_PURGE_INTERVAL_SECONDS",
        disabled_interval=float(_DAY),
        lane=RETENTION_LANE,
        lease_seconds=300,
    ),
]

_BY_NAME: Dict[str, ScheduledJob] = {job.name: job for job in SCHEDULED_JOBS}


def scheduled_job(name: str) -> Optional[ScheduledJob]:
    """The scheduled job whose schedule row is ``name``, or ``None`` (a newer release's row)."""
    return _BY_NAME.get(name)


def scheduled_jobs_in_service(source: Any = None) -> List[ScheduledJob]:
    """The scheduled jobs the scheduler runs on this server.

    Every job of :data:`SCHEDULED_JOBS` except the ones a server switch turns off: the agreement
    lifecycle sweep while ``FEATURE_AGREEMENTS`` is off (SCP-6, #8041). Its handler stays
    registered, so a job of it queued before the switch went off is cancelled, not left waiting.

    Args:
        source: A settings object; :data:`app.config.settings` when left out.

    Returns:
        The jobs, in :data:`SCHEDULED_JOBS` order.
    """
    from .agreements_feature import scheduled_jobs_in_service as in_service

    return in_service(SCHEDULED_JOBS, source)


def scheduled_kinds() -> JobKindRegistry:
    """A registry of every scheduled job's kind."""
    return JobKindRegistry(job.kind for job in SCHEDULED_JOBS)
