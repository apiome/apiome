import hashlib
import hmac
import logging
from typing import Literal, Optional

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

# Insecure development-only JWT secret. Used (with a warning) when no secret is configured
# outside production; production fails closed instead — see Settings.effective_jwt_secret.
INSECURE_JWT_SECRET_FALLBACK = "your-secret-key-here"

# Insecure development-only Slate artifact signing key (APX-3.1, private-suite#2456). Used
# (with a warning) outside production; production fails closed instead — see
# Settings.effective_slate_artifact_signing_key.
INSECURE_SLATE_SIGNING_KEY_FALLBACK = "slate-artifact-signing-key-development-only"

# Insecure development-only secret for deriving custom-domain ownership tokens (Slate 10.1,
# private-suite#119). Used (with a warning) outside production; production fails closed — see
# Settings.effective_slate_domain_verification_secret.
INSECURE_SLATE_DOMAIN_SECRET_FALLBACK = "slate-domain-verification-development-only"

# Default CORS allow-list applied when APIOME_CORS_ALLOWED_ORIGINS is unset.
DEFAULT_CORS_ORIGINS = [
    "http://localhost:3000",  # apiome-ui (main app)
    "http://localhost:3001",  # alternate Next.js port
    "http://localhost:3003",  # studio (designer)
]

