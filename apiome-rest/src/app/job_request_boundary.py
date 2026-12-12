"""What engine work a request may still run itself (JOB-1.6, #7904).

The rule: a route submits engine work as a job (:mod:`app.job_submit`) and a worker runs it. A
request runs an engine entry point itself only when it is on :data:`REQUEST_ALLOWLIST`, with a
stated size and time bound.

``tests/test_job_request_boundary.py`` enforces this by reading the source of every module in
``app``: a module that names an entry point of :data:`ENGINE_ENTRY_POINTS` must be

* one of :data:`WORKER_MODULES` — the engine itself, or the job handler that runs it;
* on :data:`REQUEST_ALLOWLIST` — a small bounded check that answers in the request; or
* on :data:`PENDING_MOVES` — work that still runs outside the queue and moves in a later pull
  request of #7904. That list only shrinks: the test fails when an entry is no longer needed, and
  when a module that is on none of the three starts calling an engine.

The engines move one family at a time (import first, then export with JOB-1.14), so
:data:`ENGINE_ENTRY_POINTS` grows with each family and :data:`PENDING_MOVES` and
:data:`BACKGROUND_TASK_CALLS` shrink to nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, FrozenSet, Tuple

__all__ = [
    "BACKGROUND_TASK_CALLS",
    "ENGINE_ENTRY_POINTS",
    "PENDING_MOVES",
    "REQUEST_ALLOWLIST",
    "RequestBound",
    "WORKER_MODULES",
]


@dataclass(frozen=True)
class RequestBound:
    """Why a request may run an engine entry point itself.

    Attributes:
        what: The check, in a sentence.
        size: The largest input it accepts, and what enforces it.
        time: The longest it runs, and what enforces it.
    """

    what: str
    size: str
    time: str


#: Engine entry points, by the module (under ``app``) that defines them. Calling one runs engine
#: work in the calling process.
ENGINE_ENTRY_POINTS: Dict[str, FrozenSet[str]] = {
    # Import: parse, normalise, lint and persist one document.
    "import_source_pipeline": frozenset({"run_adapter_import_job"}),
    # Import: drive one import job (the tsx importer, or the pipeline above) to its end.
    "spec_import_engine": frozenset(
        {
            "run_import_job",
            "_drive_job",
            "_drive_job_inner",
            "_invoke_worker",
            "_run_subprocess_worker",
            "_run_inprocess_adapter_job",
        }
    ),
    # Export (JOB-1.14, #7997): drive one export job — single target, multi-target or batch.
    "export_job_engine": frozenset(
        {
            "run_export_job",
            "_drive_export_job",
            "_drive_export_job_inner",
            "_drive_multi_target_job_inner",
        }
    ),
    "export_batch": frozenset({"drive_batch_job_inner"}),
    # SDK publish (JOB-1.17, #8000): build a package archive from a revision's model...
    "sdk_distribution": frozenset({"build_distribution"}),
    "sdk_publish_pipeline": frozenset({"build_release_distribution"}),
    # ...and upload it to a registry.
    "sdk_registry_client": frozenset({"publish_distribution"}),
}

#: Modules that may name an entry point freely: each engine's own module and the job handlers.
WORKER_MODULES: FrozenSet[str] = frozenset(
    {
        "catalog_import_jobs",
        "import_source_pipeline",
        "spec_import_engine",
        "spec_import_jobs",
        "sdk_distribution",
        "sdk_publish_pipeline",
        "sdk_registry_client",
        "sdk_publish_jobs",
        "sdk_regen_worker",
        "export_job_engine",
        "export_batch",
        "export_jobs",
    }
)

#: ``(module, entry point)`` pairs a request may run, each with its bound.
REQUEST_ALLOWLIST: Dict[Tuple[str, str], RequestBound] = {
    ("import_preflight", "run_adapter_import_job"): RequestBound(
        what=(
            "Pre-flight of one candidate document and the import quality gate: the pipeline as a "
            "dry run, which writes nothing. The caller waits on the verdict."
        ),
        size=(
            "One document, at most the tenant's intake limit (max_raw_bytes, checked by "
            "_guard_intake_size before anything is parsed); identical bytes are served from a cache."
        ),
        time=(
            "Each stage is checked against the intake profile's stageWallClockSeconds (20 s by "
            "default) and an external tool against its own timeout. JOB-1.7 (#7905) keeps every "
            "format, external tools included, on this path: the pre-flight writes nothing and "
            "the caller waits on its verdict, and the stage and tool timeouts already bound it."
        ),
    ),
}

#: ``(module, entry point)`` pairs that still run outside the queue, and what each is. The
#: synchronous catalog imports (re-upload, refresh, connector sync, migration, OpenAPI upgrade,
#: schema registry) left this list in JOB-1.13 (#7996): they submit an ``import.catalog`` job
#: (:mod:`app.catalog_import_jobs`). SDK git delivery builds the same package a publish does and
#: moves as ``sdk.git_delivery`` with the delivery runs.
PENDING_MOVES: Dict[Tuple[str, str], str] = {
    ("sdk_git_delivery_pipeline", "build_release_distribution"): "SDK git delivery: build the package to commit",
}

#: ``BackgroundTasks.add_task`` calls per module that still run after the response in the API
#: process. No module may add one and no count may grow; they move with the notification family
#: (the last of #7904), after which this is empty.
BACKGROUND_TASK_CALLS: Dict[str, int] = {
    "agreement_consent_routes": 1,
    "agreement_negotiation_routes": 2,
    "agreement_renewal_routes": 1,
    "agreement_routes": 1,
    "agreement_usage_routes": 1,
    "repository_webhook_routes": 2,
    "versions_routes": 12,
}