# Default CORS origin regex applied when APIOME_CORS_ALLOWED_ORIGIN_REGEX is unset.
DEFAULT_CORS_ORIGIN_REGEX = r"https://.*\.apiome\.app"


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    # Database settings - can use DATABASE_URL directly or build from components
    database_url: Optional[str] = None
    postgres_user: str = "postgres"
    postgres_password: str = "password"
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "apiome"
    #: Idle database connections kept for reuse. Each thread that touches the database holds one
    #: connection while it lives, so connections in use are bounded by the server's worker threads.
    db_pool_max_idle: int = 10
    #: Most database connections one process may have in use at once, across every ``Database``
    #: handle (``0`` = no cap). Past it ``Database.connect`` raises ``ConnectionPoolExhausted``
    #: instead of opening another one. Size it so ``db_pool_max_in_use x replicas`` stays below the
    #: server's ``max_connections`` (DBP-1.2, #7185).
    db_pool_max_in_use: int = 80
    #: Most request handlers that may run at once on worker threads. Route handlers that touch the
    #: database are plain ``def`` (or hop there with ``run_in_threadpool``), so this is also the
    #: most database connections requests hold at once. Capped at half of ``db_pool_max_in_use``
    #: so background sweeps, imports and exports keep the other half (DBP-1.4, #7187).
    request_thread_pool_size: int = 40
    #: Seconds to wait for a new database connection before giving up (``0`` waits forever).
    db_connect_timeout_seconds: int = 10
    #: Milliseconds a statement may wait for a lock before it fails instead of hanging (``0`` = no
    #: limit). A lock wait holds its worker thread and connection, so an unbounded one would pin
    #: them for good.
    db_lock_timeout_ms: int = 30000
    #: Milliseconds a connection may sit inside an open transaction doing nothing before PostgreSQL
    #: ends the session and releases its locks (``0`` = no limit).
    db_idle_in_transaction_timeout_ms: int = 300000
    #: Milliseconds one statement may run on a request connection (``0`` = no limit). Imports,
    #: exports, migrations and background sweeps run under ``db_long_statement_timeout_ms`` instead
    #: (``app.db_timeouts.long_statements``, DBP-1.2, #7185).
    db_statement_timeout_ms: int = 30000
    #: Milliseconds one statement may run inside ``long_statements()``: imports, exports, document
    #: migrations and background sweeps (``0`` = no limit).
    db_long_statement_timeout_ms: int = 1800000
    #: Seconds a user's resolved tenant access, administrator flag and permissions are reused
    #: across requests on one API instance (``0`` = resolve on every request). Changes made
    #: through this instance apply at once; changes made elsewhere (the web app, another
    #: instance) apply within this many seconds (DBP-1.3, #7186).
    auth_cache_ttl_seconds: float = 30.0
    #: Seconds a verified API key skips its bcrypt check on one API instance (``0`` = verify on
    #: every request). The key's row is still checked on every request, so a revoked, disabled,
    #: expired or regenerated key is refused on its next request either way (DBP-1.3, #7186).
    api_key_cache_ttl_seconds: float = 60.0
    #: Most entries each of the two caches above keeps before dropping the oldest.
    auth_cache_max_entries: int = 10000
    #: Seconds an API instance reuses the public Browse directory's statistics, tenant list and
    #: facet counts (``GET /v1/browse/tenants``). The same number is the response's
    #: ``Cache-Control`` ``max-age``. ``0`` reads on every request and answers ``no-store``; values
    #: above 300 are treated as 300 (DBP-1.16, #7199).
    browse_public_cache_ttl_seconds: float = 120.0
    #: Most directory answers (one per distinct query) kept before the oldest is dropped.
    browse_public_cache_max_entries: int = 512
    #: Seconds an API instance reuses a tenant's MCP catalog insight
    #: (``GET /v1/mcp/{tenant}/insight/catalog``). ``0`` reads on every request; values above
    #: 300 are treated as 300. A discovery or publish shows on the dashboard within this
    #: interval (DBP-1.17, #7200).
    mcp_catalog_insight_cache_ttl_seconds: float = 30.0
    #: Most tenants whose insight is kept at once before the oldest is dropped.
    mcp_catalog_insight_cache_max_entries: int = 1000

    host: str = "0.0.0.0"
    port: int = 8000
    reload: bool = True

    # Process role (JOB-1.3, #7901). One image, four ways to start it:
    #   api        serves the REST API; starts no background sweep and runs no job handler.
    #   worker     drains the work queues (webhook delivery, repository scans, MCP discovery,
    #              SDK regeneration, auto-exports) and runs the scheduled jobs (refreshes,
    #              roll-ups, expiry, retention, lifecycle); serves only health and metrics.
    #   scheduler  decides which schedules are due and enqueues a job for each; runs no handler;
    #              serves only health and metrics.
    #   all        everything in one process, for local development and single-container
    #              installs (the default).
    # Which task belongs to which role is ``app.process_role.SWEEP_ROLES``.
    role: Literal["api", "worker", "scheduler", "all"] = Field(
        default="all",
        validation_alias=AliasChoices("APIOME_ROLE", "role"),
    )
    #: Port of the health and metrics endpoint a ``worker`` or ``scheduler`` serves (``/livez``,
    #: ``/readyz``, ``/health``, ``/metrics``). Never published; orchestration probes it.
    role_health_port: int = Field(
        default=8001,
        ge=1,
        le=65535,
        validation_alias=AliasChoices("APIOME_ROLE_HEALTH_PORT", "role_health_port"),
    )
    #: Seconds shutdown waits for sweep ticks already running to finish before it closes their
    #: database connections. Keep it below the orchestrator's stop timeout (compose
    #: ``stop_grace_period``, Kubernetes ``terminationGracePeriodSeconds``).
    shutdown_grace_seconds: float = Field(
        default=25.0,
        ge=0,
        validation_alias=AliasChoices("APIOME_SHUTDOWN_GRACE_SECONDS", "shutdown_grace_seconds"),
    )

    # Scheduler and scheduled jobs (JOB-1.4, #7902). Each timed sweep is a row of
    # ``apiome.job_schedule`` plus a job kind (``app.scheduled_jobs``). The interval settings of
    # the sweeps (``APIOME_REFRESH_MIN_INTERVAL`` and the others) are the **defaults** a row is
    # created with on the scheduler's first start; after that the row is what counts.
    #
    # job_scheduler_poll_seconds      How often the active scheduler looks for due schedules.
    # job_scheduler_standby_seconds   How often a standby scheduler asks for the leader lock.
    # job_runner_poll_seconds         The worker's slow scan: how often it looks for due jobs when
    #                                 no notification woke it (retries coming due, a lost
    #                                 notification) and applies the stuck-job rule.
    # job_runner_concurrency          Slots of the ``scheduled`` pool: most scheduled jobs one
    #                                 worker runs at once. Each holds a database connection, so
    #                                 keep the pools' total well below DB_POOL_MAX_IN_USE.
    job_scheduler_poll_seconds: float = Field(
        default=2.0,
        gt=0,
        validation_alias=AliasChoices("APIOME_JOB_SCHEDULER_POLL_SECONDS", "job_scheduler_poll_seconds"),
    )
    job_scheduler_standby_seconds: float = Field(
        default=5.0,
        gt=0,
        validation_alias=AliasChoices("APIOME_JOB_SCHEDULER_STANDBY_SECONDS", "job_scheduler_standby_seconds"),
    )
    job_runner_poll_seconds: float = Field(
        default=5.0,
        gt=0,
        validation_alias=AliasChoices("APIOME_JOB_RUNNER_POLL_SECONDS", "job_runner_poll_seconds"),
    )
    job_runner_concurrency: int = Field(
        default=4,
        ge=1,
        le=64,
        validation_alias=AliasChoices("APIOME_JOB_RUNNER_CONCURRENCY", "job_runner_concurrency"),
    )
    # The job runner (JOB-1.5, #7903): worker pools, wake-up and child processes
    # (``app.job_pools``, ``app.job_listener``, ``app.job_child``).
    #
    # job_pools                    JSON object of pool name to {"kinds": [...], "size": n,
    #                              "per_tenant": n|null}. Adds pools, or changes ``scheduled`` and
    #                              ``default``. Empty: only those two.
    # job_worker_pools             Comma-separated pool names this worker runs. Empty: every pool.
    # job_pool_default_size        Slots of the ``default`` pool (every kind no other pool names).
    # job_pool_default_per_tenant  Most of those slots one tenant holds in one worker. Keep it
    #                              below the size, so a slot is always open to other tenants.
    # job_listen                   Wake up on the database's notification of a queued job. Off:
    #                              the worker finds jobs by the slow scan alone.
    # job_child_kill_grace_seconds Seconds a job's child process gets between SIGTERM and SIGKILL.
    job_pools: str = Field(default="", validation_alias=AliasChoices("APIOME_JOB_POOLS", "job_pools"))
    job_worker_pools: str = Field(
        default="", validation_alias=AliasChoices("APIOME_JOB_WORKER_POOLS", "job_worker_pools")
    )
    job_pool_default_size: int = Field(
        default=4,
        ge=1,
        le=64,
        validation_alias=AliasChoices("APIOME_JOB_POOL_DEFAULT_SIZE", "job_pool_default_size"),
    )
    job_pool_default_per_tenant: int = Field(
        default=2,
        ge=1,
        le=64,
        validation_alias=AliasChoices("APIOME_JOB_POOL_DEFAULT_PER_TENANT", "job_pool_default_per_tenant"),
    )
    job_listen: bool = Field(default=True, validation_alias=AliasChoices("APIOME_JOB_LISTEN", "job_listen"))
    job_child_kill_grace_seconds: float = Field(
        default=5.0,
        ge=0,
        le=300,
        validation_alias=AliasChoices("APIOME_JOB_CHILD_KILL_GRACE_SECONDS", "job_child_kill_grace_seconds"),
    )
    # On-demand job kinds (JOB-1.6, #7904): engine work the API submits and the worker runs.
    #
    # spec_import_max_concurrent_workers  Most specification imports (``import.spec``) one worker
    #                                     runs at once, across all tenants (#7548). Each is a child
    #                                     process, and an OpenAPI import also starts a node process.
    # spec_import_time_limit_seconds      Longest one import may run before the worker stops it and
    #                                     the import fails. 0: no limit.
    spec_import_max_concurrent_workers: int = Field(
        default=2,
        ge=1,
        le=64,
        validation_alias=AliasChoices(
            "SPEC_IMPORT_MAX_CONCURRENT_WORKERS",
            "APIOME_SPEC_IMPORT_MAX_CONCURRENT_WORKERS",
            "spec_import_max_concurrent_workers",
        ),
    )
    spec_import_time_limit_seconds: float = Field(
        default=1800.0,
        ge=0,
        validation_alias=AliasChoices(
            "SPEC_IMPORT_TIME_LIMIT_SECONDS",
            "APIOME_SPEC_IMPORT_TIME_LIMIT_SECONDS",
            "spec_import_time_limit_seconds",
        ),
    )
    # catalog_import_max_concurrent_workers  Most catalog imports (``import.catalog``: re-upload,
    #                                        refresh, connector sync, migration, OpenAPI upgrade,
    #                                        schema registry) one worker runs at once (JOB-1.13).
    # catalog_import_time_limit_seconds      Longest one catalog import may run before the worker
    #                                        stops it and it fails. 0: no limit.
    # catalog_import_wait_seconds            Longest a caller waits for its catalog import, queue
    #                                        time included. At the end the job is cancelled and
    #                                        the caller sees a failed import.
    catalog_import_max_concurrent_workers: int = Field(
        default=2,
        ge=1,
        le=64,
        validation_alias=AliasChoices(
            "CATALOG_IMPORT_MAX_CONCURRENT_WORKERS",
            "APIOME_CATALOG_IMPORT_MAX_CONCURRENT_WORKERS",
            "catalog_import_max_concurrent_workers",
        ),
    )
    catalog_import_time_limit_seconds: float = Field(
        default=900.0,
        ge=0,
        validation_alias=AliasChoices(
            "CATALOG_IMPORT_TIME_LIMIT_SECONDS",
            "APIOME_CATALOG_IMPORT_TIME_LIMIT_SECONDS",
            "catalog_import_time_limit_seconds",
        ),
    )
    catalog_import_wait_seconds: float = Field(
        default=1200.0,
        gt=0,
        validation_alias=AliasChoices(
            "CATALOG_IMPORT_WAIT_SECONDS",
            "APIOME_CATALOG_IMPORT_WAIT_SECONDS",
            "catalog_import_wait_seconds",
        ),
    )
    # lint_max_concurrent_workers  Most whole-document lint runs (``lint.revision``, JOB-1.15,
    #                              #7998), and as many ``lint.capture`` scorings, one worker runs
    #                              at once, across all tenants. Each is a child process.
    # lint_time_limit_seconds      Longest one lint run may take before the worker stops it and
    #                              the run fails. 0: no limit.
    lint_max_concurrent_workers: int = Field(
        default=2,
        ge=1,
        le=64,
        validation_alias=AliasChoices(
            "LINT_MAX_CONCURRENT_WORKERS",
            "APIOME_LINT_MAX_CONCURRENT_WORKERS",
            "lint_max_concurrent_workers",
        ),
    )
    lint_time_limit_seconds: float = Field(
        default=600.0,
        ge=0,
        validation_alias=AliasChoices(
            "LINT_TIME_LIMIT_SECONDS",
            "APIOME_LINT_TIME_LIMIT_SECONDS",
            "lint_time_limit_seconds",
        ),
    )
    # Conversion and round-trip jobs (``convert.preview``, ``convert.commit``,
    # ``convert.roundtrip``; JOB-1.16, #7999).
    #
    # conversion_max_concurrent_workers  Most previews, and as many round-trips, one worker runs at
    #                                    once across all tenants. Each is a child process. A worker
    #                                    runs one commit at a time whatever this says.
    # conversion_time_limit_seconds      Longest one conversion or round-trip may run before the
    #                                    worker stops it and the job fails. A commit waits up to
    #                                    600 s for the import of its document, so keep it above
    #                                    that. 0: no limit.
    conversion_max_concurrent_workers: int = Field(
        default=2,
        ge=1,
        le=64,
        validation_alias=AliasChoices(
            "CONVERSION_MAX_CONCURRENT_WORKERS",
            "APIOME_CONVERSION_MAX_CONCURRENT_WORKERS",
            "conversion_max_concurrent_workers",
        ),
    )
    conversion_time_limit_seconds: float = Field(
        default=900.0,
        ge=0,
        validation_alias=AliasChoices(
            "CONVERSION_TIME_LIMIT_SECONDS",
            "APIOME_CONVERSION_TIME_LIMIT_SECONDS",
            "conversion_time_limit_seconds",
        ),
    )
    # The job API contract (JOB-1.7, #7905): submit, wait briefly, then poll.
    #
    # job_submit_wait_seconds      How long a job-creating request waits for its job to finish
    #                              before it answers 202. A caller may ask for another wait with
    #                              ``Prefer: wait=N``. 0: always answer 202 at once.
    # job_submit_max_wait_seconds  The longest wait a caller's ``Prefer: wait=N`` can ask for.
    # job_poll_retry_after_seconds The ``Retry-After`` a 202 and a status read of an unfinished
    #                              job carry: how long a client waits before it polls again.
    job_submit_wait_seconds: float = Field(
        default=2.0,
        ge=0,
        le=60,
        validation_alias=AliasChoices("APIOME_JOB_SUBMIT_WAIT_SECONDS", "job_submit_wait_seconds"),
    )
    job_submit_max_wait_seconds: float = Field(
        default=10.0,
        ge=0,
        le=60,
        validation_alias=AliasChoices("APIOME_JOB_SUBMIT_MAX_WAIT_SECONDS", "job_submit_max_wait_seconds"),
    )
    job_poll_retry_after_seconds: int = Field(
        default=2,
        ge=1,
        le=300,
        validation_alias=AliasChoices("APIOME_JOB_POLL_RETRY_AFTER_SECONDS", "job_poll_retry_after_seconds"),
    )
    # Retention of the job table itself (``apiome.prune_finished_jobs``, JOB-1.2).
    #
    # job_retention_interval_seconds  Default interval of the ``retention_jobs`` schedule; 0 creates
    #                                 it disabled.
    # job_retention_hours             Finished jobs older than this move to ``apiome.job_history``.
    # job_history_retention_days      History rows older than this are deleted.
    # job_retention_batch_size        Jobs one statement moves; a run takes up to 20 batches.
    job_retention_interval_seconds: int = Field(
        default=900,
        validation_alias=AliasChoices("APIOME_JOB_RETENTION_INTERVAL_SECONDS", "job_retention_interval_seconds"),
    )
    job_retention_hours: int = Field(
        default=24,
        ge=1,
        validation_alias=AliasChoices("APIOME_JOB_RETENTION_HOURS", "job_retention_hours"),
    )
    job_history_retention_days: int = Field(
        default=30,
        ge=1,
        validation_alias=AliasChoices("APIOME_JOB_HISTORY_RETENTION_DAYS", "job_history_retention_days"),
    )
    job_retention_batch_size: int = Field(
        default=1000,
        ge=1,
        le=10000,
        validation_alias=AliasChoices("APIOME_JOB_RETENTION_BATCH_SIZE", "job_retention_batch_size"),
    )
    # Queue metrics and alerts (JOB-1.9, #7907): ``GET /v1/ops/jobs`` and ``/v1/ops/status`` read
    # the job table and raise these alerts. A threshold of 0 turns its alert off.
    #
    # job_alert_window_seconds         How far back the finished-job counts, the duration
    #                                  percentiles and the lease-expiry count look.
    # job_alert_queue_age_seconds      A kind's oldest due queued job has waited longer than this.
    # job_alert_queue_age_by_kind      JSON object of kind name to seconds: a kind's own queue-age
    #                                  threshold, e.g. {"export.run": 1800}. Other kinds use the one above.
    # job_alert_lease_expiries         This many of a kind's jobs lost their lease in the window.
    # job_alert_scheduler_lag_seconds  An interval schedule has been due longer than this: the
    #                                  scheduler is not ticking.
    # job_alert_no_worker_seconds      A kind has due queued jobs waiting longer than this and none
    #                                  running: no worker is taking that kind.
    job_alert_window_seconds: int = Field(
        default=900,
        ge=60,
        le=86400,
        validation_alias=AliasChoices("APIOME_JOB_ALERT_WINDOW_SECONDS", "job_alert_window_seconds"),
    )
    job_alert_queue_age_seconds: int = Field(
        default=600,
        ge=0,
        validation_alias=AliasChoices("APIOME_JOB_ALERT_QUEUE_AGE_SECONDS", "job_alert_queue_age_seconds"),
    )
    job_alert_queue_age_by_kind: str = Field(
        default="",
        validation_alias=AliasChoices("APIOME_JOB_ALERT_QUEUE_AGE_BY_KIND", "job_alert_queue_age_by_kind"),
    )
    job_alert_lease_expiries: int = Field(
        default=3,
        ge=0,
        validation_alias=AliasChoices("APIOME_JOB_ALERT_LEASE_EXPIRIES", "job_alert_lease_expiries"),
    )
    job_alert_scheduler_lag_seconds: int = Field(
        default=300,
        ge=0,
        validation_alias=AliasChoices("APIOME_JOB_ALERT_SCHEDULER_LAG_SECONDS", "job_alert_scheduler_lag_seconds"),
    )
    job_alert_no_worker_seconds: int = Field(
        default=300,
        ge=0,
        validation_alias=AliasChoices("APIOME_JOB_ALERT_NO_WORKER_SECONDS", "job_alert_no_worker_seconds"),
    )
    # Retention purges (#7787): database purge functions that nothing called until JOB-1.4. Each
    # is a daily scheduled job (``retention_<name>``). Days are clamped to at least 1 before the
    # call and again inside each function, so no value can delete everything.
    #
    # retention_purge_interval_seconds  Default interval of every purge schedule (one day); 0
    #                                   creates them disabled.
    # retention_purge_batch_size        Rows one purge statement deletes; a run repeats full
    #                                   batches, up to 50 of them.
    retention_purge_interval_seconds: int = Field(
        default=86400,
        validation_alias=AliasChoices(
            "APIOME_RETENTION_PURGE_INTERVAL_SECONDS", "retention_purge_interval_seconds"
        ),
    )
    retention_purge_batch_size: int = Field(
        default=10000,
        ge=1,
        le=100000,
        validation_alias=AliasChoices("APIOME_RETENTION_PURGE_BATCH_SIZE", "retention_purge_batch_size"),
    )
    # Export delivery runs (git, webhook, object storage) and auto-export runs, by start time.
    export_run_retention_days: int = Field(
        default=90,
        validation_alias=AliasChoices("APIOME_EXPORT_RUN_RETENTION_DAYS", "export_run_retention_days"),
    )
    # Portal sign-in links, portal reader sessions and e-mail verification links: days kept after
    # the row's own expiry.
    portal_magic_link_retention_days: int = Field(
        default=7,
        validation_alias=AliasChoices(
            "APIOME_PORTAL_MAGIC_LINK_RETENTION_DAYS", "portal_magic_link_retention_days"
        ),
    )
    portal_reader_session_retention_days: int = Field(
        default=30,
        validation_alias=AliasChoices(
            "APIOME_PORTAL_READER_SESSION_RETENTION_DAYS", "portal_reader_session_retention_days"
        ),
    )
    email_verification_token_retention_days: int = Field(
        default=7,
        validation_alias=AliasChoices(
            "APIOME_EMAIL_VERIFICATION_TOKEN_RETENTION_DAYS", "email_verification_token_retention_days"
        ),
    )
    # QOT-1.1 (#7923): quality history. Each version's newest snapshot is always kept.
    quality_snapshot_retention_days: int = Field(
        default=730,
        validation_alias=AliasChoices(
            "APIOME_QUALITY_SNAPSHOT_RETENTION_DAYS", "quality_snapshot_retention_days"
        ),
    )
    verification_evidence_retention_days: int = Field(
        default=365,
        validation_alias=AliasChoices(
            "APIOME_VERIFICATION_EVIDENCE_RETENTION_DAYS", "verification_evidence_retention_days"
        ),
    )
    verification_target_audit_retention_days: int = Field(
        default=365,
        validation_alias=AliasChoices(
            "APIOME_VERIFICATION_TARGET_AUDIT_RETENTION_DAYS", "verification_target_audit_retention_days"
        ),
    )
    payload_analysis_retention_days: int = Field(
        default=90,
        validation_alias=AliasChoices("APIOME_PAYLOAD_ANALYSIS_RETENTION_DAYS", "payload_analysis_retention_days"),
    )
    conversion_evidence_snapshot_retention_days: int = Field(
        default=90,
        validation_alias=AliasChoices(
            "APIOME_CONVERSION_EVIDENCE_SNAPSHOT_RETENTION_DAYS", "conversion_evidence_snapshot_retention_days"
        ),
    )
    preservation_claim_retention_days: int = Field(
        default=30,
        validation_alias=AliasChoices(
            "APIOME_PRESERVATION_CLAIM_RETENTION_DAYS", "preservation_claim_retention_days"
        ),
    )
    provider_verification_report_retention_days: int = Field(
        default=365,
        validation_alias=AliasChoices(
            "APIOME_PROVIDER_VERIFICATION_REPORT_RETENTION_DAYS", "provider_verification_report_retention_days"
        ),
    )
    verification_schedule_run_retention_days: int = Field(
        default=365,
        validation_alias=AliasChoices(
            "APIOME_VERIFICATION_SCHEDULE_RUN_RETENTION_DAYS", "verification_schedule_run_retention_days"
        ),
    )
    security_probe_report_retention_days: int = Field(
        default=365,
        validation_alias=AliasChoices(
            "APIOME_SECURITY_PROBE_REPORT_RETENTION_DAYS", "security_probe_report_retention_days"
        ),
    )

    # Deployment environment. "production"/"prod" enables fail-closed checks (e.g. the JWT
    # secret must be configured — no insecure built-in fallback). Defaults to development.
    app_env: str = Field(
        default="development",
        validation_alias=AliasChoices(
            "APIOME_ENV",
            "APP_ENV",
            "ENVIRONMENT",
            "app_env",
        ),
    )

    # JWT settings — must match apiome-ui's BETTER_AUTH_SECRET.
    # Prefer BETTER_AUTH_SECRET; JWT_SECRET remains a secondary fallback.
    jwt_secret: Optional[str] = None
    better_auth_secret: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "BETTER_AUTH_SECRET",
            "better_auth_secret",
        ),
    )
    jwt_algorithm: str = "HS256"

    # CORS allow-list. Comma-separated exact origins via APIOME_CORS_ALLOWED_ORIGINS
    # (defaults to the local Next.js dev ports). A regex for trusted subdomains is supplied
    # via APIOME_CORS_ALLOWED_ORIGIN_REGEX (defaults to *.apiome.dev); set it to an
    # empty string to disable subdomain matching entirely.
    cors_allowed_origins: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_CORS_ALLOWED_ORIGINS",
            "cors_allowed_origins",
        ),
    )
    cors_allowed_origin_regex: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_CORS_ALLOWED_ORIGIN_REGEX",
            "cors_allowed_origin_regex",
        ),
    )

    # Embedding (Ollama)
    ollama_base_url: str = "http://localhost:11434"

    # Agent toolset description enrichment (AGX-1.3, #4531). The Ollama chat model that proposes
    # descriptions for thin tool/parameter descriptions. Unset (the default) means the copilot is
    # disabled and the enrichment pass is flag-only: it reports agent-hostile operations and proposes
    # nothing. Proposals are never served to agents until a person accepts them.
    agent_enrichment_model: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_AGENT_ENRICHMENT_MODEL",
            "agent_enrichment_model",
        ),
    )

    # "Similar servers" semantic-embedding signal (MCAT-18.4, #4648). Off by default: the feature's
    # always-available signal is capability-name overlap (Jaccard), which needs no embedding. When this
    # flag is off, the semantic cosine nearest-neighbour signal is skipped entirely (no vectors are read
    # or ranked) and the reindex/backfill step no-ops — so the endpoint page shows overlap-only similar
    # servers. Enable it (with the Ollama embedding service reachable) to add the semantic signal.
    mcp_similarity_embeddings_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "APIOME_MCP_SIMILARITY_EMBEDDINGS_ENABLED",
            "mcp_similarity_embeddings_enabled",
        ),
    )

    # Natural-language server digest + usage examples (MCAT-18.5, #4649). An opt-in, gated AI step that
    # writes a short "this server lets you …" summary of a cataloged MCP server via the Claude API and
    # caches it per surface_fingerprint. OFF by default: when disabled (or when no API key is set), the
    # generate route no-ops with a labelled reason and never calls the model, and the read route simply
    # returns whatever is already cached (usually nothing). The per-tool example calls are synthesized
    # deterministically from each tool's input_schema and never require the model or tool execution, so
    # they are unaffected by this flag. See app.mcp_digest_service.
    mcp_ai_digest_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "APIOME_MCP_AI_DIGEST_ENABLED",
            "mcp_ai_digest_enabled",
        ),
    )
    # Claude-assisted category suggestion (MCAT-9.4, #3694). An opt-in step on top of the keyword
    # heuristic: when on (and an API key is set), ``…/category-suggestion?use_llm=true`` also asks the
    # Claude API to pick a category from the tenant's lookup. OFF by default; the heuristic needs neither
    # this flag nor a key. Suggest-only either way — a person confirms by patching the endpoint's
    # category. See app.mcp_category_llm.
    mcp_ai_categorization_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "APIOME_MCP_AI_CATEGORIZATION_ENABLED",
            "mcp_ai_categorization_enabled",
        ),
    )
    # Key used to sign Slate deployment artifacts (APX-3.1, private-suite#2456). Deliberately
    # separate from the JWT secret: see effective_slate_artifact_signing_key. Never logged.
    slate_artifact_signing_key: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_SLATE_ARTIFACT_SIGNING_KEY",
            "slate_artifact_signing_key",
        ),
    )
    # Identifier recorded next to every signature so stored artifacts stay verifiable across
    # key rotation: an artifact signed before a rotation names the key that signed it.
    slate_artifact_signing_key_id: str = Field(
        default="slate-local-dev",
        validation_alias=AliasChoices(
            "APIOME_SLATE_ARTIFACT_SIGNING_KEY_ID",
            "slate_artifact_signing_key_id",
        ),
    )
    # Lifetime of an ephemeral git-triggered preview lane, in hours (APX-3.3, private-suite#2458).
    # A preview is a review aid, not a durable deployment, so it expires and is reaped rather than
    # lingering as an unbounded set of half-finished branches. One week by default.
    slate_preview_default_ttl_hours: int = Field(
        default=168,
        validation_alias=AliasChoices(
            "APIOME_SLATE_PREVIEW_DEFAULT_TTL_HOURS",
            "slate_preview_default_ttl_hours",
        ),
    )
    # The platform hostname tenants point a custom domain at (Slate 10.1, private-suite#119).
    # It is the value printed in the CNAME row of the DNS instructions and the value ownership
    # verification compares an observed CNAME against, so the instruction and the check can never
    # disagree about where traffic is supposed to go.
    slate_domain_dns_target: str = Field(
        default="sites.apiome.app",
        validation_alias=AliasChoices(
            "APIOME_SLATE_DOMAIN_DNS_TARGET",
            "slate_domain_dns_target",
        ),
    )
    # The platform's own DNS zone. Hosts inside it are refused as custom domains: a tenant
    # "verifying" a name in a zone they cannot publish records for would be verifying our DNS.
    # Defaults to the DNS target's own zone, which is the correct answer for every deployment
    # that has not split them — see effective_slate_domain_zone.
    slate_domain_reserved_zone: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_SLATE_DOMAIN_RESERVED_ZONE",
            "slate_domain_reserved_zone",
        ),
    )
    # Secret the per-domain ownership token is derived from. Deliberately separate from the JWT
    # secret and the artifact signing key: a token is published in public DNS by design, so it must
    # not be derived from a value whose exposure would matter. Never logged.
    slate_domain_verification_secret: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_SLATE_DOMAIN_VERIFICATION_SECRET",
            "slate_domain_verification_secret",
        ),
    )
    # Claude API key used for the server-digest generation and the category suggestion above. Read from
    # the environment; never
    # logged. When unset the feature stays a no-op even if the flag is on.
    anthropic_api_key: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_ANTHROPIC_API_KEY",
            "ANTHROPIC_API_KEY",
            "anthropic_api_key",
        ),
    )
    # Which Claude model produces the digest. Defaults to the latest cost-effective summarization model;
    # override to trade cost for capability. Recorded alongside each cached digest so a model change is
    # visible in the stored provenance.
    mcp_ai_digest_model: str = Field(
        default="claude-sonnet-5",
        validation_alias=AliasChoices(
            "APIOME_MCP_AI_DIGEST_MODEL",
            "mcp_ai_digest_model",
        ),
    )
    # Which Claude model picks a category when the Claude-assisted suggestion is on (MCAT-9.4). Defaults
    # to the latest Opus; override to trade capability for cost. Returned with each suggestion.
    mcp_ai_categorization_model: str = Field(
        default="claude-opus-5-5",
        validation_alias=AliasChoices(
            "APIOME_MCP_AI_CATEGORIZATION_MODEL",
            "mcp_ai_categorization_model",
        ),
    )

    # Pre-commit policy default when project metadata omits maxCommitPayloadBytes (#2565)
    commit_policy_max_payload_bytes_default: int = 5_242_880

    # HMAC-SHA256 secret signing lint gate attestation envelopes (CLX-4.2, #4860). Unset =>
    # attestations are emitted unsigned (empty signatures list). Share with CI verifiers.
    lint_attestation_signing_secret: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_LINT_ATTESTATION_SIGNING_SECRET",
            "lint_attestation_signing_secret",
        ),
    )

    # HMAC-SHA256 secret signing portable mock bundle manifests (PMR-1.1, #4741). Unset => bundles
    # are exported unsigned ("signature": null). Share with the portable runtime and CI verifiers.
    mock_bundle_signing_secret: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_MOCK_BUNDLE_SIGNING_SECRET",
            "mock_bundle_signing_secret",
        ),
    )

    # How far ahead of expiry the lint.waiver.expiring webhook fires (CLX-4.2, #4860).
    lint_waiver_expiry_warning_hours: int = Field(
        default=72,
        validation_alias=AliasChoices(
            "APIOME_LINT_WAIVER_EXPIRY_WARNING_HOURS",
            "lint_waiver_expiry_warning_hours",
        ),
    )

    # Fernet key (url-safe base64) from `Fernet.generate_key()` — encrypts webhook signing secrets at rest (#2588)
    webhook_signing_secret_encryption_key: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_WEBHOOK_SIGNING_SECRET_ENCRYPTION_KEY",
            "webhook_signing_secret_encryption_key",
        ),
    )

    # Envelope encryption-at-rest for outbound MCP credentials (MCAT-6.2, #3678).
    # A JSON object mapping an integer key-version to a base64-encoded 32-byte (AES-256) master
    # key, e.g. {"1": "<base64 key>", "2": "<base64 key>"}. Several versions may be configured at
    # once so the active key can be rotated while older rows stay decryptable. Generate a key with:
    #   python -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"
    mcp_credential_encryption_keys: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_MCP_CREDENTIAL_ENCRYPTION_KEYS",
            "mcp_credential_encryption_keys",
        ),
    )
    # Which key-version new MCP credential secrets are sealed under. Defaults to the highest
    # version present in mcp_credential_encryption_keys when unset.
    mcp_credential_active_key_version: Optional[int] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_MCP_CREDENTIAL_ACTIVE_KEY_VERSION",
            "mcp_credential_active_key_version",
        ),
    )

    # Envelope encryption-at-rest for linked-account tokens (OLO-7.3 follow-up, #4960). The OAuth
    # access / refresh tokens and personal access tokens in apiome.external_auth_providers, and the
    # token set staged in apiome.oauth_signup_pending. Same shape and rotation story as the key maps
    # above, sealed under its own magic. apiome-ui seals these values and apiome-rest unseals them,
    # so BOTH services must be given the same value. Generate a key with:
    #   python -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"
    linked_account_token_encryption_keys: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_LINKED_ACCOUNT_TOKEN_ENCRYPTION_KEYS",
            "linked_account_token_encryption_keys",
        ),
    )
    # Which key-version new linked-account tokens are sealed under. Defaults to the highest version
    # present in linked_account_token_encryption_keys when unset. Must match apiome-ui's value.
    linked_account_token_active_key_version: Optional[int] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_LINKED_ACCOUNT_TOKEN_ACTIVE_KEY_VERSION",
            "linked_account_token_active_key_version",
        ),
    )

    # Envelope encryption-at-rest for tenant package-registry credentials (SDK-4.1, #4495).
    # The npm / PyPI publish tokens stored in apiome.sdk_registry_credentials (V256). Same shape
    # and same rotation story as the MCP credential keys above, but a separate key map on purpose:
    # a publish token and an outbound MCP token are different blast radii, and the SDK vault seals
    # under its own magic so a blob cannot be moved between the two. Generate a key with:
    #   python -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"
    sdk_registry_credential_encryption_keys: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_SDK_REGISTRY_CREDENTIAL_ENCRYPTION_KEYS",
            "sdk_registry_credential_encryption_keys",
        ),
    )
    # Which key-version new registry credentials are sealed under. Defaults to the highest version
    # present in sdk_registry_credential_encryption_keys when unset.
    sdk_registry_credential_active_key_version: Optional[int] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_SDK_REGISTRY_CREDENTIAL_ACTIVE_KEY_VERSION",
            "sdk_registry_credential_active_key_version",
        ),
    )

    # Envelope encryption-at-rest for agent upstream credentials (AGX-2.2, #4534). The apiKey /
    # bearer / basic secrets a managed MCP toolset presents to a tenant's real API, stored in
    # apiome.upstream_credentials (V268). Same shape and rotation story as the key maps above,
    # but a separate map on purpose: a production API credential is a different blast radius
    # from a publish token, and this vault seals under its own magic. Generate a key with:
    #   python -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"
    upstream_credential_encryption_keys: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_UPSTREAM_CREDENTIAL_ENCRYPTION_KEYS",
            "upstream_credential_encryption_keys",
        ),
    )
    # Which key-version new upstream credentials are sealed under. Defaults to the highest version
    # present in upstream_credential_encryption_keys when unset.
    upstream_credential_active_key_version: Optional[int] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_UPSTREAM_CREDENTIAL_ACTIVE_KEY_VERSION",
            "upstream_credential_active_key_version",
        ),
    )

    # Envelope encryption-at-rest for mock broker credentials (XPC-2.1, #5735): the SASL username
    # and password a hosted mock presents to a tenant's own Kafka cluster, stored in
    # apiome.mock_broker_bindings (V372). A separate map from the vaults above because a broker
    # credential can write to a tenant's production topics — a different blast radius — and it
    # seals under its own magic. Unset is allowed: the server starts, a binding without SASL can
    # still be stored, and storing one with a credential is a 503 naming this variable.
    broker_credential_encryption_keys: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_BROKER_CREDENTIAL_ENCRYPTION_KEYS",
            "broker_credential_encryption_keys",
        ),
    )
    # Which key-version new broker credentials are sealed under. Defaults to the highest version
    # present in broker_credential_encryption_keys when unset.
    broker_credential_active_key_version: Optional[int] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_BROKER_CREDENTIAL_ACTIVE_KEY_VERSION",
            "broker_credential_active_key_version",
        ),
    )

    # Envelope encryption-at-rest for Slate CDN purge credentials (Slate 10.2, private-suite#120):
    # the Cloudflare API token, Fastly API key or custom purge-endpoint secret stored in
    # apiome.slate_cdn_providers (V368). A separate map from the vaults above because a CDN token
    # can flush a tenant's production cache — a different blast radius — and it seals under its
    # own magic. Unset is allowed: the server starts and attaching a provider is refused with
    # `cdn-vault-not-configured`. Generate a key with:
    #   python -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"
    slate_cdn_credential_encryption_keys: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_SLATE_CDN_CREDENTIAL_ENCRYPTION_KEYS",
            "slate_cdn_credential_encryption_keys",
        ),
    )
    # Which key-version new CDN credentials are sealed under. Defaults to the highest version
    # present in slate_cdn_credential_encryption_keys when unset.
    slate_cdn_credential_active_key_version: Optional[int] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_SLATE_CDN_CREDENTIAL_ACTIVE_KEY_VERSION",
            "slate_cdn_credential_active_key_version",
        ),
    )

    # Envelope encryption-at-rest for server-global OAuth provider secrets (OLO-8.3, #4969). The
    # key-encryption-key (KEK) that seals the client secret stored in
    # apiome.auth_provider_config.client_secret_encrypted (V196, OLO-8.2). The KEK lives in the
    # environment — never in the DB — so ciphertext at rest is useless without it. See
    # app.auth_provider_secret_crypto.
    #
    # Two accepted forms:
    #   * A single base64-encoded 32-byte (AES-256) key — the common case:
    #       AUTH_CONFIG_ENC_KEY=<base64 key>
    #     sealed under the key id in auth_config_enc_active_key_id (default "default").
    #   * A JSON object mapping a string key id to a base64 key, for flag-day-free rotation:
    #       AUTH_CONFIG_ENC_KEY={"v1": "<base64 key>", "v2": "<base64 key>"}
    #     Several ids may be configured at once so the active key can be rotated while older rows
    #     stay decryptable under the id (enc_key_id) that sealed them.
    # Generate a key with:
    #   python -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"
    auth_config_enc_key: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_AUTH_CONFIG_ENC_KEY",
            "AUTH_CONFIG_ENC_KEY",
            "auth_config_enc_key",
        ),
    )
    # Which key id new provider secrets are sealed under (written to enc_key_id). Optional. For the
    # single-key form it defaults to "default"; for the JSON-map form it defaults to the sole id
    # when exactly one is configured, otherwise it must be set explicitly so rotation is unambiguous.
    auth_config_enc_active_key_id: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_AUTH_CONFIG_ENC_ACTIVE_KEY_ID",
            "AUTH_CONFIG_ENC_ACTIVE_KEY_ID",
            "auth_config_enc_active_key_id",
        ),
    )

    # Super-admin session verification (OLO-8.4, #4970). The provider-config admin surface
    # (GET/PUT /v1/admin/auth-providers) is gated by the SAME HMAC-signed session the Next.js
    # `/admin` portal mints (OLO-8.1, lib/auth/admin-session.ts). REST verifies that token
    # server-side, so the signing key MUST match the UI's. Resolution mirrors the UI exactly:
    # the dedicated ``ADMIN_SESSION_SECRET`` is preferred; otherwise a key is derived from
    # ``ADMIN_PASSWORD`` (the admin login already requires it). With neither set the surface
    # fails closed — no token can be verified, so every caller is rejected.
    admin_session_secret: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_ADMIN_SESSION_SECRET",
            "ADMIN_SESSION_SECRET",
            "admin_session_secret",
        ),
    )
    admin_password: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_ADMIN_PASSWORD",
            "ADMIN_PASSWORD",
            "admin_password",
        ),
    )

    # The monitor site (OPS-1.26, #8383): `/monitor` in apiome-ui, behind its own password and its
    # own signed `monitor_session`, sharing nothing with the admin console. REST verifies that session
    # for the monitor API (app/monitor_session.py), so these must match apiome-ui's. With
    # ``MONITOR_PASSWORD`` unset the site is off and every /v1/monitor route answers 404; it never
    # falls back to ADMIN_PASSWORD. ``MONITOR_SESSION_SECRET`` signs the session; unset, a key is
    # derived from ``MONITOR_PASSWORD``. Either equal to its admin counterpart is refused at start-up.
    monitor_password: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_MONITOR_PASSWORD",
            "MONITOR_PASSWORD",
            "monitor_password",
        ),
    )
    monitor_session_secret: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_MONITOR_SESSION_SECRET",
            "MONITOR_SESSION_SECRET",
            "monitor_session_secret",
        ),
    )

    # The monitor API (OPS-1.6, #8177): named panels answered from the private metrics database
    # (VictoriaMetrics, OPS-1.1) for the monitor site's session. The browser never reaches that
    # database; REST asks it with queries it holds (app/monitor_panels.py).
    #: Address of the metrics database (``http://victoriametrics:8428``). Unset: every panel that
    #: reads it answers ``unavailable``.
    metrics_url: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("APIOME_METRICS_URL", "metrics_url"),
    )
    #: How long the metrics database keeps its history: the value of its own
    #: ``APIOME_METRICS_RETENTION`` (``60d``, ``8w``, ``1y``; a bare number is months). A range
    #: that starts before it is refused.
    metrics_retention: str = Field(
        default="60d",
        validation_alias=AliasChoices("APIOME_METRICS_RETENTION", "metrics_retention"),
    )
    #: The time limit of one query to the metrics database, in seconds.
    monitor_query_timeout_seconds: float = Field(
        default=4.0,
        ge=0.5,
        le=30.0,
        validation_alias=AliasChoices(
            "APIOME_MONITOR_QUERY_TIMEOUT_SECONDS", "monitor_query_timeout_seconds"
        ),
    )
    #: Panels of one batch request answered at the same time.
    monitor_query_concurrency: int = Field(
        default=4,
        ge=1,
        le=16,
        validation_alias=AliasChoices("APIOME_MONITOR_QUERY_CONCURRENCY", "monitor_query_concurrency"),
    )
    #: Where the dashboard draws the warning line of the longest open transaction, in seconds. 0: no line.
    monitor_long_transaction_seconds: int = Field(
        default=120,
        ge=0,
        validation_alias=AliasChoices(
            "APIOME_MONITOR_LONG_TRANSACTION_SECONDS", "monitor_long_transaction_seconds"
        ),
    )

    # Cost of watching (OPS-1.22, #8195): what the metrics database itself may use. Each is the line the
    # Operations page draws on the reading, and what its last section compares the reading with. `0`: no
    # line and no budget. Nothing is stopped or limited by them: the container's own limits are
    # ``APIOME_METRICS_MEMORY_LIMIT`` and ``APIOME_METRICS_CPUS``.
    #: The metrics database's processor budget, in percent of one core.
    monitor_budget_processor_percent: float = Field(
        default=2.0,
        ge=0,
        validation_alias=AliasChoices(
            "APIOME_MONITOR_BUDGET_PROCESSOR_PERCENT", "monitor_budget_processor_percent"
        ),
    )
    #: The metrics database's memory budget, in MB.
    monitor_budget_memory_mb: float = Field(
        default=256.0,
        ge=0,
        validation_alias=AliasChoices("APIOME_MONITOR_BUDGET_MEMORY_MB", "monitor_budget_memory_mb"),
    )
    #: The budget of the history on disk, in MB.
    monitor_budget_disk_mb: float = Field(
        default=2048.0,
        ge=0,
        validation_alias=AliasChoices("APIOME_MONITOR_BUDGET_DISK_MB", "monitor_budget_disk_mb"),
    )

    # The outside probe (OPS-1.14, #8187): a script on another machine asks each public address once a
    # minute and posts what happened to ``POST /v1/admin/probe-readings``, which writes it to the
    # metrics database.
    #: The probe's own token, sent as ``X-Probe-Token``; at least 32 characters. Unset: the route
    #: answers 503 and nothing is recorded.
    probe_token: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("APIOME_PROBE_TOKEN", "probe_token"),
    )
    #: An address that took longer than this to answer, in seconds, "answered slowly".
    probe_slow_seconds: float = Field(
        default=1.0,
        gt=0,
        le=30.0,
        validation_alias=AliasChoices("APIOME_PROBE_SLOW_SECONDS", "probe_slow_seconds"),
    )

    # Product use (OPS-1.16, #8189): the hourly counts of :mod:`app.product_use`.
    #: The fewest workspaces (people, for the sign-up steps) a number may cover. One that covers fewer is
    #: "too few to say". `1` tells every number: for an installation nobody else shares.
    product_use_min_group: int = Field(
        default=10,
        ge=1,
        validation_alias=AliasChoices("APIOME_PRODUCT_USE_MIN_GROUP", "product_use_min_group"),
    )
    #: Slugs of the workspaces left out of every count, separated by commas: the owner's own, for tests and
    #: for operating Apiome. `apiome` is the one the first migration creates.
    product_use_excluded_workspaces: str = Field(
        default="apiome",
        validation_alias=AliasChoices("APIOME_PRODUCT_USE_EXCLUDED_WORKSPACES", "product_use_excluded_workspaces"),
    )

    #: What hosting this installation costs a month, in US dollars (OPS-1.25, #8200): the Adoption dashboard
    #: divides it by the workspaces active in the last four weeks. Unset or `0`: the panel is not shown.
    hosting_bill_monthly_usd: float = Field(
        default=0.0,
        ge=0,
        validation_alias=AliasChoices("APIOME_HOSTING_BILL_MONTHLY_USD", "hosting_bill_monthly_usd"),
    )

    # Browser timings (OPS-1.15, #8188): the web app's and Browse's servers pass on what 1 page view in 10
    # measured to ``POST /v1/internal/browser-timings``. How many are sampled is each app's own setting
    # (``APIOME_BROWSER_TIMINGS_SAMPLE_RATE``).
    #: Reports one server may pass on per ``rate_limit_window_seconds``.
    browser_timings_rate_limit_per_minute: int = Field(
        default=600,
        ge=1,
        validation_alias=AliasChoices(
            "APIOME_BROWSER_TIMINGS_RATE_LIMIT_PER_MINUTE",
            "browser_timings_rate_limit_per_minute",
        ),
    )

    # Internal service-to-service token gating the resolved auth-provider read path (OLO-8.5,
    # #4971). The DB-over-env merge resolver in apiome-ui reads decrypted provider config from
    # ``GET /v1/internal/auth-providers/resolved`` while building NextAuth providers *during a
    # login request* — a context with no user or admin session. So that endpoint is gated not by a
    # user identity but by a shared secret both services hold: the caller must present it in
    # ``X-Internal-Service-Token`` and REST compares it in constant time. Unset ⇒ the endpoint
    # fails closed (503): decrypted secrets are never served without a configured token. Must match
    # the ``INTERNAL_SERVICE_TOKEN`` given to apiome-ui.
    internal_service_token: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_INTERNAL_SERVICE_TOKEN",
            "INTERNAL_SERVICE_TOKEN",
            "internal_service_token",
        ),
    )

    # MCP export tools (MFX-40.1): the largest emitted output `version.export` returns inline, in bytes;
    # a larger export answers with its REST `downloadPath` instead.
    mcp_export_inline_max_bytes: int = Field(
        default=262144,
        validation_alias=AliasChoices("APIOME_MCP_EXPORT_INLINE_MAX_BYTES", "mcp_export_inline_max_bytes"),
    )

    # Repository auto-refresh cadence (RAR-3.1, #3522). Per-repo cadence is stored
    # in apiome.tenant_repositories.refresh_interval_seconds; these set the default
    # applied when a repo has no explicit value and the global minimum floor that
    # clamps sub-floor per-repo values at read time.
    refresh_default_interval_seconds: int = Field(
        default=300,
        validation_alias=AliasChoices(
            "APIOME_REFRESH_DEFAULT_INTERVAL",
            "refresh_default_interval_seconds",
        ),
    )
    refresh_min_interval_seconds: int = Field(
        default=60,
        validation_alias=AliasChoices(
            "APIOME_REFRESH_MIN_INTERVAL",
            "refresh_min_interval_seconds",
        ),
    )

    # Refresh backoff + auto-pause (RAR-3.4, #3525), extending REPO-4.5 to the
    # refresh loop. Consecutive refresh failures defer a repo by its interval times
    # an exponential multiplier (×2, ×4 … ×32) capped at the max below; after the
    # threshold the repo auto-pauses (requires a manual resume). A threshold of 0
    # or below disables auto-pause (backoff still applies).
    refresh_auto_pause_threshold: int = Field(
        default=8,
        validation_alias=AliasChoices(
            "APIOME_REFRESH_AUTO_PAUSE_THRESHOLD",
            "refresh_auto_pause_threshold",
        ),
    )
    refresh_backoff_max_seconds: int = Field(
        default=7 * 24 * 60 * 60,
        validation_alias=AliasChoices(
            "APIOME_REFRESH_BACKOFF_MAX_INTERVAL",
            "refresh_backoff_max_seconds",
        ),
    )

    # Per-tenant polling quotas / fairness (REPO-4.6 #2784, RAR-3.5 #3526). The
    # sweep round-robins due repos across tenants and bounds the poll (refresh)
    # jobs one tenant may enqueue per rolling window; a tenant over its quota
    # has its remaining due repos deferred (not failed) until the window rolls.
    #
    # The bound itself is persisted per tenant on
    # apiome.tenants.repository_polls_per_hour (default 60, elevated/enterprise
    # 600, 0 = that tenant is unlimited). APIOME_REFRESH_TENANT_QUOTA is the
    # deployment-wide fallback for tenants whose row cannot be read, and the
    # kill switch: 0 or below disables quota enforcement everywhere (fairness
    # interleaving still applies). Manual "Refresh Now" (RAR-5.2) is never
    # quota-limited.
    refresh_tenant_quota_jobs: int = Field(
        default=60,
        validation_alias=AliasChoices(
            "APIOME_REFRESH_TENANT_QUOTA",
            "refresh_tenant_quota_jobs",
        ),
    )
    refresh_tenant_quota_window_seconds: int = Field(
        default=3600,
        validation_alias=AliasChoices(
            "APIOME_REFRESH_TENANT_QUOTA_WINDOW",
            "refresh_tenant_quota_window_seconds",
        ),
    )

    # Quota & rate-limit telemetry retention (REPO-7.3, #2801). The rolling-window
    # counter rows in apiome.repository_quota_window are aggregates, not events, so
    # they are cheap to keep — this only stops the table growing with the age of the
    # deployment. The default is comfortably longer than the widest range the API
    # will serve (repository_quota_window.MAX_TELEMETRY_DAYS), so retention can
    # never truncate a supported read. 0 or below keeps counters forever.
    repository_quota_window_retention_days: int = Field(
        default=120,
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_QUOTA_WINDOW_RETENTION_DAYS",
            "repository_quota_window_retention_days",
        ),
    )

    # Large-monorepo repository walk (REPO-2.5, #2766). A scan pass runs under a
    # per-tenant wall-clock budget stored in
    # apiome.tenants.repository_scan_budget_seconds; these set the default applied
    # when a tenant has no explicit value and the floor/ceiling that clamp it at
    # read time. When the budget is spent the walker stores a resume cursor and the
    # scan continues on the next sweep tick.
    #
    # repository_scan_chunk_size bounds how many walked entries are buffered before
    # being written, so a monorepo tree never materializes in memory. It is capped
    # at repository_scan_budget.MAX_WALK_CHUNK_SIZE (1000) regardless of this value.
    repository_scan_budget_seconds: int = Field(
        default=300,
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_SCAN_BUDGET_DEFAULT",
            "repository_scan_budget_seconds",
        ),
    )
    repository_scan_budget_min_seconds: int = Field(
        default=5,
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_SCAN_BUDGET_MIN",
            "repository_scan_budget_min_seconds",
        ),
    )
    repository_scan_budget_max_seconds: int = Field(
        default=3600,
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_SCAN_BUDGET_MAX",
            "repository_scan_budget_max_seconds",
        ),
    )
    # repository_file_scan_lease_margin_seconds  Slack past a tenant's scan budget before a scan
    #   job still `running` is presumed lost (its worker restarted or crashed) and taken back:
    #   re-queued when a resume cursor exists, failed otherwise (#7538). Below 0 counts as 0.
    repository_file_scan_lease_margin_seconds: int = Field(
        default=600,
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_FILE_SCAN_LEASE_MARGIN_SECONDS",
            "repository_file_scan_lease_margin_seconds",
        ),
    )
    repository_scan_chunk_size: int = Field(
        default=1000,
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_SCAN_CHUNK_SIZE",
            "repository_scan_chunk_size",
        ),
    )

    # Per-spec quality scoring for discovered repository files (REPO-2.8, #2769). A
    # background sweep downloads each newly discovered *classified* spec once and runs
    # the existing import lint engines over it, storing a 0-100 score on
    # apiome.tenant_repository_files.quality_score. The score is informational only.
    #
    # repository_quality_scoring_enabled turns the sweep off entirely (no provider
    # traffic at all); repository_quality_batch_size bounds how many files one tick
    # downloads, which is what caps the sweep's provider rate; and
    # repository_quality_interval_seconds is how often a tick runs.
    repository_quality_scoring_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_QUALITY_SCORING",
            "repository_quality_scoring_enabled",
        ),
    )
    repository_quality_batch_size: int = Field(
        default=10,
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_QUALITY_BATCH_SIZE",
            "repository_quality_batch_size",
        ),
    )
    repository_quality_interval_seconds: int = Field(
        default=30,
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_QUALITY_INTERVAL",
            "repository_quality_interval_seconds",
        ),
    )

    # Primitives type-registry entitlement gating (#3478). When False (default), the
    # advanced Type Registry surface (resolver, namespaces, settings, stats, import) is
    # open to every authenticated tenant — current behavior, unchanged. When True, those
    # routes require the calling tenant/user to hold the ``primitives-registry`` feature
    # flag (per-user override > per-tenant override > license default); non-entitled
    # callers get 403. Baseline primitives CRUD and /health are never gated.
    primitives_registry_gating_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "APIOME_PRIMITIVES_REGISTRY_GATING",
            "primitives_registry_gating_enabled",
        ),
    )

    # Enterprise change reports (#2705): approvals, PDF export and the audit list. When False
    # (default) every authenticated tenant reaches those routes; when True the caller must hold
    # the ``change-report-enterprise`` feature flag (per-user override > per-tenant override >
    # license default), and non-entitled callers get 403.
    change_report_enterprise_gating_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "APIOME_CHANGE_REPORT_ENTERPRISE_GATING",
            "change_report_enterprise_gating_enabled",
        ),
    )

    # License seat/capacity enforcement (OLO-5.3, #4213). When True (default), the
    # member-invite route and the suspended-member reinstate path refuse to exceed the
    # tenant license's ``seats.max_users_per_tenant`` (structured 403, code
    # ``license-seats-exhausted``). Set to False as an operator kill switch to restore
    # pre-5.3 behavior without redeploying; the tenant-cap check in first-tenant
    # provisioning (``user_entitlements.max_tenants``) is transactional and is NOT
    # affected by this switch.
    license_enforcement_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "APIOME_LICENSE_ENFORCEMENT_ENABLED",
            "license_enforcement_enabled",
        ),
    )

    # Bundled toolchain enforcement (FMT-1.3, #5414). The AsyncAPI adapter has no fallback
    # parser, so a runtime without the bundled `asyncapi-parser` silently loses a shipped
    # format. When this is on, the startup self-check refuses to boot instead; when off it logs
    # the degradation loudly and starts anyway. Unset (the default) follows `is_production`, so
    # a container fails fast while a developer laptop without the Node toolchain keeps working.
    # See app.toolchain_selfcheck.REQUIRED_TOOL_KEYS for what "required" covers.
    require_bundled_toolchain: Optional[bool] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_REQUIRE_TOOLCHAIN",
            "require_bundled_toolchain",
        ),
    )

    # SSRF guard (#3612). When False (default), user-supplied URLs fetched by the
    # import-from-URL and public repository-registration paths are resolved and
    # rejected if they point at non-public addresses (loopback, RFC1918,
    # link-local incl. the 169.254.169.254 metadata IP, etc.). Set to True only
    # for local development where importing from localhost is intentional; the
    # http/https-only and no-credentials-in-URL checks always apply.
    ssrf_allow_private: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "APIOME_SSRF_ALLOW_PRIVATE",
            "ssrf_allow_private",
        ),
    )

    # Mock broker bindings (XPC-2.1, #5735). Every bootstrap host of a tenant's broker binding is
    # resolved and refused when any address is private, loopback, link-local or otherwise
    # non-public (the address rule above). Set ``APIOME_MOCK_BROKER_ALLOW_PRIVATE=true`` to lift the
    # IP filter for broker bindings only, for local development against a broker on your own
    # network; it mirrors apiome-mock's ``APIOME_MOCK_CALLBACK_ALLOW_PRIVATE``. Default false.
    mock_broker_allow_private: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "APIOME_MOCK_BROKER_ALLOW_PRIVATE",
            "mock_broker_allow_private",
        ),
    )
    # The opt-in dev broker (`docker compose --profile broker`): a comma-separated ``host:port``
    # list, e.g. ``redpanda:9092``. When set, a binding to exactly these entries is exempt from the
    # private-address check (the compose network is private by design); every other host is
    # still checked. Unset (the default) means no exemption at all.
    mock_dev_broker_bootstrap: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_MOCK_DEV_BROKER_BOOTSTRAP",
            "mock_dev_broker_bootstrap",
        ),
    )

    # Catalog connectors (CDG-1.1, #5952). A connector base URL that resolves to a private,
    # loopback or link-local address is refused unless one of these CIDRs (comma-separated,
    # e.g. ``10.20.0.0/16,192.168.4.7``) contains every address it resolves to. This is the
    # operator's allowlist for a gateway admin API that only listens inside the network.
    connector_private_network_allowlist: str = Field(
        default="",
        validation_alias=AliasChoices(
            "APIOME_CONNECTOR_PRIVATE_NETWORK_ALLOWLIST",
            "connector_private_network_allowlist",
        ),
    )

    # Remote $ref resolution (MFI-29.4, #4391). An import resolves external `$ref` URLs
    # only when it explicitly asks for it (``SpecImportOptions.resolve_remote_refs``,
    # default false) — these settings bound what that opt-in may do and let an operator
    # switch the capability off entirely:
    #
    #   remote_ref_resolution_allowed   Kill switch. False makes every import behave as if
    #                                   resolution were off (external refs are reported as
    #                                   findings, nothing is fetched), regardless of the
    #                                   per-import flag.
    #   remote_ref_max_refs             Maximum references inlined per import.
    #   remote_ref_max_depth            Maximum nesting depth of chained remote references.
    #   remote_ref_max_bytes            Total fetched-bytes ceiling per import.
    #   remote_ref_fetch_timeout_seconds  Per-request timeout.
    #   remote_ref_total_timeout_seconds  Wall-clock deadline for a whole resolution run;
    #                                   keep it below the intake guard's per-stage wall
    #                                   clock so the resolver's own budget fires first.
    #   remote_ref_cache_*              Bounds for the process-wide content-addressed cache
    #                                   that keeps a re-import from re-fetching.
    remote_ref_resolution_allowed: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "APIOME_REMOTE_REF_RESOLUTION_ALLOWED",
            "remote_ref_resolution_allowed",
        ),
    )
    remote_ref_max_refs: int = Field(
        default=50,
        validation_alias=AliasChoices("APIOME_REMOTE_REF_MAX_REFS", "remote_ref_max_refs"),
    )
    remote_ref_max_depth: int = Field(
        default=5,
        validation_alias=AliasChoices("APIOME_REMOTE_REF_MAX_DEPTH", "remote_ref_max_depth"),
    )
    remote_ref_max_bytes: int = Field(
        default=4 * 1024 * 1024,
        validation_alias=AliasChoices("APIOME_REMOTE_REF_MAX_BYTES", "remote_ref_max_bytes"),
    )
    remote_ref_fetch_timeout_seconds: float = Field(
        default=5.0,
        validation_alias=AliasChoices(
            "APIOME_REMOTE_REF_FETCH_TIMEOUT_SECONDS",
            "remote_ref_fetch_timeout_seconds",
        ),
    )
    remote_ref_total_timeout_seconds: float = Field(
        default=15.0,
        validation_alias=AliasChoices(
            "APIOME_REMOTE_REF_TOTAL_TIMEOUT_SECONDS",
            "remote_ref_total_timeout_seconds",
        ),
    )
    remote_ref_cache_max_entries: int = Field(
        default=64,
        validation_alias=AliasChoices(
            "APIOME_REMOTE_REF_CACHE_MAX_ENTRIES",
            "remote_ref_cache_max_entries",
        ),
    )
    remote_ref_cache_max_bytes: int = Field(
        default=16 * 1024 * 1024,
        validation_alias=AliasChoices(
            "APIOME_REMOTE_REF_CACHE_MAX_BYTES",
            "remote_ref_cache_max_bytes",
        ),
    )
    remote_ref_cache_ttl_seconds: float = Field(
        default=900.0,
        validation_alias=AliasChoices(
            "APIOME_REMOTE_REF_CACHE_TTL_SECONDS",
            "remote_ref_cache_ttl_seconds",
        ),
    )

    # Per-tenant rate limiting (#3612, RCH-5 #7528). Verified traffic (a session JWT
    # that verifies, or an API key the database verified) uses the higher limit,
    # bucketed per tenant / user / key; everything else uses the lower one,
    # bucketed per client address (and tenant slug). Set ``APIOME_RATE_LIMIT_ENABLED=false`` to
    # disable entirely. Limits are per replica (in-process counter).
    rate_limit_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "APIOME_RATE_LIMIT_ENABLED",
            "rate_limit_enabled",
        ),
    )
    rate_limit_authenticated_per_minute: int = Field(
        default=600,
        validation_alias=AliasChoices(
            "APIOME_RATE_LIMIT_AUTHENTICATED_PER_MINUTE",
            "rate_limit_authenticated_per_minute",
        ),
    )
    rate_limit_public_per_minute: int = Field(
        default=120,
        validation_alias=AliasChoices(
            "APIOME_RATE_LIMIT_PUBLIC_PER_MINUTE",
            "rate_limit_public_per_minute",
        ),
    )
    rate_limit_window_seconds: int = Field(
        default=60,
        validation_alias=AliasChoices(
            "APIOME_RATE_LIMIT_WINDOW_SECONDS",
            "rate_limit_window_seconds",
        ),
    )
    # RCH-5 (#7528): the reverse proxies in front of the REST API, as comma-separated IPs or
    # CIDRs (e.g. ``172.16.0.0/12,10.0.0.0/8``). When the direct peer is one of them, the client
    # address for per-address rate limits and the access log is the right-most untrusted
    # ``X-Forwarded-For`` hop. Empty (the default) ignores forwarded headers entirely.
    trusted_proxies: str = Field(
        default="",
        validation_alias=AliasChoices(
            "APIOME_TRUSTED_PROXIES",
            "trusted_proxies",
        ),
    )

    # Auth-surface rate limiting (OLO-7.1, #4223). The onboarding endpoints
    # (``/v1/onboarding/*``) complete signup and membership activation, so they get
    # dedicated per-IP and per-account budgets on top of the global middleware.
    # Both budgets share ``rate_limit_window_seconds`` and honour the global
    # ``rate_limit_enabled`` kill switch.
    auth_rate_limit_ip_per_minute: int = Field(
        default=20,
        validation_alias=AliasChoices(
            "APIOME_AUTH_RATE_LIMIT_IP_PER_MINUTE",
            "auth_rate_limit_ip_per_minute",
        ),
    )
    auth_rate_limit_account_per_minute: int = Field(
        default=10,
        validation_alias=AliasChoices(
            "APIOME_AUTH_RATE_LIMIT_ACCOUNT_PER_MINUTE",
            "auth_rate_limit_account_per_minute",
        ),
    )

    # EID-1.2 (#5012): public mailbox domains no workspace may claim for single sign-on.
    # Comma-separated; when set it replaces the built-in list (``app.sso_domain_verification``).
    sso_public_domains: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_SSO_PUBLIC_DOMAINS",
            "sso_public_domains",
        ),
    )

    # Pact Broker surface (PFX-1.2, #6915) — ``/v1/tenants/{tenant}/pact-broker``.
    #
    # ``pact_publish_rate_limit_per_minute``: publish requests one workspace may make per
    # ``rate_limit_window_seconds``, on top of the global middleware (and under its kill switch).
    # A CI fleet publishes once per build, so the default leaves room for a few builds a second.
    pact_publish_rate_limit_per_minute: int = Field(
        default=120,
        validation_alias=AliasChoices(
            "APIOME_PACT_PUBLISH_RATE_LIMIT_PER_MINUTE",
            "pact_publish_rate_limit_per_minute",
        ),
    )
    # ``pact_check_rate_limit_per_minute``: pre-publish checks (``POST …/pacts/check``, PFX-8.4) one
    # workspace may run per ``rate_limit_window_seconds``. Each check compares one pact with up to
    # 20 provider contracts, so it is budgeted apart from publishing.
    pact_check_rate_limit_per_minute: int = Field(
        default=60,
        validation_alias=AliasChoices(
            "APIOME_PACT_CHECK_RATE_LIMIT_PER_MINUTE",
            "pact_check_rate_limit_per_minute",
        ),
    )
    # ``contracts_check_rate_limit_per_minute``: stateless Contracts checks (``POST …/contracts/check``,
    # ``…/check-trace``, building cases with ``…/cases/from``; SCT-1.4) one workspace may run per
    # ``rate_limit_window_seconds``. A check can carry thousands of exchanges, so it is budgeted
    # apart from the general per-key limit.
    contracts_check_rate_limit_per_minute: int = Field(
        default=60,
        validation_alias=AliasChoices(
            "APIOME_CONTRACTS_CHECK_RATE_LIMIT_PER_MINUTE",
            "contracts_check_rate_limit_per_minute",
        ),
    )
    # The largest request body a Contracts check route reads, in bytes (SCT-1.4). The body is read
    # as a stream and abandoned at the limit, so an oversized upload is never held in memory.
    contracts_check_max_bytes: int = Field(
        default=20 * 1024 * 1024,
        validation_alias=AliasChoices("APIOME_CONTRACTS_CHECK_MAX_BYTES", "contracts_check_max_bytes"),
    )
    # The largest spec (or Arazzo) document a check may carry instead of naming a version, in bytes
    # (SCT-5.7): one file's text, or an archive's compressed bytes. It is normalized in memory for
    # that request and never stored, so it stays well under the body limit above.
    contracts_check_spec_max_bytes: int = Field(
        default=5 * 1024 * 1024,
        validation_alias=AliasChoices("APIOME_CONTRACTS_CHECK_SPEC_MAX_BYTES", "contracts_check_spec_max_bytes"),
    )
    # The largest HAR capture ``POST …/contracts/{slug}/cases/from?source=har`` reads, in bytes
    # (SCT-3.6). A browser capture of a whole session is tens of megabytes, far over the limit of a
    # check; it is read as a stream, abandoned at this limit, and walked one entry at a time.
    contracts_cases_from_max_bytes: int = Field(
        default=64 * 1024 * 1024,
        validation_alias=AliasChoices("APIOME_CONTRACTS_CASES_FROM_MAX_BYTES", "contracts_cases_from_max_bytes"),
    )
    # The wall-clock budget of one Contracts check request, in seconds (SCT-2.5). A batch that is not
    # checked within it is refused whole (413 ``contracts-check-over-time-budget``), never answered
    # in part; split it and send the parts.
    contracts_check_time_budget_seconds: float = Field(
        default=25.0,
        validation_alias=AliasChoices(
            "APIOME_CONTRACTS_CHECK_TIME_BUDGET_SECONDS", "contracts_check_time_budget_seconds"
        ),
    )
    # The anonymous check of published versions (SCT-7.5, #7416): checks one address may run per
    # ``rate_limit_window_seconds``.
    contracts_public_check_rate_limit_per_minute: int = Field(
        default=10,
        gt=0,
        validation_alias=AliasChoices(
            "APIOME_CONTRACTS_PUBLIC_CHECK_RATE_LIMIT_PER_MINUTE",
            "contracts_public_check_rate_limit_per_minute",
        ),
    )
    # …and checks all anonymous readers together may run against one project.
    contracts_public_check_project_rate_limit_per_minute: int = Field(
        default=120,
        gt=0,
        validation_alias=AliasChoices(
            "APIOME_CONTRACTS_PUBLIC_CHECK_PROJECT_RATE_LIMIT_PER_MINUTE",
            "contracts_public_check_project_rate_limit_per_minute",
        ),
    )
    # The largest body it reads, in bytes: one exchange, far under the members' limit.
    contracts_public_check_max_bytes: int = Field(
        default=256 * 1024,
        gt=0,
        validation_alias=AliasChoices(
            "APIOME_CONTRACTS_PUBLIC_CHECK_MAX_BYTES",
            "contracts_public_check_max_bytes",
        ),
    )
    # How long its schema validation may run (``app.bounded_validation``) before it is refused whole.
    contracts_public_check_time_budget_seconds: float = Field(
        default=2.0,
        gt=0,
        validation_alias=AliasChoices(
            "APIOME_CONTRACTS_PUBLIC_CHECK_TIME_BUDGET_SECONDS",
            "contracts_public_check_time_budget_seconds",
        ),
    )
    # SCT-3.3 (#7387): a run of a saved contract with more enabled cases than this is started as a
    # job (202, state `running`, progress in `cases_done`) instead of being checked in the request.
    contracts_run_inline_max_cases: int = Field(
        default=100,
        ge=0,
        le=500,
        validation_alias=AliasChoices("APIOME_CONTRACTS_RUN_INLINE_MAX_CASES", "contracts_run_inline_max_cases"),
    )
    # A run still `running` this long after it started is taken to be stopped (its process ended)
    # and is marked `error` by the retention sweep.
    contracts_run_stale_minutes: int = Field(
        default=30,
        ge=1,
        validation_alias=AliasChoices("APIOME_CONTRACTS_RUN_STALE_MINUTES", "contracts_run_stale_minutes"),
    )
    # SCT-3.4 (#7388): contracts whose policy is `latest-published` / `every-version` run themselves
    # on publish, on a draft change and on their schedule (app.contract_automation).
    #   contracts_automation_enabled           Kill switch: no runs are queued or drained when False.
    #   contracts_automation_interval_seconds  How often the worker drains the queue (and looks for
    #                                          due schedules); a publish that breaks a bound
    #                                          contract has its run within a minute.
    #   contracts_automation_batch_size        Queued runs checked per tick (schedules looked at per
    #                                          tick; ten times as many draft pairs per draft sweep).
    #   contracts_draft_debounce_seconds       At most one draft-change run per contract per draft
    #                                          per this many seconds.
    #   contracts_draft_sweep_interval_seconds How often the draft sweep looks for changed drafts
    #                                          (#7572: its own scheduled job, only the drafts and
    #                                          contracts changed since its last pass).
    contracts_automation_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("APIOME_CONTRACTS_AUTOMATION_ENABLED", "contracts_automation_enabled"),
    )
    contracts_automation_interval_seconds: int = Field(
        default=10,
        ge=1,
        le=60,
        validation_alias=AliasChoices(
            "APIOME_CONTRACTS_AUTOMATION_INTERVAL_SECONDS", "contracts_automation_interval_seconds"
        ),
    )
    contracts_automation_batch_size: int = Field(
        default=20,
        ge=1,
        le=500,
        validation_alias=AliasChoices("APIOME_CONTRACTS_AUTOMATION_BATCH_SIZE", "contracts_automation_batch_size"),
    )
    contracts_draft_debounce_seconds: int = Field(
        default=300,
        ge=0,
        validation_alias=AliasChoices("APIOME_CONTRACTS_DRAFT_DEBOUNCE_SECONDS", "contracts_draft_debounce_seconds"),
    )
    contracts_draft_sweep_interval_seconds: int = Field(
        default=60,
        ge=1,
        le=3600,
        validation_alias=AliasChoices(
            "APIOME_CONTRACTS_DRAFT_SWEEP_INTERVAL_SECONDS", "contracts_draft_sweep_interval_seconds"
        ),
    )
    # The largest Pact document accepted, in bytes. A bulk publish request may be this large per
    # contract (base64 included).
    pact_max_bytes: int = Field(
        default=10 * 1024 * 1024,
        validation_alias=AliasChoices("APIOME_PACT_MAX_BYTES", "pact_max_bytes"),
    )
    # A consumer version's pact is fixed once published: publishing different content for the same
    # version is answered 409, as a Pact Broker does by default. Set true to replace the pact
    # instead (the broker's ``allow_dangerous_contract_modification``) — only for teams whose
    # version numbers are not unique per build.
    pact_allow_contract_modification: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "APIOME_PACT_ALLOW_CONTRACT_MODIFICATION",
            "pact_allow_contract_modification",
        ),
    )
    # The tenant-host alias of the Pact Broker surface. With ``pact.example.com`` here, a request
    # to ``https://acme.pact.example.com/<path>`` is served as
    # ``/v1/tenants/acme/pact-broker/<path>``, so a Pact client's broker base URL is the bare host.
    # Empty (the default) turns the alias off. DNS and TLS for ``*.<suffix>`` are the operator's.
    pact_broker_host_suffix: str = Field(
        default="",
        validation_alias=AliasChoices(
            "APIOME_PACT_BROKER_HOST_SUFFIX",
            "pact_broker_host_suffix",
        ),
    )
    # PFX-1.11 (#6924): a deleted pacticipant or version is hidden at once and can be restored for
    # this many days; the retention tick then removes it for good, with its pacts, verification
    # results and deployment records. At least 1.
    pact_deletion_grace_days: int = Field(
        default=30,
        ge=1,
        validation_alias=AliasChoices(
            "APIOME_PACT_DELETION_GRACE_DAYS",
            "pact_deletion_grace_days",
        ),
    )
    # PFX-2.4 (#6928): the largest self-verification report a provider contract may carry, in bytes
    # (decoded). A Schemathesis NDJSON stream of a large API is the biggest thing sent here.
    pact_evidence_max_bytes: int = Field(
        default=5 * 1024 * 1024,
        ge=1024,
        validation_alias=AliasChoices("APIOME_PACT_EVIDENCE_MAX_BYTES", "pact_evidence_max_bytes"),
    )
    # PFX-2.4 (#6928): what a bi-directional comparison does when the provider contract has no
    # passing self-verification evidence (missing, failed or inconclusive). ``warn``: the verdict
    # reads ``unverified`` but the result keeps the comparison's success, and can-i-deploy warns.
    # ``fail``: the result fails, so can-i-deploy says no.
    pact_unverified_provider_contract: Literal["warn", "fail"] = Field(
        default="warn",
        validation_alias=AliasChoices(
            "APIOME_PACT_UNVERIFIED_PROVIDER_CONTRACT",
            "pact_unverified_provider_contract",
        ),
    )

    # COL-4.1 (#4525): presence heartbeats and lock actions per user, per tenant. A tab heartbeats
    # every ~20s, so the default leaves room for many tabs plus lock traffic.
    presence_rate_limit_per_minute: int = Field(
        default=240,
        validation_alias=AliasChoices(
            "APIOME_PRESENCE_RATE_LIMIT_PER_MINUTE",
            "presence_rate_limit_per_minute",
        ),
    )

    # Comment creation rate limiting (COL-1.1, #4513). Opening a thread and replying both write a
    # comment and resolve mentions against the tenant's members, so one user gets a per-tenant
    # budget shared by the two create endpoints, on top of the global middleware. Shares
    # ``rate_limit_window_seconds`` and honours the global ``rate_limit_enabled`` kill switch.
    comment_create_rate_limit_per_minute: int = Field(
        default=30,
        validation_alias=AliasChoices(
            "APIOME_COMMENT_CREATE_RATE_LIMIT_PER_MINUTE",
            "comment_create_rate_limit_per_minute",
        ),
    )

    # PCX-1.1 (#5889): Browse reader sign-in. Magic-link requests are budgeted per address and per
    # client address on top of the global middleware (the SGN-1.5 abuse pattern), sharing
    # ``rate_limit_window_seconds`` and the global ``rate_limit_enabled`` kill switch. A reader
    # session lives ``portal_reader_session_ttl_hours`` (default 7 days) from sign-in.
    portal_magic_link_rate_limit_email_per_minute: int = Field(
        default=3,
        validation_alias=AliasChoices(
            "APIOME_PORTAL_MAGIC_LINK_RATE_LIMIT_EMAIL_PER_MINUTE",
            "portal_magic_link_rate_limit_email_per_minute",
        ),
    )
    portal_magic_link_rate_limit_ip_per_minute: int = Field(
        default=10,
        validation_alias=AliasChoices(
            "APIOME_PORTAL_MAGIC_LINK_RATE_LIMIT_IP_PER_MINUTE",
            "portal_magic_link_rate_limit_ip_per_minute",
        ),
    )
    portal_reader_session_ttl_hours: int = Field(
        default=168,
        ge=1,
        le=24 * 90,
        validation_alias=AliasChoices(
            "APIOME_PORTAL_READER_SESSION_TTL_HOURS",
            "portal_reader_session_ttl_hours",
        ),
    )

    # Export toolchain checks (MFX-44.6, #4372). Each run of a target's toolchain check (``buf lint``…) from
    # Export Studio's Test drive spawns a sandboxed tool process, so one user gets a per-tenant budget of runs
    # on top of the global middleware. Shares ``rate_limit_window_seconds`` and honours the global
    # ``rate_limit_enabled`` kill switch; the toolchain runner's concurrency cap still applies.
    export_tool_check_rate_limit_per_minute: int = Field(
        default=10,
        validation_alias=AliasChoices(
            "APIOME_EXPORT_TOOL_CHECK_RATE_LIMIT_PER_MINUTE",
            "export_tool_check_rate_limit_per_minute",
        ),
    )

    # Mock Server (#3615, RC1-2.2). Free-tier mocks auto-expire after a default TTL (capped at a
    # maximum) and are rate limited per instance on the data plane. Set
    # APIOME_MOCK_SERVER_ENABLED=false to disable provisioning + serving entirely.
    mock_server_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "APIOME_MOCK_SERVER_ENABLED",
            "mock_server_enabled",
        ),
    )
    mock_default_ttl_hours: int = Field(
        default=24,
        validation_alias=AliasChoices(
            "APIOME_MOCK_DEFAULT_TTL_HOURS",
            "mock_default_ttl_hours",
        ),
    )
    mock_max_ttl_hours: int = Field(
        default=168,  # 7 days
        validation_alias=AliasChoices(
            "APIOME_MOCK_MAX_TTL_HOURS",
            "mock_max_ttl_hours",
        ),
    )
    mock_rate_limit_per_minute: int = Field(
        default=60,
        validation_alias=AliasChoices(
            "APIOME_MOCK_RATE_LIMIT_PER_MINUTE",
            "mock_rate_limit_per_minute",
        ),
    )
    mock_public_base_url: str = Field(
        default="http://localhost:8775",
        validation_alias=AliasChoices(
            "APIOME_MOCK_PUBLIC_BASE_URL",
            "mock_public_base_url",
        ),
        description="Public base URL for hosted mock runtime (no trailing slash).",
    )

    # `apiome login` (#5501): the CLI is told to open `<ui_public_url>/cli/login` to approve a
    # sign-in. This is the address people reach apiome-ui at, never an internal service name.
    ui_public_url: str = Field(
        default="http://localhost:3000",
        validation_alias=AliasChoices("APIOME_UI_PUBLIC_URL", "ui_public_url"),
        description="Public base URL of apiome-ui, for the `apiome login` approve page.",
    )

    # Outgoing email (#6384): the same SendGrid sender apiome-ui's auth layer uses. With either
    # unset the mailer (app.mailer) is a no-op, so notification families that email simply skip
    # that channel. The key is never logged.
    sendgrid_api_key: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("SENDGRID_API_KEY", "sendgrid_api_key"),
        description="SendGrid API key REST sends notification email with.",
    )
    email_from: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("EMAIL_FROM", "email_from"),
        description="Sender address, e.g. `Apiome <no-reply@apiome.example>`.",
    )

    # Dry-run mock preview (#5528, MSC-1.2). The mock *engine* lives in apiome-mock, which depends
    # on this package — so REST cannot import it, and a preview that rendered here would be a
    # second implementation of the serving sequence, free to disagree with what the mock actually
    # returns. Instead REST authenticates and authorizes the caller, builds the version's portable
    # mock bundle, and asks apiome-mock's internal ``/__preview__`` endpoint to render it through
    # the very function the data plane calls.
    #
    # This is the *internal* address (service DNS on the private network), never the public one:
    # the endpoint is server-to-server and must not be reachable from a browser. Both halves are
    # required — with either unset the preview route fails closed with 503 rather than reaching an
    # unauthenticated endpoint. ``APIOME_MOCK_INTERNAL_TOKEN`` must match the value given to
    # apiome-mock, and is deliberately *not* the ``INTERNAL_SERVICE_TOKEN`` shared with apiome-ui:
    # rendering a preview should not carry the token that unseals provider secrets.
    mock_internal_base_url: str = Field(
        default="",
        validation_alias=AliasChoices(
            "APIOME_MOCK_INTERNAL_BASE_URL",
            "mock_internal_base_url",
        ),
        description="Internal base URL of the apiome-mock service (no trailing slash); unset disables preview.",
    )
    mock_internal_token: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_MOCK_INTERNAL_TOKEN",
            "mock_internal_token",
        ),
        description="Shared secret presented to apiome-mock's internal preview endpoint.",
    )
    mock_client_address_secret: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_MOCK_CLIENT_ADDRESS_SECRET",
            "mock_client_address_secret",
        ),
        description=(
            "Secret shared with apiome-mock (and Browse) that signs the caller's address on relayed "
            "mock requests (#7736); unset sends no address, so all callers count as this service."
        ),
    )
    mock_preview_timeout_seconds: float = Field(
        default=10.0,
        validation_alias=AliasChoices(
            "APIOME_MOCK_PREVIEW_TIMEOUT_SECONDS",
            "mock_preview_timeout_seconds",
        ),
        description="Ceiling on one preview render round trip to apiome-mock.",
    )
    mock_preview_rate_limit_per_minute: int = Field(
        default=120,
        validation_alias=AliasChoices(
            "APIOME_MOCK_PREVIEW_RATE_LIMIT_PER_MINUTE",
            "mock_preview_rate_limit_per_minute",
        ),
        description="Preview renders one version may request per minute (real work on caller input).",
    )
    mock_preview_max_body_bytes: int = Field(
        default=262_144,
        validation_alias=AliasChoices(
            "APIOME_MOCK_PREVIEW_MAX_BODY_BYTES",
            "mock_preview_max_body_bytes",
        ),
        description="Largest synthetic request body a preview will render (256 KiB).",
    )

    # Hosted sandbox serving (#5532, MSC-2.2). The mock *engine* lives in apiome-mock, so the
    # ``/v1/mock/{id}/...`` data plane no longer resolves anything itself: it builds the sandbox's
    # portable bundle and asks apiome-mock's internal ``/__sandbox__`` endpoint to serve the
    # request. It reuses ``mock_internal_base_url`` / ``mock_internal_token`` above, because it is
    # the same service over the same internal hop as the preview endpoint. Without them configured
    # the data plane answers 503 rather than falling back to a second engine — having no second
    # engine is the point of MSC-2.2.
    mock_sandbox_timeout_seconds: float = Field(
        default=35.0,
        validation_alias=AliasChoices(
            "APIOME_MOCK_SANDBOX_TIMEOUT_SECONDS",
            "mock_sandbox_timeout_seconds",
        ),
        description=(
            "Ceiling on one sandbox serve round trip to apiome-mock. Above the 30s injected-latency "
            "cap, so a chaos-delayed response is not cut off by the transport."
        ),
    )
    mock_sandbox_max_body_bytes: int = Field(
        default=1_048_576,
        validation_alias=AliasChoices(
            "APIOME_MOCK_SANDBOX_MAX_BODY_BYTES",
            "mock_sandbox_max_body_bytes",
        ),
        description="Largest request body the data plane will carry to apiome-mock (1 MiB).",
    )

    # Export test-drive mocks (MFX-44.5, #4371). The Export Studio provisions a *short-lived*
    # mock from an emitted artifact rather than a published version, so it gets its own TTL band
    # (minutes, not hours), its own per-tenant concurrency cap, and its own document-size ceiling.
    # It is additionally gated by ``mock_server_enabled`` — without the mock engine there is no
    # infrastructure to bind to, and the Studio hides the tab (the MFX-44.1 capability flag).
    export_mock_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "APIOME_EXPORT_MOCK_ENABLED",
            "export_mock_enabled",
        ),
        description="Enable provisioning ephemeral mocks from emitted export artifacts.",
    )
    export_mock_default_ttl_minutes: int = Field(
        default=30,
        validation_alias=AliasChoices(
            "APIOME_EXPORT_MOCK_DEFAULT_TTL_MINUTES",
            "export_mock_default_ttl_minutes",
        ),
        description="Auto-teardown TTL applied to a test-drive mock when the caller names none.",
    )
    export_mock_max_ttl_minutes: int = Field(
        default=240,
        validation_alias=AliasChoices(
            "APIOME_EXPORT_MOCK_MAX_TTL_MINUTES",
            "export_mock_max_ttl_minutes",
        ),
        description="Hard ceiling a requested test-drive TTL is clamped to.",
    )
    export_mock_max_per_tenant: int = Field(
        default=3,
        validation_alias=AliasChoices(
            "APIOME_EXPORT_MOCK_MAX_PER_TENANT",
            "export_mock_max_per_tenant",
        ),
        description="Concurrent live test-drive mocks one tenant may hold.",
    )
    export_mock_max_document_bytes: int = Field(
        default=2_097_152,  # 2 MiB
        validation_alias=AliasChoices(
            "APIOME_EXPORT_MOCK_MAX_DOCUMENT_BYTES",
            "export_mock_max_document_bytes",
        ),
        description="Largest emitted document that may be frozen into a test-drive mock.",
    )
    export_mock_request_log_size: int = Field(
        default=50,
        validation_alias=AliasChoices(
            "APIOME_EXPORT_MOCK_REQUEST_LOG_SIZE",
            "export_mock_request_log_size",
        ),
        description="Most recent data-plane requests retained per mock for the request log.",
    )
    slate_portal_base_url: str = Field(
        default="https://portal.apiome.dev",
        validation_alias=AliasChoices(
            "APIOME_SLATE_PORTAL_BASE_URL",
            "slate_portal_base_url",
        ),
        description=(
            "Canonical base URL of published Slate documentation portals, used to build "
            "the human-page and agent-output URLs a project's portal is served under "
            "(no trailing slash). A project's portal root is this value plus '/<project_slug>'."
        ),
    )

    # MCP test harness (#3689, V2-MCP-22.3 / MCAT-8.3). Each live test invocation against a
    # cataloged endpoint hits a real external server, so the test console is rate limited
    # *per endpoint* (in addition to the global per-tenant middleware) to protect that server
    # from a flood of test traffic. The fixed window matches the global limiter's
    # ``rate_limit_window_seconds``, and the per-endpoint limit honours the global
    # ``rate_limit_enabled`` kill switch.
    mcp_test_rate_limit_per_minute: int = Field(
        default=30,
        validation_alias=AliasChoices(
            "APIOME_MCP_TEST_RATE_LIMIT_PER_MINUTE",
            "mcp_test_rate_limit_per_minute",
        ),
    )

    # MCP public publish guards (V2-MCP-23.5 / MCAT-9.5, #3695). The lowest lint grade (A-F) an
    # endpoint's current snapshot may have to be published to the public catalog; ``off`` turns the
    # grade guard off. The credential and reachability guards are always on. See
    # app.mcp_publish_guards.
    mcp_publish_min_grade: str = Field(
        default="C",
        validation_alias=AliasChoices(
            "APIOME_MCP_PUBLISH_MIN_GRADE",
            "mcp_publish_min_grade",
        ),
    )

    # Public browse export guards (MFX-7.3, #3862). The anonymous
    # ``/v1/browse/.../export/*`` surface runs emitters without auth, so it gets a
    # dedicated per-IP rate limit (in addition to the global middleware) and a hard
    # cap on ``/document`` response size. Both honour ``rate_limit_enabled`` for the
    # limiter only; set ``public_browse_export_document_max_bytes`` to ``0`` to disable
    # the size cap.
    public_browse_export_rate_limit_per_minute: int = Field(
        default=30,
        validation_alias=AliasChoices(
            "APIOME_PUBLIC_BROWSE_EXPORT_RATE_LIMIT_PER_MINUTE",
            "public_browse_export_rate_limit_per_minute",
        ),
    )
    public_browse_export_document_max_bytes: int = Field(
        default=8_388_608,  # 8 MiB — matches archive_max_file_bytes
        validation_alias=AliasChoices(
            "APIOME_PUBLIC_BROWSE_EXPORT_DOCUMENT_MAX_BYTES",
            "public_browse_export_document_max_bytes",
        ),
    )

    # Public apiome-browse site root (MFX-32.3, #4297): what the tenant ``agents.json`` /
    # ``llms.txt`` links point at when the caller passes no ``site_url`` (apiome-browse passes its
    # own). Empty → site-relative links.
    public_browse_url: str = Field(
        default="",
        validation_alias=AliasChoices("APIOME_PUBLIC_BROWSE_URL", "public_browse_url"),
    )

    # Async export job artifact retention (MFX-4.3, #3850). A completed export job keeps its
    # emitted artifact bytes in memory so the download route can serve them without re-emitting.
    # That retained artifact is *temporary*: after this many hours it is dropped and the
    # download route returns 410 Gone (the poller must resubmit the job). Set to ``0`` (or any
    # non-positive value) to disable expiry entirely — the artifact is then retained for the
    # process lifetime, matching the pre-4.3 behaviour.
    export_artifact_retention_hours: int = Field(
        default=24,
        validation_alias=AliasChoices(
            "APIOME_EXPORT_ARTIFACT_RETENTION_HOURS",
            "export_artifact_retention_hours",
        ),
    )

    # Shared export artifact size guards (IXH-6.1, #5120). At emit time the delivery payload
    # (single-file UTF-8 or multi-file zip) must fit under ``export_artifact_max_bytes`` or the
    # job fails with a clear error rather than storing a truncated body. Artifacts at or below
    # ``export_artifact_db_max_bytes`` are stored as a DB BYTEA; larger ones (still under the
    # hard cap) go to the document store (``document_store`` = ``s3`` or ``filesystem``; with
    # ``db`` such an export fails). Defaults are equal so every artifact uses the DB backend
    # until the hard cap is raised or the DB threshold is lowered.
    export_artifact_max_bytes: int = Field(
        default=33_554_432,  # 32 MiB
        validation_alias=AliasChoices(
            "APIOME_EXPORT_ARTIFACT_MAX_BYTES",
            "export_artifact_max_bytes",
        ),
    )
    export_artifact_db_max_bytes: int = Field(
        default=33_554_432,  # 32 MiB — same as hard cap → DB-only by default
        validation_alias=AliasChoices(
            "APIOME_EXPORT_ARTIFACT_DB_MAX_BYTES",
            "export_artifact_db_max_bytes",
        ),
    )

    # Document store (COA-5.1, #7077). One storage interface (``app.document_store``) for
    # immutable, content-addressed objects: captured originals, rendered documents and export
    # artifacts above the DB threshold. ``document_store`` picks the backend:
    #
    # * ``db`` (default) — bytes in Postgres (``apiome.document_store_blob``), capped per object
    #   by ``document_store_db_max_bytes``; an install without a bucket keeps working.
    # * ``s3`` — any S3-compatible service (AWS, MinIO, Garage, Cloudflare R2, GCS interop).
    #   Needs ``document_store_bucket``; a non-AWS service also needs
    #   ``document_store_endpoint_url`` and usually ``document_store_addressing_style=path``.
    # * ``filesystem`` — a directory on this host (``document_store_path``); development and
    #   single-node installs only, because every REST instance must see the same directory.
    #
    # ``document_store_prefix`` is the folder every object is written under, for all backends:
    # ``<prefix>/tenants/<tenant_id>/objects/sha256/<aa>/<hex>``. Empty writes at the root.
    # Static keys are optional: without them boto3's own chain applies (environment, shared
    # config, IAM role). The endpoint passes the SSRF guard; ``document_store_allow_private``
    # lifts the address filter for this endpoint only (a store on your own network), without
    # opening user-supplied URLs the way ``ssrf_allow_private`` does.
    document_store: str = Field(
        default="db",
        validation_alias=AliasChoices("APIOME_DOCUMENT_STORE", "document_store"),
    )
    document_store_bucket: str = Field(
        default="",
        validation_alias=AliasChoices("APIOME_DOCUMENT_STORE_BUCKET", "document_store_bucket"),
    )
    document_store_prefix: str = Field(
        default="apiome",
        validation_alias=AliasChoices("APIOME_DOCUMENT_STORE_PREFIX", "document_store_prefix"),
    )
    document_store_path: str = Field(
        default="",
        validation_alias=AliasChoices("APIOME_DOCUMENT_STORE_PATH", "document_store_path"),
    )
    document_store_region: str = Field(
        default="",
        validation_alias=AliasChoices("APIOME_DOCUMENT_STORE_REGION", "document_store_region"),
    )
    document_store_endpoint_url: str = Field(
        default="",
        validation_alias=AliasChoices("APIOME_DOCUMENT_STORE_ENDPOINT_URL", "document_store_endpoint_url"),
    )
    # ``auto`` (boto3 decides), ``path`` (``https://host/bucket/key``) or ``virtual``
    # (``https://bucket.host/key``).
    document_store_addressing_style: str = Field(
        default="auto",
        validation_alias=AliasChoices("APIOME_DOCUMENT_STORE_ADDRESSING_STYLE", "document_store_addressing_style"),
    )
    # Server-side encryption asked for on every write: empty (the bucket's default), ``s3``
    # (SSE-S3, AES256) or ``kms`` (SSE-KMS, with ``document_store_kms_key_id`` or the bucket's
    # default key).
    document_store_sse: str = Field(
        default="",
        validation_alias=AliasChoices("APIOME_DOCUMENT_STORE_SSE", "document_store_sse"),
    )
    document_store_kms_key_id: str = Field(
        default="",
        validation_alias=AliasChoices("APIOME_DOCUMENT_STORE_KMS_KEY_ID", "document_store_kms_key_id"),
    )
    document_store_access_key_id: str = Field(
        default="",
        validation_alias=AliasChoices("APIOME_DOCUMENT_STORE_ACCESS_KEY_ID", "document_store_access_key_id"),
    )
    document_store_secret_access_key: str = Field(
        default="",
        validation_alias=AliasChoices("APIOME_DOCUMENT_STORE_SECRET_ACCESS_KEY", "document_store_secret_access_key"),
    )
    # Lifetime of a presigned download link when the caller names none (1 s – 7 days).
    document_store_presign_ttl_seconds: int = Field(
        default=300,
        validation_alias=AliasChoices("APIOME_DOCUMENT_STORE_PRESIGN_TTL_SECONDS", "document_store_presign_ttl_seconds"),
    )
    # What startup does when the configured store is unusable (COA-5.9, #7085): empty (the
    # default) refuses to start, with a redacted message naming the setting to fix; ``db`` logs
    # the error and starts on the database backend instead, which ``/health`` and
    # ``GET /v1/ops/document-store`` then report as a fallback.
    document_store_fallback: str = Field(
        default="",
        validation_alias=AliasChoices("APIOME_DOCUMENT_STORE_FALLBACK", "document_store_fallback"),
    )
    # Document lifecycle (COA-5.10, #7086). ``app.document_lifecycle`` runs every
    # ``document_lifecycle_interval_seconds`` (0 turns the schedule off): it deletes objects no
    # live revision has used for ``document_gc_grace_hours``, drops rendered documents replaced
    # that long ago, empties the store prefix of tenants deleted ``tenant_purge_grace_days`` ago, and
    # re-hashes ``document_integrity_sample`` objects (the least recently verified first; 0 skips it).
    document_lifecycle_interval_seconds: int = Field(
        default=3600,
        ge=0,
        validation_alias=AliasChoices(
            "APIOME_DOCUMENT_LIFECYCLE_INTERVAL_SECONDS", "document_lifecycle_interval_seconds"
        ),
    )
    document_gc_grace_hours: float = Field(
        default=24.0,
        ge=0,
        validation_alias=AliasChoices("APIOME_DOCUMENT_GC_GRACE_HOURS", "document_gc_grace_hours"),
    )
    # How long a deleted tenant can be restored (RCU-7, #7811). Its stored files and its rows are kept
    # that long, then deleted for good (#7782).
    # apiome-ui reads the same variable for its restore window.
    tenant_purge_grace_days: int = Field(
        default=30,
        ge=1,
        validation_alias=AliasChoices("APIOME_TENANT_PURGE_GRACE_DAYS", "tenant_purge_grace_days"),
    )
    document_integrity_sample: int = Field(
        default=100,
        ge=0,
        validation_alias=AliasChoices("APIOME_DOCUMENT_INTEGRITY_SAMPLE", "document_integrity_sample"),
    )
    # Largest single object the ``db`` backend accepts.
    document_store_db_max_bytes: int = Field(
        default=33_554_432,
        validation_alias=AliasChoices("APIOME_DOCUMENT_STORE_DB_MAX_BYTES", "document_store_db_max_bytes"),
    )
    # Originals of at least this many bytes are stored gzip-coded (COA-5.3, #7079); smaller ones,
    # and content gzip does not shrink, are stored as they are. 0 turns the coding off.
    document_store_gzip_min_bytes: int = Field(
        default=65_536,
        ge=0,
        validation_alias=AliasChoices("APIOME_DOCUMENT_STORE_GZIP_MIN_BYTES", "document_store_gzip_min_bytes"),
    )
    # Parsed canonical models kept in-process by source digest (COA-5.4, #7080). The cache holds
    # at most ``canonical_model_cache_entries`` models whose sources add up to at most
    # ``canonical_model_cache_max_bytes``; either at 0 turns it off. Each worker has its own.
    canonical_model_cache_entries: int = Field(
        default=32,
        ge=0,
        validation_alias=AliasChoices("APIOME_CANONICAL_MODEL_CACHE_ENTRIES", "canonical_model_cache_entries"),
    )
    canonical_model_cache_max_bytes: int = Field(
        default=16_777_216,
        ge=0,
        validation_alias=AliasChoices("APIOME_CANONICAL_MODEL_CACHE_MAX_BYTES", "canonical_model_cache_max_bytes"),
    )
    document_store_allow_private: bool = Field(
        default=False,
        validation_alias=AliasChoices("APIOME_DOCUMENT_STORE_ALLOW_PRIVATE", "document_store_allow_private"),
    )
    # Per-tenant bring-your-own buckets (COA-5.15, #7092). Off by default: with it off no tenant
    # can point its documents at its own bucket or start a move, but a tenant already on its own
    # bucket keeps reading and writing there. ``document_store_tenant_allow_private`` lifts the
    # SSRF address filter for tenant bucket endpoints (tenants running MinIO on your own network);
    # leave it off on a shared install, where a tenant must not reach private addresses.
    document_store_allow_tenant_buckets: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "APIOME_DOCUMENT_STORE_ALLOW_TENANT_BUCKETS", "document_store_allow_tenant_buckets"
        ),
    )
    document_store_tenant_allow_private: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "APIOME_DOCUMENT_STORE_TENANT_ALLOW_PRIVATE", "document_store_tenant_allow_private"
        ),
    )

    # Export webhook delivery (MFX-38.2, #4329). A delivery POSTs the export result to a URL; a
    # bundle up to ``export_webhook_inline_max_bytes`` rides in the body, a larger one as a signed
    # fetch link on ``api_public_url`` (falling back to ``repository_webhook_base_url``), valid for
    # ``export_webhook_fetch_url_ttl_seconds`` or until the artifact expires, whichever is first.
    # The link is signed with ``export_fetch_url_signing_key`` — when unset, a key derived from the
    # JWT secret (domain-separated, so a link signature is never a valid token signature).
    api_public_url: str = Field(
        default="",
        validation_alias=AliasChoices("APIOME_API_PUBLIC_URL", "api_public_url"),
        description="Public base URL of apiome-rest (no trailing slash), for links handed to "
        "outside systems such as an export webhook's bundle fetch link.",
    )
    # Agent runtime ``server.json`` export (AAU-5.1, #5722). ``agent_mcp_public_url`` is the public
    # streamable-HTTP URL of the apiome-mcp agent runtime (its ``/agent/mcp`` path) every exported
    # ``remotes[]`` entry names. ``agent_mcp_protected_resource_metadata_url`` is the runtime's
    # RFC 9728 Protected Resource Metadata URL (AAU-1.1): when set, the export's auth hint is OAuth
    # with that URL; when empty, OAuth is unavailable and the hint is an agent key.
    agent_mcp_public_url: str = Field(
        default="http://localhost:8765/agent/mcp",
        validation_alias=AliasChoices("APIOME_AGENT_MCP_PUBLIC_URL", "agent_mcp_public_url"),
        description="Public streamable-HTTP URL of the agent runtime (`/agent/mcp`), named in "
        "exported server.json remotes.",
    )
    agent_mcp_protected_resource_metadata_url: str = Field(
        default="",
        validation_alias=AliasChoices(
            "APIOME_AGENT_MCP_PRM_URL", "agent_mcp_protected_resource_metadata_url"
        ),
        description="The agent runtime's Protected Resource Metadata URL; empty means OAuth is "
        "unavailable and exported server.json documents hint an agent key.",
    )
    export_webhook_inline_max_bytes: int = Field(
        default=1_048_576,  # 1 MiB
        validation_alias=AliasChoices(
            "APIOME_EXPORT_WEBHOOK_INLINE_MAX_BYTES",
            "export_webhook_inline_max_bytes",
        ),
    )
    export_webhook_fetch_url_ttl_seconds: int = Field(
        default=86_400,  # 24 hours
        validation_alias=AliasChoices(
            "APIOME_EXPORT_WEBHOOK_FETCH_URL_TTL_SECONDS",
            "export_webhook_fetch_url_ttl_seconds",
        ),
    )
    export_fetch_url_signing_key: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_EXPORT_FETCH_URL_SIGNING_KEY",
            "export_fetch_url_signing_key",
        ),
    )

    # Export job limits (X5, #6226). ``export_job_timeout_seconds`` caps one job's wall clock:
    # a job still running when it elapses fails with ``EXPORT_JOB_TIMED_OUT``.
    # ``export_max_concurrent_jobs_per_tenant`` caps a workspace's queued + running export jobs:
    # a submit past it is refused with ``429``. Each refusal names its limit and setting. ``0`` (or
    # any non-positive value) disables that limit.
    export_job_timeout_seconds: int = Field(
        default=1800,  # 30 minutes
        validation_alias=AliasChoices(
            "APIOME_EXPORT_JOB_TIMEOUT_SECONDS",
            "export_job_timeout_seconds",
        ),
    )
    export_max_concurrent_jobs_per_tenant: int = Field(
        default=5,
        validation_alias=AliasChoices(
            "APIOME_EXPORT_MAX_CONCURRENT_JOBS_PER_TENANT",
            "export_max_concurrent_jobs_per_tenant",
        ),
    )
    # Export jobs in the worker (JOB-1.14, #7997). ``export_max_concurrent_workers`` is the most
    # ``export.run`` jobs one worker runs at once, across all tenants; each is a child process.
    export_max_concurrent_workers: int = Field(
        default=2,
        ge=1,
        le=64,
        validation_alias=AliasChoices(
            "APIOME_EXPORT_MAX_CONCURRENT_WORKERS",
            "export_max_concurrent_workers",
        ),
    )

    # Export failure-rate alert (X8, #6229; ``app.export_job_health``). Fires when the last
    # ``export_failure_alert_window_seconds`` hold at least ``export_failure_alert_min_jobs``
    # completed-or-failed export jobs and at least ``export_failure_alert_rate`` of them failed.
    # Per replica, like the rest of the metrics plane. A rate of ``0`` or less turns it off.
    export_failure_alert_rate: float = Field(
        default=0.2,
        validation_alias=AliasChoices(
            "APIOME_EXPORT_FAILURE_ALERT_RATE",
            "export_failure_alert_rate",
        ),
    )
    export_failure_alert_min_jobs: int = Field(
        default=10,
        validation_alias=AliasChoices(
            "APIOME_EXPORT_FAILURE_ALERT_MIN_JOBS",
            "export_failure_alert_min_jobs",
        ),
    )
    export_failure_alert_window_seconds: int = Field(
        default=900,  # 15 minutes
        validation_alias=AliasChoices(
            "APIOME_EXPORT_FAILURE_ALERT_WINDOW_SECONDS",
            "export_failure_alert_window_seconds",
        ),
    )

    # Async job row retention (IXH-6.3, #5122). Terminal jobs older than these windows
    # (measured from updated_at) are claimed by the scheduled sweep, summarized into
    # async_job_history, then deleted (export artifacts CASCADE). ``0`` disables reap for
    # that (kind, state) pair. Defaults: completed/canceled 7d, failed 30d.
    async_job_retention_export_completed_hours: int = Field(
        default=168,
        validation_alias=AliasChoices(
            "APIOME_ASYNC_JOB_RETENTION_EXPORT_COMPLETED_HOURS",
            "async_job_retention_export_completed_hours",
        ),
    )
    async_job_retention_export_failed_hours: int = Field(
        default=720,
        validation_alias=AliasChoices(
            "APIOME_ASYNC_JOB_RETENTION_EXPORT_FAILED_HOURS",
            "async_job_retention_export_failed_hours",
        ),
    )
    async_job_retention_export_canceled_hours: int = Field(
        default=168,
        validation_alias=AliasChoices(
            "APIOME_ASYNC_JOB_RETENTION_EXPORT_CANCELED_HOURS",
            "async_job_retention_export_canceled_hours",
        ),
    )
    async_job_retention_spec_import_completed_hours: int = Field(
        default=168,
        validation_alias=AliasChoices(
            "APIOME_ASYNC_JOB_RETENTION_SPEC_IMPORT_COMPLETED_HOURS",
            "async_job_retention_spec_import_completed_hours",
        ),
    )
    async_job_retention_spec_import_failed_hours: int = Field(
        default=720,
        validation_alias=AliasChoices(
            "APIOME_ASYNC_JOB_RETENTION_SPEC_IMPORT_FAILED_HOURS",
            "async_job_retention_spec_import_failed_hours",
        ),
    )
    async_job_retention_spec_import_canceled_hours: int = Field(
        default=168,
        validation_alias=AliasChoices(
            "APIOME_ASYNC_JOB_RETENTION_SPEC_IMPORT_CANCELED_HOURS",
            "async_job_retention_spec_import_canceled_hours",
        ),
    )
    async_job_history_retention_days: int = Field(
        default=90,
        validation_alias=AliasChoices(
            "APIOME_ASYNC_JOB_HISTORY_RETENTION_DAYS",
            "async_job_history_retention_days",
        ),
    )
    async_job_retention_sweep_batch_size: int = Field(
        default=100,
        validation_alias=AliasChoices(
            "APIOME_ASYNC_JOB_RETENTION_SWEEP_BATCH_SIZE",
            "async_job_retention_sweep_batch_size",
        ),
    )

    # Quality-rank telemetry retention (IXH-2.7, #5102). Every grade an import or export
    # produces appends one apiome.quality_rank_observations row, so the table grows with
    # traffic. The default window is comfortably wider than the widest window the trends
    # API will aggregate (quality_rank_telemetry.MAX_WINDOW_DAYS), so retention can never
    # truncate a supported read. 0 or below keeps observations forever.
    quality_rank_retention_days: int = Field(
        default=180,
        validation_alias=AliasChoices(
            "APIOME_QUALITY_RANK_RETENTION_DAYS",
            "quality_rank_retention_days",
        ),
    )

    # Schema test suites (IXH-5.7, #5119). Suites persist payloads plus expected verdicts
    # and re-run them per revision, so both halves are bounded: content (payloads per suite,
    # 256 KiB per payload via the V240 CHECK, findings persisted per result) and history
    # (runs per suite pruned on write beyond the cap; runs older than the retention window
    # pruned by the IXH-6.3 sweep tick, always keeping each suite's newest ``keep_min`` so
    # a rarely-run suite never loses its regression baseline). retention_days of 0 or below
    # keeps runs forever; the per-suite cap still applies.
    schema_suite_max_payloads: int = Field(
        default=50,
        validation_alias=AliasChoices(
            "APIOME_SCHEMA_SUITE_MAX_PAYLOADS",
            "schema_suite_max_payloads",
        ),
    )
    schema_suite_result_findings_cap: int = Field(
        default=20,
        validation_alias=AliasChoices(
            "APIOME_SCHEMA_SUITE_RESULT_FINDINGS_CAP",
            "schema_suite_result_findings_cap",
        ),
    )
    schema_suite_run_retention_days: int = Field(
        default=180,
        validation_alias=AliasChoices(
            "APIOME_SCHEMA_SUITE_RUN_RETENTION_DAYS",
            "schema_suite_run_retention_days",
        ),
    )
    schema_suite_run_keep_min: int = Field(
        default=20,
        validation_alias=AliasChoices(
            "APIOME_SCHEMA_SUITE_RUN_KEEP_MIN",
            "schema_suite_run_keep_min",
        ),
    )
    schema_suite_run_max_per_suite: int = Field(
        default=200,
        validation_alias=AliasChoices(
            "APIOME_SCHEMA_SUITE_RUN_MAX_PER_SUITE",
            "schema_suite_run_max_per_suite",
        ),
    )

    # Global auto-refresh kill switch (RAR-3.3, #3524). When False, the refresh
    # sweep halts entirely (no repository is auto-refreshed) regardless of per-repo
    # auto_refresh_enabled. Intended for incident response. Manual "Refresh Now"
    # (RAR-5.2) is unaffected. Per-repo opt-out is the auto_refresh_enabled column.
    refresh_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "APIOME_REFRESH_ENABLED",
            "refresh_enabled",
        ),
    )

    # Repository webhook ingestion (REPO-4.3, #2781). Provider push/PR deliveries make a
    # repository due for the RAR-3.2 sweep immediately instead of at the end of its cadence.
    #
    # repository_webhook_enabled       Kill switch for the ingestion endpoint. When False a
    #                                  delivery is accepted (so the provider stops retrying),
    #                                  recorded in the ledger, and dispatches nothing.
    # repository_webhook_pr_preview_enabled
    #                                  Deployment-wide gate on the pull-request preview scan.
    #                                  Overrides the per-subscription pr_preview_enabled flag;
    #                                  either being False disables PR scans.
    # repository_webhook_base_url      Public base URL deliveries arrive at, e.g.
    #                                  https://api.apiome.dev. Required to auto-create a
    #                                  provider hook at registration time; unset leaves every
    #                                  subscription in the `local` state, which honours signed
    #                                  deliveries but has no hook pointing at it.
    repository_webhook_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_WEBHOOK_ENABLED",
            "repository_webhook_enabled",
        ),
    )
    repository_webhook_pr_preview_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_WEBHOOK_PR_PREVIEW",
            "repository_webhook_pr_preview_enabled",
        ),
    )
    repository_webhook_base_url: str = Field(
        default="",
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_WEBHOOK_BASE_URL",
            "repository_webhook_base_url",
        ),
    )

    # Provider check publishing (GNC-2.2, #4738). A normalized check verdict about a bound
    # draft's commit, put back on the provider through the status adapter.
    #
    # provider_checks_enabled          Kill switch for the publish half. When False a verdict is
    #                                  still recorded and every attempt is still ledgered — as
    #                                  `suppressed` — but nothing is sent to any provider. The
    #                                  recording half is never gated: a check that was not
    #                                  published is evidence; a check that was never recorded is
    #                                  nothing.
    # provider_checks_webhook_seed_enabled
    #                                  Whether a provider delivery that moves a bound ref seeds a
    #                                  `pending` check on the new commit. Separate from the switch
    #                                  above so a deployment can publish checks it is asked for
    #                                  without announcing one on every push.
    # provider_checks_details_base_url The base the default details link is built from, e.g.
    #                                  https://app.apiome.dev. Unset leaves a seeded check with no
    #                                  link rather than a broken one.
    provider_checks_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "APIOME_PROVIDER_CHECKS_ENABLED",
            "provider_checks_enabled",
        ),
    )
    provider_checks_webhook_seed_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "APIOME_PROVIDER_CHECKS_WEBHOOK_SEED",
            "provider_checks_webhook_seed_enabled",
        ),
    )
    provider_checks_details_base_url: str = Field(
        default="",
        validation_alias=AliasChoices(
            "APIOME_PROVIDER_CHECKS_DETAILS_BASE_URL",
            "provider_checks_details_base_url",
        ),
    )

    # Webhook signing-secret rotation (REPO-4.7, #2785). A rotation mints a new secret and
    # keeps the outgoing one verifying for a grace window, so deliveries already in flight —
    # and deliveries a provider keeps signing until its hook is updated — do not start
    # failing the moment an operator clicks "rotate".
    #
    # repository_webhook_secret_grace_seconds
    #                                  Default grace window, 24h per the ticket. A caller may
    #                                  ask for a different one per rotation; the request is
    #                                  clamped to [min, max] below rather than rejected, since
    #                                  a rotation refused on a validation technicality is a
    #                                  rotation that does not happen.
    # repository_webhook_secret_min_grace_seconds
    #                                  Floor. Zero would make rotation a hard cutover with no
    #                                  window at all, which is the failure mode this feature
    #                                  exists to remove; five minutes is the smallest window
    #                                  that still covers deliveries in flight.
    # repository_webhook_secret_max_grace_seconds
    #                                  Ceiling. A retired secret that verifies for a month is
    #                                  the audit finding the ticket opens with, so the window
    #                                  a tenant can ask for is bounded by the deployment.
    repository_webhook_secret_grace_seconds: int = Field(
        default=86400,
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_WEBHOOK_SECRET_GRACE_SECONDS",
            "repository_webhook_secret_grace_seconds",
        ),
    )
    repository_webhook_secret_min_grace_seconds: int = Field(
        default=300,
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_WEBHOOK_SECRET_MIN_GRACE_SECONDS",
            "repository_webhook_secret_min_grace_seconds",
        ),
    )
    repository_webhook_secret_max_grace_seconds: int = Field(
        default=604800,
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_WEBHOOK_SECRET_MAX_GRACE_SECONDS",
            "repository_webhook_secret_max_grace_seconds",
        ),
    )

    # Webhook source-IP allowlist (REPO-7.6, #2804). The ingestion endpoint has no bearer
    # token, so without a network filter every unsigned POST on the internet buys a
    # subscription lookup and an HMAC comparison. These settings gate the filter that runs
    # *before* verification.
    #
    # repository_webhook_ip_allowlist_enabled
    #                                  Master switch, default OFF. Enforcement that turned
    #                                  itself on during an upgrade would silently 403 every
    #                                  existing deployment's deliveries, and providers retrying
    #                                  into a 403 is one of the quietest failures there is.
    #                                  Turn it on once the provider ranges have refreshed at
    #                                  least once (visible in the admin panel).
    # repository_webhook_ip_allowlist_strict
    #                                  What to do when a provider has *no* cached ranges — a
    #                                  fresh deployment, or an upstream endpoint that has never
    #                                  answered. Default False allows the delivery and logs a
    #                                  warning; True fails closed, for deployments that would
    #                                  rather take the outage than the exposure.
    # repository_webhook_trusted_proxy_hops
    #                                  How many reverse proxies the deployment operates in
    #                                  front of this service. 0 (default) trusts nothing but
    #                                  the socket peer and ignores X-Forwarded-For entirely,
    #                                  because an unverified header would let a caller name its
    #                                  own source address. N > 0 reads the Nth entry from the
    #                                  right of the header; a shorter header means the request
    #                                  did not traverse the chain we believe in, and is refused.
    # repository_webhook_ip_refresh_interval_seconds
    #                                  Cadence of the provider range refresh (daily per the
    #                                  ticket). Measured from the last *success*, so a failing
    #                                  provider endpoint is retried on the next sweep tick.
    # repository_webhook_ip_cache_seconds
    #                                  Process-local TTL on the cached ranges. The guard runs
    #                                  on an unauthenticated route, so without it a flood of
    #                                  blocked deliveries is a flood of queries. Ranges move
    #                                  daily; a minute of staleness costs nothing.
    # repository_webhook_ip_ranges_{github,gitlab,bitbucket}
    #                                  Comma-separated CIDRs merged into each provider's cache
    #                                  on every refresh. GitLab.com publishes no
    #                                  machine-readable range list, so its entry is the only
    #                                  source for that provider; the other two exist for
    #                                  self-hosted instances no public endpoint knows about.
    repository_webhook_ip_allowlist_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_WEBHOOK_IP_ALLOWLIST",
            "repository_webhook_ip_allowlist_enabled",
        ),
    )
    repository_webhook_ip_allowlist_strict: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_WEBHOOK_IP_ALLOWLIST_STRICT",
            "repository_webhook_ip_allowlist_strict",
        ),
    )
    repository_webhook_trusted_proxy_hops: int = Field(
        default=0,
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_WEBHOOK_TRUSTED_PROXY_HOPS",
            "repository_webhook_trusted_proxy_hops",
        ),
    )
    # SCP-6 (#8041): Contract Agreements, the one server switch. Off by default: the agreement
    # routes are not mounted (every /v1/tenants/{t}/agreements… path answers 404 and the OpenAPI
    # document leaves them out), the agreement lifecycle sweep is not scheduled, the agreement
    # e-mails are not queued (one already queued ends cancelled, with a reason) and new roles are
    # not given the agreements permission. Stored agreements, their tables and existing grants are
    # kept as they are. Set FEATURE_AGREEMENTS=true to serve the feature (see
    # app.agreements_feature).
    feature_agreements: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "FEATURE_AGREEMENTS",
            "APIOME_FEATURE_AGREEMENTS",
            "feature_agreements",
        ),
    )
    # CAG-1.5 (#6979): the address recorded with an agreement signature. apiome-ui (the BFF) calls
    # this service on the signer's behalf and names the signer's address as the last
    # X-Forwarded-For entry, so the default 1 reads that entry. Raise it by one for each reverse
    # proxy the deployment runs between apiome-ui and apiome-rest; 0 records the socket peer and
    # ignores the header. A request that carries fewer entries than this is recorded with its
    # socket peer. The address is evidence kept with the signature, never an access check.
    agreement_signature_trusted_proxy_hops: int = Field(
        default=1,
        validation_alias=AliasChoices(
            "APIOME_AGREEMENT_SIGNATURE_TRUSTED_PROXY_HOPS",
            "agreement_signature_trusted_proxy_hops",
        ),
    )
    # CAG-1.6 (#6980): how often the agreement lifecycle engine runs a pass (expiration, compliance,
    # renewal notices). Hourly by default; 0 or less turns the engine off on this instance. The first
    # pass runs a minute after startup (or after one interval, when that is shorter).
    agreement_lifecycle_interval_seconds: int = Field(
        default=3600,
        validation_alias=AliasChoices(
            "APIOME_AGREEMENT_LIFECYCLE_INTERVAL_SECONDS",
            "agreement_lifecycle_interval_seconds",
        ),
    )
    repository_webhook_ip_refresh_interval_seconds: int = Field(
        default=86400,
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_WEBHOOK_IP_REFRESH_INTERVAL_SECONDS",
            "repository_webhook_ip_refresh_interval_seconds",
        ),
    )
    repository_webhook_ip_cache_seconds: int = Field(
        default=60,
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_WEBHOOK_IP_CACHE_SECONDS",
            "repository_webhook_ip_cache_seconds",
        ),
    )
    repository_webhook_ip_ranges_github: str = Field(
        default="",
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_WEBHOOK_IP_RANGES_GITHUB",
            "repository_webhook_ip_ranges_github",
        ),
    )
    repository_webhook_ip_ranges_gitlab: str = Field(
        default="",
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_WEBHOOK_IP_RANGES_GITLAB",
            "repository_webhook_ip_ranges_gitlab",
        ),
    )
    repository_webhook_ip_ranges_bitbucket: str = Field(
        default="",
        validation_alias=AliasChoices(
            "APIOME_REPOSITORY_WEBHOOK_IP_RANGES_BITBUCKET",
            "repository_webhook_ip_ranges_bitbucket",
        ),
    )

    # MCP catalog periodic re-discovery sweep (V2-MCP-19.1 / MCAT-5.1, #3673). A background
    # async loop re-handshakes enabled endpoints whose discovery cadence has elapsed, mirroring
    # the repository auto-refresh sweep above.
    #
    # mcp_discovery_enabled              Global kill switch. When False the sweep halts entirely
    #                                    (no endpoint is auto-discovered) regardless of per-endpoint
    #                                    `enabled`. Intended for incident response. Manual discovery
    #                                    (POST .../discover) is unaffected.
    # mcp_discovery_default_cadence_seconds  Cadence applied to an endpoint that has no explicit
    #                                    `discovery_cadence_seconds` override. Defaults to ~hourly,
    #                                    the registry-recommended aggregator cadence
    #                                    (https://modelcontextprotocol.io/registry/about).
    # mcp_discovery_min_interval_seconds The sweep's tick floor: how often the loop wakes to look
    #                                    for due endpoints. The per-endpoint cadence (not this floor)
    #                                    decides which endpoints are actually due each tick, so a
    #                                    small floor never re-discovers an endpoint faster than its
    #                                    own cadence allows.
    # mcp_discovery_max_concurrency      Per-tick concurrency cap (MCAT-5.2): the most discovery runs
    #                                    the sweep drives at once. The remaining due endpoints wait on
    #                                    a semaphore so a large backlog never floods the event loop,
    #                                    the network, or the DB with simultaneous handshakes.
    # mcp_discovery_endpoint_timeout_seconds  Per-endpoint wall-clock ceiling (MCAT-5.2) for one
    #                                    sweep discovery run end-to-end (handshake + pagination +
    #                                    persist). A run that exceeds it is cancelled and recorded as a
    #                                    `budget_exceeded` failure so a single slow/hung endpoint can
    #                                    never pin a sweep slot indefinitely. Keep it above the
    #                                    discovery client's own network budget (~120s) so the timeout
    #                                    is a backstop, not the primary bound.
    mcp_discovery_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "APIOME_MCP_DISCOVERY_ENABLED",
            "mcp_discovery_enabled",
        ),
    )
    mcp_discovery_default_cadence_seconds: int = Field(
        default=3600,
        validation_alias=AliasChoices(
            "APIOME_MCP_DISCOVERY_DEFAULT_CADENCE",
            "mcp_discovery_default_cadence_seconds",
        ),
    )
    mcp_discovery_min_interval_seconds: int = Field(
        default=60,
        validation_alias=AliasChoices(
            "APIOME_MCP_DISCOVERY_MIN_INTERVAL",
            "mcp_discovery_min_interval_seconds",
        ),
    )
    mcp_discovery_max_concurrency: int = Field(
        default=4,
        validation_alias=AliasChoices(
            "APIOME_MCP_DISCOVERY_MAX_CONCURRENCY",
            "mcp_discovery_max_concurrency",
        ),
    )
    mcp_discovery_endpoint_timeout_seconds: int = Field(
        default=150,
        validation_alias=AliasChoices(
            "APIOME_MCP_DISCOVERY_ENDPOINT_TIMEOUT",
            "mcp_discovery_endpoint_timeout_seconds",
        ),
    )

    # MCP endpoint health / uptime monitoring (V2-MCP-27.3 / MCAT-13.3, #3713). A background loop
    # probes each enabled, network-reachable endpoint with the MCP `initialize` handshake only (no
    # capability listing) and records up/down + latency per probe; the uptime summary and the health
    # badge read that history.
    #
    # mcp_health_enabled                 Kill switch. When False no endpoint is probed (history and
    #                                    badges keep showing what was recorded, ageing to `unknown`).
    # mcp_health_cadence_seconds         How often each endpoint is probed.
    # mcp_health_min_interval_seconds    The loop's tick floor: how often it wakes to look for due
    #                                    endpoints. The cadence decides which are actually probed.
    # mcp_health_max_concurrency         The most probes in flight at once.
    # mcp_health_timeout_seconds         Wall-clock ceiling for one probe; an overrun is a `down`
    #                                    probe with the `timeout` code.
    # mcp_health_max_per_tick            The most endpoints one tick probes (least recently probed
    #                                    first), so a large catalog drains over several ticks.
    mcp_health_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("APIOME_MCP_HEALTH_ENABLED", "mcp_health_enabled"),
    )
    mcp_health_cadence_seconds: int = Field(
        default=300,
        validation_alias=AliasChoices("APIOME_MCP_HEALTH_CADENCE", "mcp_health_cadence_seconds"),
    )
    mcp_health_min_interval_seconds: int = Field(
        default=60,
        validation_alias=AliasChoices(
            "APIOME_MCP_HEALTH_MIN_INTERVAL", "mcp_health_min_interval_seconds"
        ),
    )
    mcp_health_max_concurrency: int = Field(
        default=4,
        validation_alias=AliasChoices(
            "APIOME_MCP_HEALTH_MAX_CONCURRENCY", "mcp_health_max_concurrency"
        ),
    )
    mcp_health_timeout_seconds: int = Field(
        default=10,
        validation_alias=AliasChoices("APIOME_MCP_HEALTH_TIMEOUT", "mcp_health_timeout_seconds"),
    )
    mcp_health_max_per_tick: int = Field(
        default=200,
        validation_alias=AliasChoices("APIOME_MCP_HEALTH_MAX_PER_TICK", "mcp_health_max_per_tick"),
    )

    # Sweep batches, delivery workers and operational retention (DBP-1.18, #7201). Every sweep's
    # due-selection is an index range scan that returns at most one batch; what is still due waits
    # for the next tick, most overdue first.
    #
    # mcp_discovery_max_per_tick         The most endpoints one discovery tick selects.
    # mcp_digest_max_per_tick            The most tenants one digest tick selects.
    # refresh_max_per_tick               The most repositories one auto-refresh tick selects.
    # refresh_sweep_concurrency          Repositories refreshed at once (different tenants; one
    #                                    tenant's repositories run one after another so its polling
    #                                    quota stays exact).
    # webhook_delivery_workers           Webhook POSTs in flight at once (push and export queues).
    #                                    Each worker borrows a database connection only while it
    #                                    records an attempt; keep it well below db_pool_max_in_use.
    # webhook_delivery_per_tenant        The most of those one tenant may hold, so a slow receiver
    #                                    never takes every worker.
    # webhook_delivery_batch_size        Deliveries claimed per statement.
    # webhook_delivery_tick_seconds      How long one tick keeps claiming; it then lets the attempts
    #                                    in flight finish and sleeps. A tick drains the due queue
    #                                    before that whenever it can.
    # webhook_delivery_timeout_seconds   Total time one attempt may take, reading the answer
    #                                    included; at most 16 KiB of the answer is read (#7544).
    # webhook_delivery_join_timeout_seconds  How long a tick waits, after it stops claiming, for the
    #                                    attempts in flight. A stuck attempt is then abandoned; its
    #                                    delivery is taken back when its lease runs out (#7544).
    # webhook_delivery_lease_seconds     How long a claimed delivery may stay in flight before it is
    #                                    presumed lost (restart, crash) and queued again, counting
    #                                    the lost attempt (#7537). Never shorter than one tick, its
    #                                    join timeout and two attempt timeouts together.
    # mcp_discovery_job_retention_days   Finished discovery jobs older than this are deleted.
    #                                    0 or below keeps them forever.
    # mcp_discovery_job_keep_per_endpoint  Each endpoint's newest finished jobs kept regardless of age.
    # slate_retention_batch_size         Rows deleted per statement when Slate request data passes
    #                                    its retain_until.
    mcp_discovery_max_per_tick: int = Field(
        default=500,
        validation_alias=AliasChoices(
            "APIOME_MCP_DISCOVERY_MAX_PER_TICK", "mcp_discovery_max_per_tick"
        ),
    )
    mcp_digest_max_per_tick: int = Field(
        default=200,
        validation_alias=AliasChoices("APIOME_MCP_DIGEST_MAX_PER_TICK", "mcp_digest_max_per_tick"),
    )
    refresh_max_per_tick: int = Field(
        default=200,
        validation_alias=AliasChoices("APIOME_REFRESH_MAX_PER_TICK", "refresh_max_per_tick"),
    )
    refresh_sweep_concurrency: int = Field(
        default=4,
        validation_alias=AliasChoices(
            "APIOME_REFRESH_SWEEP_CONCURRENCY", "refresh_sweep_concurrency"
        ),
    )
    webhook_delivery_workers: int = Field(
        default=8,
        validation_alias=AliasChoices("APIOME_WEBHOOK_DELIVERY_WORKERS", "webhook_delivery_workers"),
    )
    webhook_delivery_per_tenant: int = Field(
        default=2,
        validation_alias=AliasChoices(
            "APIOME_WEBHOOK_DELIVERY_PER_TENANT", "webhook_delivery_per_tenant"
        ),
    )
    webhook_delivery_batch_size: int = Field(
        default=50,
        validation_alias=AliasChoices(
            "APIOME_WEBHOOK_DELIVERY_BATCH_SIZE", "webhook_delivery_batch_size"
        ),
    )
    webhook_delivery_tick_seconds: int = Field(
        default=60,
        validation_alias=AliasChoices(
            "APIOME_WEBHOOK_DELIVERY_TICK_SECONDS", "webhook_delivery_tick_seconds"
        ),
    )
    webhook_delivery_timeout_seconds: int = Field(
        default=30,
        validation_alias=AliasChoices(
            "APIOME_WEBHOOK_DELIVERY_TIMEOUT_SECONDS", "webhook_delivery_timeout_seconds"
        ),
    )
    webhook_delivery_join_timeout_seconds: int = Field(
        default=60,
        validation_alias=AliasChoices(
            "APIOME_WEBHOOK_DELIVERY_JOIN_TIMEOUT_SECONDS", "webhook_delivery_join_timeout_seconds"
        ),
    )
    webhook_delivery_lease_seconds: int = Field(
        default=600,
        validation_alias=AliasChoices(
            "APIOME_WEBHOOK_DELIVERY_LEASE_SECONDS", "webhook_delivery_lease_seconds"
        ),
    )
    mcp_discovery_job_retention_days: int = Field(
        default=30,
        validation_alias=AliasChoices(
            "APIOME_MCP_DISCOVERY_JOB_RETENTION_DAYS", "mcp_discovery_job_retention_days"
        ),
    )
    mcp_discovery_job_keep_per_endpoint: int = Field(
        default=20,
        validation_alias=AliasChoices(
            "APIOME_MCP_DISCOVERY_JOB_KEEP_PER_ENDPOINT", "mcp_discovery_job_keep_per_endpoint"
        ),
    )
    slate_retention_batch_size: int = Field(
        default=5000,
        validation_alias=AliasChoices(
            "APIOME_SLATE_RETENTION_BATCH_SIZE", "slate_retention_batch_size"
        ),
    )

    # MCP registry sync cadence (V2-MCP-26.3, #3709). How often the connector sweep re-syncs an
    # `mcp-registry` connector that has no cadence of its own (`refresh_interval_seconds`). Hourly by
    # default — the aggregator cadence the registry recommends — rather than the five-minute default
    # of the other connector kinds. The refresh floor (APIOME_REFRESH_MIN_INTERVAL) still applies.
    mcp_registry_sync_interval_seconds: int = Field(
        default=3600,
        ge=60,
        validation_alias=AliasChoices(
            "APIOME_MCP_REGISTRY_SYNC_INTERVAL",
            "mcp_registry_sync_interval_seconds",
        ),
    )

    # Federated catalog search (V2-MCP-26.4, #3710). `GET /v1/mcp/{tenant}/search?include_registry=true`
    # also searches this MCP registry (its `/v0.1/servers?search=` listing) and blends the matches
    # after the caller's own hits. Blank disables federation (the search answers with
    # `registry_error`). The timeout bounds the registry call so a slow registry never stalls the
    # local search, whose hits are returned either way.
    mcp_registry_search_url: str = Field(
        default="https://registry.modelcontextprotocol.io",
        validation_alias=AliasChoices(
            "APIOME_MCP_REGISTRY_SEARCH_URL",
            "mcp_registry_search_url",
        ),
    )
    mcp_registry_search_timeout_seconds: float = Field(
        default=5.0,
        gt=0,
        le=60,
        validation_alias=AliasChoices(
            "APIOME_MCP_REGISTRY_SEARCH_TIMEOUT",
            "mcp_registry_search_timeout_seconds",
        ),
    )

    # Polyglot toolchain runner (MFI-5.1, #3750). The shared service that runs external
    # parser/linter/diff CLIs (buf, tsp, smithy, …) in a constrained subprocess.
    # toolchain_max_concurrency   Global cap on simultaneously-running tool subprocesses, so a
    #                             burst of imports cannot fork-bomb the host. Excess calls queue.
    # toolchain_default_timeout_seconds  Per-call wall-clock ceiling when a caller passes none; the
    #                             process is killed and a structured timeout error is raised.
    toolchain_max_concurrency: int = Field(
        default=4,
        validation_alias=AliasChoices(
            "APIOME_TOOLCHAIN_MAX_CONCURRENCY",
            "toolchain_max_concurrency",
        ),
    )
    toolchain_default_timeout_seconds: float = Field(
        default=30.0,
        validation_alias=AliasChoices(
            "APIOME_TOOLCHAIN_DEFAULT_TIMEOUT",
            "toolchain_default_timeout_seconds",
        ),
    )

    # Toolchain sandbox security & resource limits (MFI-5.3, #3752). Third-party CLIs run on
    # user-supplied input (a security surface: SSRF, code exec, zip bombs), so every tool
    # subprocess is constrained. These tune the constraints; see app.toolchain_sandbox.
    #
    # toolchain_no_network            Isolate the child in a fresh network namespace so it cannot
    #                                 reach any network (the no-network default). A tool that needs
    #                                 live discovery opts out per-call; its fetches must then go
    #                                 through the SSRF guard (#3612).
    # toolchain_network_enforcement   How hard to insist on isolation: "best_effort" (isolate when
    #                                 the kernel allows it, else log + continue) or "strict" (refuse
    #                                 to run the tool if the network cannot be isolated — fail closed).
    # toolchain_max_input_bytes       Reject a stdin payload larger than this *before* spawning.
    # toolchain_max_output_bytes      Kill the tool if its combined stdout+stderr exceeds this
    #                                 (a zip-bomb / runaway-output guard) and raise.
    # toolchain_file_size_bytes       RLIMIT_FSIZE: max size of any single file the tool writes.
    # toolchain_open_files            RLIMIT_NOFILE: max open file descriptors.
    # toolchain_cpu_seconds           RLIMIT_CPU (CPU-seconds, not wall-clock). None → rely on the
    #                                 per-call wall-clock timeout as the time bound.
    # toolchain_memory_bytes          RLIMIT_AS (address space). None by default: an address-space
    #                                 cap can break JVM tools (smithy/amf reserve large virtual
    #                                 space), so memory limiting is opt-in.
    # toolchain_max_processes         RLIMIT_NPROC fork-bomb guard. None by default: NPROC is
    #                                 per-UID, so a low value can disturb co-tenant processes; opt
    #                                 in where the runtime is isolated.
    toolchain_no_network: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "APIOME_TOOLCHAIN_NO_NETWORK",
            "toolchain_no_network",
        ),
    )
    toolchain_network_enforcement: str = Field(
        default="best_effort",
        validation_alias=AliasChoices(
            "APIOME_TOOLCHAIN_NETWORK_ENFORCEMENT",
            "toolchain_network_enforcement",
        ),
    )
    toolchain_max_input_bytes: int = Field(
        default=33_554_432,  # 32 MiB
        validation_alias=AliasChoices(
            "APIOME_TOOLCHAIN_MAX_INPUT_BYTES",
            "toolchain_max_input_bytes",
        ),
    )
    toolchain_max_output_bytes: int = Field(
        default=67_108_864,  # 64 MiB
        validation_alias=AliasChoices(
            "APIOME_TOOLCHAIN_MAX_OUTPUT_BYTES",
            "toolchain_max_output_bytes",
        ),
    )
    toolchain_file_size_bytes: int = Field(
        default=536_870_912,  # 512 MiB
        validation_alias=AliasChoices(
            "APIOME_TOOLCHAIN_FILE_SIZE_BYTES",
            "toolchain_file_size_bytes",
        ),
    )
    toolchain_open_files: int = Field(
        default=1024,
        validation_alias=AliasChoices(
            "APIOME_TOOLCHAIN_OPEN_FILES",
            "toolchain_open_files",
        ),
    )
    toolchain_cpu_seconds: Optional[float] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_TOOLCHAIN_CPU_SECONDS",
            "toolchain_cpu_seconds",
        ),
    )
    toolchain_memory_bytes: Optional[int] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_TOOLCHAIN_MEMORY_BYTES",
            "toolchain_memory_bytes",
        ),
    )
    toolchain_max_processes: Optional[int] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_TOOLCHAIN_MAX_PROCESSES",
            "toolchain_max_processes",
        ),
    )
    # Archive upload intake (MFI-29.1, #4388). Applied while unpacking .zip / .tar.gz uploads
    # before any adapter parse runs — aligned with toolchain input caps where sensible.
    archive_max_entries: int = Field(
        default=500,
        validation_alias=AliasChoices(
            "APIOME_ARCHIVE_MAX_ENTRIES",
            "archive_max_entries",
        ),
    )
    archive_max_total_bytes: int = Field(
        default=33_554_432,  # 32 MiB uncompressed total
        validation_alias=AliasChoices(
            "APIOME_ARCHIVE_MAX_TOTAL_BYTES",
            "archive_max_total_bytes",
        ),
    )
    archive_max_file_bytes: int = Field(
        default=8_388_608,  # 8 MiB per member
        validation_alias=AliasChoices(
            "APIOME_ARCHIVE_MAX_FILE_BYTES",
            "archive_max_file_bytes",
        ),
    )
    archive_max_depth: int = Field(
        default=32,
        validation_alias=AliasChoices(
            "APIOME_ARCHIVE_MAX_DEPTH",
            "archive_max_depth",
        ),
    )
    # IXH-6.5 (#5124): optional force of the intake GuardProfile tier. When unset,
    # resolution falls through license-plan hint → default. Values: default | elevated.
    intake_guard_profile: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_GUARD_PROFILE",
            "intake_guard_profile",
        ),
    )
    # Soft hint for GuardProfile resolution (paid-looking plans → elevated). Not a
    # license-enforcement control — only selects resource ceilings.
    license_plan_hint: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(
            "APIOME_LICENSE_PLAN_HINT",
            "license_plan_hint",
        ),
    )
    # Bulk import of independent specs (MFI-29.5, #4392). Ceiling on how many separate
    # import jobs one archive/repository payload may start. A payload holding more
    # reports the overflow (truncated + skipped rows) instead of importing a prefix.
    bulk_import_max_items: int = Field(
        default=50,
        validation_alias=AliasChoices(
            "APIOME_BULK_IMPORT_MAX_ITEMS",
            "bulk_import_max_items",
        ),
    )
    # Archive compression-ratio ceiling (uncompressed total / compressed size).
    archive_max_compression_ratio: float = Field(
        default=100.0,
        validation_alias=AliasChoices(
            "APIOME_ARCHIVE_MAX_COMPRESSION_RATIO",
            "archive_max_compression_ratio",
        ),
    )

    # MCP discovery failure handling, backoff & quarantine (V2-MCP-19.3 / MCAT-5.3, #3675). A
    # flaky/dead endpoint must not wedge the sweep or spam failures: each failed discovery defers
    # the endpoint by an exponential backoff, and after enough consecutive failures it is
    # quarantined (auto-excluded from the sweep) until it recovers.
    #
    # mcp_discovery_quarantine_threshold  Consecutive failures after which an endpoint is
    #                                    quarantined and an event emitted. <= 0 disables quarantine
    #                                    (endpoints keep backing off but are never auto-disabled).
    # mcp_discovery_backoff_base_seconds The first-failure backoff delay and the exponential's unit:
    #                                    the Nth consecutive failure defers by base * 2**(N-1).
    # mcp_discovery_backoff_max_seconds  Ceiling on the exponential backoff so a long-dead endpoint
    #                                    is still re-checked periodically (and can recover). A
    #                                    server-supplied 429 Retry-After is honoured as a floor and
    #                                    may exceed this ceiling.
    mcp_discovery_quarantine_threshold: int = Field(
        default=5,
        validation_alias=AliasChoices(
            "APIOME_MCP_DISCOVERY_QUARANTINE_THRESHOLD",
            "mcp_discovery_quarantine_threshold",
        ),
    )
    mcp_discovery_backoff_base_seconds: int = Field(
        default=60,
        validation_alias=AliasChoices(
            "APIOME_MCP_DISCOVERY_BACKOFF_BASE",
            "mcp_discovery_backoff_base_seconds",
        ),
    )
    mcp_discovery_backoff_max_seconds: int = Field(
        default=21600,  # 6 hours
        validation_alias=AliasChoices(
            "APIOME_MCP_DISCOVERY_BACKOFF_MAX",
            "mcp_discovery_backoff_max_seconds",
        ),
    )

    # Catalog item refresh (MFI-31.1, #4398). A background async loop (app.catalog_refresh_sweep)
    # re-discovers the live source of every catalog item whose cadence (hourly/daily/weekly) has
    # elapsed, and records the outcome on apiome.catalog_item_refresh.
    # catalog_refresh_enabled             Global kill switch: False halts every scheduled and
    #                                     manual check (the tenant switch is
    #                                     tenants.catalog_refresh_enabled).
    # catalog_refresh_tick_seconds        How often the sweep looks for due items; 0 disables the
    #                                     loop entirely.
    # catalog_refresh_max_concurrency     Global cap on checks running at once in one tick.
    # catalog_refresh_host_delay_seconds  Politeness: the minimum gap between two checks against
    #                                     the same host, so items sharing a server are spaced out.
    # catalog_refresh_timeout_seconds     Wall-clock ceiling on one check; an overrun is a failure.
    # catalog_refresh_backoff_base_seconds / _max_seconds
    #                                     Exponential backoff after a failed check: the Nth
    #                                     consecutive failure defers the item by
    #                                     base * 2**(N-1), capped at the max.
    catalog_refresh_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "APIOME_CATALOG_REFRESH_ENABLED",
            "catalog_refresh_enabled",
        ),
    )
    catalog_refresh_tick_seconds: int = Field(
        default=300,
        validation_alias=AliasChoices(
            "APIOME_CATALOG_REFRESH_TICK",
            "catalog_refresh_tick_seconds",
        ),
    )
    catalog_refresh_max_concurrency: int = Field(
        default=4,
        validation_alias=AliasChoices(
            "APIOME_CATALOG_REFRESH_MAX_CONCURRENCY",
            "catalog_refresh_max_concurrency",
        ),
    )
    catalog_refresh_host_delay_seconds: float = Field(
        default=2.0,
        validation_alias=AliasChoices(
            "APIOME_CATALOG_REFRESH_HOST_DELAY",
            "catalog_refresh_host_delay_seconds",
        ),
    )
    catalog_refresh_timeout_seconds: int = Field(
        default=60,
        validation_alias=AliasChoices(
            "APIOME_CATALOG_REFRESH_TIMEOUT",
            "catalog_refresh_timeout_seconds",
        ),
    )
    catalog_refresh_backoff_base_seconds: int = Field(
        default=300,
        validation_alias=AliasChoices(
            "APIOME_CATALOG_REFRESH_BACKOFF_BASE",
            "catalog_refresh_backoff_base_seconds",
        ),
    )
    catalog_refresh_backoff_max_seconds: int = Field(
        default=86400,  # 1 day
        validation_alias=AliasChoices(
            "APIOME_CATALOG_REFRESH_BACKOFF_MAX",
            "catalog_refresh_backoff_max_seconds",
        ),
    )

    # Scheduled catalog digest reports (V2-MCP-33.5 / MCAT-19.5, #4654). A background async loop
    # (app.mcp_catalog_digest_sweep) compiles a periodic per-tenant digest — new endpoints, grade
    # movements, breaking changes, discovery-health problems — over the window since the tenant's
    # last digest and delivers it over the tenant's push-webhook subscriptions. The feature is
    # opt-in per tenant (apiome.mcp_catalog_digest_configs.enabled); these settings govern the loop.
    #
    # mcp_digest_enabled               Global kill switch. When False the sweep halts entirely for a
    #                                  tick (no selection, no compile, no delivery), for incident
    #                                  response — independent of per-tenant opt-in.
    # mcp_digest_default_cadence_seconds  Cadence applied to a tenant whose config has no explicit
    #                                  cadence_seconds override. Defaults to weekly.
    # mcp_digest_min_interval_seconds  The sweep's tick floor: how often the loop wakes to look for
    #                                  due tenants. Cheap; the per-tenant cadence gates actual sends.
    mcp_digest_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "APIOME_MCP_DIGEST_ENABLED",
            "mcp_digest_enabled",
        ),
    )
    mcp_digest_default_cadence_seconds: int = Field(
        default=604800,  # 7 days
        validation_alias=AliasChoices(
            "APIOME_MCP_DIGEST_DEFAULT_CADENCE",
            "mcp_digest_default_cadence_seconds",
        ),
    )
    mcp_digest_min_interval_seconds: int = Field(
        default=300,
        validation_alias=AliasChoices(
            "APIOME_MCP_DIGEST_MIN_INTERVAL",
            "mcp_digest_min_interval_seconds",
        ),
    )

    # Scheduled provider verification & drift alerts (CTG-4.4, #4501). A background async loop
    # (app.verification_schedule_sweep) executes each due tenant schedule's CTG-4.3 provider
    # verification against a registered deployment, records the tick, and — on new drift — fans an
    # alert out over the tenant's push-webhook subscriptions. The feature is opt-in per schedule
    # (a tenant with no schedules costs one empty query per tick); these settings govern the loop.
    #
    # verification_schedule_enabled     Global kill switch. When False the sweep halts entirely for
    #                                   a tick (no selection, no run, no alert), for incident
    #                                   response — independent of per-schedule enablement.
    # verification_schedule_interval_seconds  The sweep's tick floor: how often the loop wakes to
    #                                   look for due schedules. Cheap; each schedule's own cadence
    #                                   (minimum 5 minutes) gates actual runs.
    # verification_schedule_batch_size  Max schedules executed per tick. Unlike the other sweeps
    #                                   this one sends real HTTP requests to live deployments, so
    #                                   the batch is bounded rather than "everything that is due";
    #                                   the remainder stays due and is picked up next tick.
    verification_schedule_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "APIOME_VERIFICATION_SCHEDULE_ENABLED",
            "verification_schedule_enabled",
        ),
    )
    verification_schedule_interval_seconds: int = Field(
        default=60,
        validation_alias=AliasChoices(
            "APIOME_VERIFICATION_SCHEDULE_INTERVAL",
            "verification_schedule_interval_seconds",
        ),
    )
    verification_schedule_batch_size: int = Field(
        default=5,
        validation_alias=AliasChoices(
            "APIOME_VERIFICATION_SCHEDULE_BATCH_SIZE",
            "verification_schedule_batch_size",
        ),
    )

    # Stale-pact remediation and Pact verification scheduling (PFX-6.2, #6954). A background async
    # loop (app.pact_remediation_sweep) walks every provider with a pact: records each pair's stale
    # state (firing contract_became_stale / contract_no_longer_stale), opens, closes and escalates
    # re-publish requests, and runs the scheduled hosted verifications that are due on each pair's
    # cadence. Cadence, stale threshold and concurrency are per-workspace settings
    # (/v1/tenants/{t}/pact-verification-settings); these settings govern the loop.
    #
    # pact_remediation_enabled           Global kill switch; False halts the whole tick.
    # pact_remediation_interval_seconds  How often the loop wakes.
    # pact_remediation_max_providers     The most providers one tick walks (the rest wait a tick).
    # pact_schedule_batch_size           The most scheduled verifications one tick runs; they send
    #                                    real requests to verification targets, so the batch is
    #                                    bounded and the rest stay due.
    pact_remediation_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("APIOME_PACT_REMEDIATION_ENABLED", "pact_remediation_enabled"),
    )
    pact_remediation_interval_seconds: int = Field(
        default=300,
        validation_alias=AliasChoices("APIOME_PACT_REMEDIATION_INTERVAL", "pact_remediation_interval_seconds"),
    )
    pact_remediation_max_providers: int = Field(
        default=2000,
        validation_alias=AliasChoices("APIOME_PACT_REMEDIATION_MAX_PROVIDERS", "pact_remediation_max_providers"),
    )
    pact_schedule_batch_size: int = Field(
        default=5,
        validation_alias=AliasChoices("APIOME_PACT_SCHEDULE_BATCH_SIZE", "pact_schedule_batch_size"),
    )

    # Keep-in-sync of broker migrations (PFX-8.17, #7314). A background async loop
    # (app.pact_migration_sync) runs the due passes: each copies what is new at an old broker into
    # the workspace that migrated from it, until the sync is switched off or the source has been
    # unreachable for 24 hours.
    #
    # pact_migration_sync_enabled           Global kill switch; False halts the loop (passes wait).
    # pact_migration_sync_interval_seconds  How often the loop wakes to claim due passes.
    # pact_migration_sync_batch_size        The most passes one tick runs; each reads a whole broker.
    pact_migration_sync_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("APIOME_PACT_MIGRATION_SYNC_ENABLED", "pact_migration_sync_enabled"),
    )
    pact_migration_sync_interval_seconds: int = Field(
        default=60,
        validation_alias=AliasChoices(
            "APIOME_PACT_MIGRATION_SYNC_INTERVAL", "pact_migration_sync_interval_seconds"
        ),
    )
    pact_migration_sync_batch_size: int = Field(
        default=2,
        validation_alias=AliasChoices("APIOME_PACT_MIGRATION_SYNC_BATCH_SIZE", "pact_migration_sync_batch_size"),
    )

    # Auto-regen on publish (SDK-4.3, #4497). The scheduled job kind sweep.sdk_regen
    # (app.sdk_regen_worker, run by the worker since JOB-1.17, #8000) runs the jobs a publish queues
    # for each active SDK regen subscription: an SDK-4.1 registry publish
    # and/or an SDK-4.2 pull request per job, with transient failures retried and permanent ones
    # dead-lettered. Opt-in per subscription (a tenant with none costs one empty claim per tick).
    #
    # sdk_regen_enabled            Global kill switch. When False the sweep halts entirely for a tick
    #                              (no claim, no publish, no pull request), for incident response.
    #                              Queued jobs wait; nothing is lost.
    # sdk_regen_interval_seconds   The sweep.sdk_regen schedule's default interval: how often a sweep
    #                              claims due jobs (an operator can change the schedule row).
    # sdk_regen_batch_size         Max jobs run per tick. Each job builds a package and writes to a
    #                              registry or GitHub, so the batch is bounded; the rest stay queued.
    # sdk_regen_lease_seconds      How long a claimed job may run before the sweep presumes its
    #                              worker lost and dead-letters it (never auto-retries it: the job
    #                              may already have published).
    sdk_regen_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "APIOME_SDK_REGEN_ENABLED",
            "sdk_regen_enabled",
        ),
    )
    sdk_regen_interval_seconds: int = Field(
        default=30,
        validation_alias=AliasChoices(
            "APIOME_SDK_REGEN_INTERVAL",
            "sdk_regen_interval_seconds",
        ),
    )
    sdk_regen_batch_size: int = Field(
        default=5,
        validation_alias=AliasChoices(
            "APIOME_SDK_REGEN_BATCH_SIZE",
            "sdk_regen_batch_size",
        ),
    )
    sdk_regen_lease_seconds: int = Field(
        default=1800,
        validation_alias=AliasChoices(
            "APIOME_SDK_REGEN_LEASE_SECONDS",
            "sdk_regen_lease_seconds",
        ),
    )

    # Auto-export on version publish (MFX-39.4, #4336). A background async loop (app.export_auto_worker)
    # runs the auto-exports a publish queues for each active subscription: the preset's export job on this
    # instance, a loss check, and delivery — or a halt and a notification when the loss reaches the
    # subscription's `halt_at`. Opt-in per subscription.
    #
    # export_auto_enabled           Global kill switch; queued runs wait while it is off.
    # export_auto_interval_seconds  How often the loop wakes to claim pending runs.
    # export_auto_batch_size        Max runs per tick (each runs a whole export job).
    # export_auto_lease_seconds     How long a claimed run may take before the sweep presumes its instance
    #                               lost (the export job lives in that instance's memory) and fails it.
    export_auto_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("APIOME_EXPORT_AUTO_ENABLED", "export_auto_enabled"),
    )
    export_auto_interval_seconds: int = Field(
        default=30,
        validation_alias=AliasChoices("APIOME_EXPORT_AUTO_INTERVAL", "export_auto_interval_seconds"),
    )
    export_auto_batch_size: int = Field(
        default=5,
        validation_alias=AliasChoices("APIOME_EXPORT_AUTO_BATCH_SIZE", "export_auto_batch_size"),
    )
    export_auto_lease_seconds: int = Field(
        default=7200,
        validation_alias=AliasChoices("APIOME_EXPORT_AUTO_LEASE_SECONDS", "export_auto_lease_seconds"),
    )

    # Usage index sweep (RDG-1.1, #5759). A background loop (app.usage_sweep) rolls usage_hourly up
    # into usage_daily, finalizes closed UTC days and prunes the index per license tier. The same
    # tick runs from cron as `python -m app.usage_sweep`.
    #
    # usage_sweep_interval_seconds    Pause between ticks. 0 (or less) disables the loop.
    # usage_finalize_grace_hours      How long after a UTC day ends before it is final (no longer
    #                                 recomputed, and closed to new counts). Must exceed the longest
    #                                 delay between a call and its ingest.
    # usage_sweep_batch_size          Most rows one prune batch deletes per table (one transaction).
    # usage_sweep_time_budget_seconds How long a tick keeps repeating full prune batches (RDB-23,
    #                                 #7792). Each prune still runs at least one batch per tick.
    usage_sweep_interval_seconds: int = Field(
        default=3600,
        validation_alias=AliasChoices(
            "APIOME_USAGE_SWEEP_INTERVAL_SECONDS",
            "usage_sweep_interval_seconds",
        ),
    )
    usage_finalize_grace_hours: float = Field(
        default=6,
        validation_alias=AliasChoices(
            "APIOME_USAGE_FINALIZE_GRACE_HOURS",
            "usage_finalize_grace_hours",
        ),
    )
    usage_sweep_batch_size: int = Field(
        default=10000,
        validation_alias=AliasChoices(
            "APIOME_USAGE_SWEEP_BATCH_SIZE",
            "usage_sweep_batch_size",
        ),
    )
    usage_sweep_time_budget_seconds: float = Field(
        default=300,
        validation_alias=AliasChoices(
            "APIOME_USAGE_SWEEP_TIME_BUDGET_SECONDS",
            "usage_sweep_time_budget_seconds",
        ),
    )

    # Dependency-vulnerability lookup for the MCP supply-chain scan (CLX-3.2, #4856). OFF by default:
    # the trust-posture scan is fully offline unless an operator turns this on, which is what the
    # roadmap asks for ("start with local/offline tools; third-party scanning APIs are optional
    # adapters").
    #
    # When enabled, app.mcp_vulnerability queries the OSV database with PACKAGE COORDINATES ONLY —
    # a list of purls, nothing else. No source, manifest text, file path, repository URL, tenant, or
    # endpoint identity is ever transmitted; app.mcp_vulnerability.query_payload_for_audit exposes the
    # exact request body so that guarantee is testable rather than merely asserted.
    #
    # When disabled (or when OSV cannot be reached), the scan records outcome `not_run` /
    # `unavailable` with a stated reason — never an empty vulnerability list. "We never asked" and
    # "we asked and the answer was zero" must not render the same way.
    mcp_vulnerability_scan_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "APIOME_MCP_VULNERABILITY_SCAN_ENABLED",
            "mcp_vulnerability_scan_enabled",
        ),
    )

    # MCP dynamic probes (CLX-3.3, #4857). Consent-gated, sandboxed active probing of live MCP
    # servers, which sends the server crafted requests and classifies what it does as observed or
    # exploited-in-test. This is the most dangerous MCP feature in the product — it puts traffic on
    # the wire and, for stdio targets, executes untrusted code — so it is gated on multiple axes and
    # every one of these defaults to the safe value.
    #
    # mcp_probe_enabled  THE GLOBAL KILL SWITCH (AC5). When False (the default) NO active probe runs
    #                    for ANY tenant, regardless of consent — the single flag an operator flips to
    #                    freeze the feature during an incident. The read-only PASSIVE profile is
    #                    unaffected: it sends nothing, so it keeps classifying observed behaviour even
    #                    while active probing is off. Turning this on does not by itself run anything;
    #                    a run still needs an allowlisted target, a valid consent record, and (for
    #                    stdio) a least-privilege sandbox.
    mcp_probe_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices("APIOME_MCP_PROBE_ENABLED", "mcp_probe_enabled"),
    )
    # The most active probe runs one tenant may have IN FLIGHT at once (AC5 concurrency limit). The
    # authoritative in-flight count comes from the audit table (mcp_probe_runs in status 'running'),
    # so this cap holds across API replicas and restarts.
    mcp_probe_max_concurrent_per_tenant: int = Field(
        default=2,
        validation_alias=AliasChoices(
            "APIOME_MCP_PROBE_MAX_CONCURRENT_PER_TENANT",
            "mcp_probe_max_concurrent_per_tenant",
        ),
    )
    # The most active probe runs one tenant may START per rolling hour (AC5 rate limit).
    mcp_probe_max_runs_per_hour_per_tenant: int = Field(
        default=20,
        validation_alias=AliasChoices(
            "APIOME_MCP_PROBE_MAX_RUNS_PER_HOUR_PER_TENANT",
            "mcp_probe_max_runs_per_hour_per_tenant",
        ),
    )
    # The most JSON-RPC requests a single active run may send (a hard per-run cap, enforced by the
    # counting transport, not merely recorded). A probe run is a diagnostic, not a load test.
    mcp_probe_max_requests_per_run: int = Field(
        default=50,
        validation_alias=AliasChoices(
            "APIOME_MCP_PROBE_MAX_REQUESTS_PER_RUN",
            "mcp_probe_max_requests_per_run",
        ),
    )

    # REST security probes against verification targets (ASP-4.1, #5939). The same safety model as
    # the MCP probes above (shared in app.probe_consent), keyed to ECA-1.2 verification targets.
    #
    # security_probe_enabled  THE GLOBAL KILL SWITCH. When False (the default) every probe run against
    #                         a target other than the Apiome-hosted mock is refused, for every tenant,
    #                         whatever consent exists. Runs against the hosted mock still proceed
    #                         (capped at `observed`, and still rate-limited by the caps below).
    security_probe_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices("APIOME_SECURITY_PROBE_ENABLED", "security_probe_enabled"),
    )
    # The most security probe runs one tenant may have in flight at once.
    security_probe_max_concurrent_per_tenant: int = Field(
        default=2,
        validation_alias=AliasChoices(
            "APIOME_SECURITY_PROBE_MAX_CONCURRENT_PER_TENANT",
            "security_probe_max_concurrent_per_tenant",
        ),
    )
    # The most security probe runs one tenant may start per rolling hour (counted from
    # security_probe_reports, so the cap holds across replicas and restarts).
    security_probe_max_runs_per_hour_per_tenant: int = Field(
        default=20,
        validation_alias=AliasChoices(
            "APIOME_SECURITY_PROBE_MAX_RUNS_PER_HOUR_PER_TENANT",
            "security_probe_max_runs_per_hour_per_tenant",
        ),
    )
    # The most HTTP requests a single security probe run may send (enforced by CountingTransport).
    security_probe_max_requests_per_run: int = Field(
        default=50,
        validation_alias=AliasChoices(
            "APIOME_SECURITY_PROBE_MAX_REQUESTS_PER_RUN",
            "security_probe_max_requests_per_run",
        ),
    )

    # MCP trust-baseline drift detection (CLX-3.4, #4858). A trust manifest (identity, transport, the
    # reused surface fingerprint, policy-relevant tool authority annotations, and source/SBOM digests)
    # is diffed against an operator-approved baseline, and each material change is classified as a
    # normal change, a quality regression, a security regression, or coverage loss.
    #
    # mcp_trust_drift_gate_enabled  When True, a drift report whose gate is BLOCKED (a configured risk
    #                               delta was detected against the approved baseline) is reported as a
    #                               hard gate. When False (the default) the same drift is still computed
    #                               and surfaced, but the gate is advisory only — an operator enables
    #                               blocking once baselines are established. Computing and viewing drift
    #                               never depends on this flag; only whether the gate blocks.
    mcp_trust_drift_gate_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "APIOME_MCP_TRUST_DRIFT_GATE_ENABLED",
            "mcp_trust_drift_gate_enabled",
        ),
    )
    # THE NOTIFICATION KILL SWITCH. When False (the default) no drift alert is fanned out over the
    # push-webhook channel, regardless of severity — the single flag an operator flips to silence drift
    # notifications during noisy migrations without losing the on-demand drift view.
    mcp_trust_drift_notify_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "APIOME_MCP_TRUST_DRIFT_NOTIFY_ENABLED",
            "mcp_trust_drift_notify_enabled",
        ),
    )

    # Observability & error handling (RC1-3.2, #3617). Structured JSON logs, request-id
    # propagation, in-process request metrics, and the ops routes that surface backup status.
    #
    # log_level     standard logging level name (DEBUG/INFO/WARNING/ERROR/CRITICAL).
    # log_json      emit one JSON object per log line (production default). Set false for
    #               human-friendly console output in local development.
    # request_id_header  inbound/outbound header carrying the per-request correlation id. When a
    #               client (or upstream proxy) supplies it we reuse the value; otherwise we mint one.
    log_level: str = Field(
        default="INFO",
        validation_alias=AliasChoices("APIOME_LOG_LEVEL", "LOG_LEVEL", "log_level"),
    )
    log_json: bool = Field(
        default=True,
        validation_alias=AliasChoices("APIOME_LOG_JSON", "LOG_JSON", "log_json"),
    )
    request_id_header: str = Field(
        default="X-Request-ID",
        validation_alias=AliasChoices("APIOME_REQUEST_ID_HEADER", "request_id_header"),
    )
    # Statement counter (DBP-1.1, #7184). Every access-log line carries ``db_statements`` and
    # ``db_time_ms`` for the request.
    #
    # db_statement_server_timing  also send them to the client as a ``Server-Timing: db`` response
    #               header (off by default: query counts and times describe the server's internals).
    # db_statement_warn_threshold log the access line at WARNING when a request runs more than
    #               this many statements (``0`` or less = never).
    db_statement_server_timing: bool = Field(
        default=False,
        validation_alias=AliasChoices("APIOME_DB_STATEMENT_SERVER_TIMING", "db_statement_server_timing"),
    )
    db_statement_warn_threshold: int = Field(
        default=0,
        validation_alias=AliasChoices("APIOME_DB_STATEMENT_WARN_THRESHOLD", "db_statement_warn_threshold"),
    )

    # Backup status surfacing (RC1-3.2 reads RC1-1.3 manifests, #3617/#3613). The ops routes
    # and the monitor site scan this directory for ``*.manifest.json`` sidecars to report the latest backup per scope.
    # When unset, backup status is reported as "unconfigured" rather than failing.
    backup_dir: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("APIOME_BACKUP_DIR", "backup_dir"),
    )
    # A backup older than this many hours is flagged "stale" by ``GET /v1/ops/backups`` (RPO guard).
    backup_stale_after_hours: int = Field(
        default=24,
        validation_alias=AliasChoices(
            "APIOME_BACKUP_STALE_AFTER_HOURS",
            "backup_stale_after_hours",
        ),
    )

    @property
    def effective_log_level(self) -> int:
        """Resolve the configured ``log_level`` name to a stdlib logging integer (INFO fallback)."""
        return getattr(logging, str(self.log_level).strip().upper(), logging.INFO)

    @property
    def effective_database_url(self) -> str:
        """Get the database URL, preferring DATABASE_URL over building from components."""
        if self.database_url:
            return self.database_url
        return f"postgresql://{self.postgres_user}:{self.postgres_password}@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"

    @property
    def is_production(self) -> bool:
        """True when running in a production-like environment (fail-closed checks on)."""
        return self.app_env.strip().lower() in {"production", "prod"}

    @property
    def enforce_bundled_toolchain(self) -> bool:
        """Whether a missing *required* bundled tool must refuse startup (FMT-1.3).

        Explicit configuration wins; otherwise a production-like deployment enforces and a
        development one does not. The asymmetry is deliberate: an image that shipped without
        its parser has lost a product surface and should say so at boot, while a laptop that
        never installed the Node toolchain should still be able to run the rest of the service.

        Returns:
            ``True`` when the startup self-check raises on a missing required tool.
        """
        if self.require_bundled_toolchain is not None:
            return self.require_bundled_toolchain
        return self.is_production

    @property
    def effective_jwt_secret(self) -> str:
        """
        Get the JWT secret, preferring BETTER_AUTH_SECRET over JWT_SECRET.

        Fail-closed in production: if neither secret is configured we refuse to fall back
        to the insecure built-in default (which would let anyone forge JWTs). In
        development the well-known default is returned with a warning so local setups
        keep working.

        Raises:
            RuntimeError: in production when no JWT secret is configured.
        """
        secret = self.better_auth_secret or self.jwt_secret
        if secret:
            return secret
        if self.is_production:
            raise RuntimeError(
                "JWT secret is not configured. Set BETTER_AUTH_SECRET (or JWT_SECRET) before "
                "starting apiome-rest in production; refusing to use the insecure default."
            )
        logger.warning(
            "Using the insecure built-in JWT secret. Set BETTER_AUTH_SECRET (or JWT_SECRET) "
            "for any non-local deployment."
        )
        return INSECURE_JWT_SECRET_FALLBACK

    @property
    def effective_export_fetch_url_signing_key(self) -> bytes:
        """
        Get the key that signs export bundle fetch links (MFX-38.2, #4329).

        ``APIOME_EXPORT_FETCH_URL_SIGNING_KEY`` when set; otherwise an HMAC of a fixed label under
        the JWT secret, so no new configuration is needed and a link signature can never double as
        a token signature. Fails closed in production exactly as :attr:`effective_jwt_secret` does.

        Returns:
            The key bytes.
        """
        if self.export_fetch_url_signing_key:
            return self.export_fetch_url_signing_key.encode("utf-8")
        return hmac.new(self.effective_jwt_secret.encode("utf-8"), b"apiome-export-fetch-url-v1",
                        hashlib.sha256).digest()

    @property
    def effective_contract_badge_key(self) -> bytes:
        """
        Get the key behind contract badge tokens (SCT-7.3, #7414).

        An HMAC of a fixed label under the JWT secret, so no new configuration is needed and a badge
        token can never double as another token. Fails closed in production exactly as
        :attr:`effective_jwt_secret` does.

        Returns:
            The key bytes.
        """
        return hmac.new(self.effective_jwt_secret.encode("utf-8"), b"apiome-contract-badge-v1",
                        hashlib.sha256).digest()

    @property
    def effective_preview_token_key(self) -> bytes:
        """
        Get the key that signs private preview tokens (RCU-61, #7865).

        An HMAC of a fixed label under the JWT secret, so no new configuration is needed and a preview
        token can never double as another token. Fails closed in production exactly as
        :attr:`effective_jwt_secret` does.

        Returns:
            The key bytes.
        """
        return hmac.new(self.effective_jwt_secret.encode("utf-8"), b"apiome-private-preview-v1",
                        hashlib.sha256).digest()

    @property
    def effective_slate_artifact_signing_key(self) -> str:
        """
        Get the key used to sign Slate deployment artifacts (APX-3.1, private-suite#2456).

        Deliberately *not* the JWT secret. An artifact signature answers "these are the bytes
        the build produced"; a JWT answers "this caller is who they claim". Sharing one key
        between them would mean a leaked session secret also lets an attacker mint artifact
        signatures that the activation gate accepts.

        Fail-closed in production, matching effective_jwt_secret: signing every artifact with
        a well-known value would make verification theatre, so we refuse to start instead. In
        development the built-in key is returned with a warning so local setups keep working.

        Raises:
            RuntimeError: in production when no artifact signing key is configured.
        """
        if self.slate_artifact_signing_key:
            return self.slate_artifact_signing_key
        if self.is_production:
            raise RuntimeError(
                "Slate artifact signing key is not configured. Set "
                "APIOME_SLATE_ARTIFACT_SIGNING_KEY before starting apiome-rest in production; "
                "refusing to sign deployment artifacts with the insecure default."
            )
        logger.warning(
            "Using the insecure built-in Slate artifact signing key. Set "
            "APIOME_SLATE_ARTIFACT_SIGNING_KEY for any non-local deployment."
        )
        return INSECURE_SLATE_SIGNING_KEY_FALLBACK

    @property
    def effective_slate_domain_zone(self) -> str:
        """
        Get the DNS zone this platform controls, which no tenant may claim (Slate 10.1, #119).

        Defaults to the configured DNS target itself. Every deployment points custom domains at a
        hostname inside its own zone, so deriving the reservation from the target means an
        operator who changes one cannot leave the other pointing at the previous platform — which
        would let a tenant attach a hostname the platform is still authoritative for.

        Returns:
            The reserved zone, lowercased and stripped of any trailing dot.
        """
        zone = (self.slate_domain_reserved_zone or self.slate_domain_dns_target or "").strip()
        return zone.rstrip(".").lower()

    @property
    def effective_slate_domain_verification_secret(self) -> str:
        """
        Get the secret custom-domain ownership tokens are derived from (Slate 10.1, #119).

        Fail-closed in production, matching effective_slate_artifact_signing_key. A token derived
        from a well-known value proves nothing: anyone could compute the token for a domain they
        do not own, publish it, and have this service confirm their ownership. In development the
        built-in value is returned with a warning so local setups keep working.

        Raises:
            RuntimeError: in production when no verification secret is configured.
        """
        if self.slate_domain_verification_secret:
            return self.slate_domain_verification_secret
        if self.is_production:
            raise RuntimeError(
                "Slate custom-domain verification secret is not configured. Set "
                "APIOME_SLATE_DOMAIN_VERIFICATION_SECRET before starting apiome-rest in "
                "production; refusing to derive ownership tokens from a well-known default."
            )
        logger.warning(
            "Using the insecure built-in Slate domain verification secret. Set "
            "APIOME_SLATE_DOMAIN_VERIFICATION_SECRET for any non-local deployment."
        )
        return INSECURE_SLATE_DOMAIN_SECRET_FALLBACK

    @property
    def cors_allowed_origins_list(self) -> list[str]:
        """Exact CORS origins: configured comma-separated list, or the local dev defaults."""
        if self.cors_allowed_origins:
            return [o.strip() for o in self.cors_allowed_origins.split(",") if o.strip()]
        return list(DEFAULT_CORS_ORIGINS)

    @property
    def effective_cors_origin_regex(self) -> Optional[str]:
        """
        CORS origin regex: the configured value, or the *.apiome.dev default.

        An explicitly-empty string disables subdomain matching (returns None so the regex
        is not applied at all).
        """
        if self.cors_allowed_origin_regex is None:
            return DEFAULT_CORS_ORIGIN_REGEX
        stripped = self.cors_allowed_origin_regex.strip()
        return stripped or None

    model_config = SettingsConfigDict(
        env_file=".env",
        case_sensitive=False,
        extra="ignore",
        populate_by_name=True,
    )


settings = Settings()

# Maximum number of HTTP delivery attempts before an event is moved to dead-letter.
# Shared by the delivery worker (push_webhook_delivery.py) and the DB query in database.py
# to ensure the retry policy is defined in exactly one place (#2588).
WEBHOOK_MAX_DELIVERY_ATTEMPTS: int = 4

