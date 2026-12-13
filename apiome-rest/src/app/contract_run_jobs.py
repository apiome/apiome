"""The ``contract.run`` job kind: a saved contract's run, checked by the worker (JOB-1.18, #8001).

``POST /v1/tenants/{tenant}/contracts/{slug}/runs`` used to check a large run on a daemon thread of
the API process (``RunJobs``, an in-memory slot counter that answered ``503`` when four were busy)
and a live run in the request itself. Both now go to the queue: the route plans the run, opens it
(state ``running``) and submits one ``contract.run`` job; a worker runs
:func:`run_contract_run_job`, which rebuilds the plan from ids and checks the cases
(:func:`app.contract_run_service.execute_run`). The route answers ``202`` with the run, which the
caller reads until it ends (``GET …/runs/{number}``), as before. Only a small stored run — at most
``contracts_run_inline_max_cases`` cases, nothing sent anywhere — is still checked in the request.

**The payload** (version 1) — ids and options only, never a credential::

    {"tenant_id", "contract_id", "run_id", "run_number", "cases", "today",
     "live": null | {"target": <ResolvedTarget as JSON>, "allow_mutating"}}

``cases`` is the run's case filter (``null`` for every enabled case) and ``today`` the day the run
judges ignore-rule expiry on. A live run carries the target the request resolved — the audited
moment a definition becomes traffic happens once, in the request — and the worker opens the
target's credential itself (:func:`app.target_credentials.target_auth_headers`).

**Pinned.** The worker checks the same revision and version the run recorded: the version by its id,
and its content stamp must still match the run's ``spec_sha256``. A draft edited while the run was
queued closes the run as ``error`` ("the version changed"), rather than storing a verdict for a
document the run does not name.

**Running twice.** A run that already ended is not run again. A run an earlier attempt left part-way
(the worker stopped) resumes: cases already recorded are kept and not checked again, so no case is
stored twice and a live run does not send a recorded case's request again.

**Cancel.** ``POST /v1/jobs/{id}/cancel`` (the id is the ``job_id`` of the ``202``): a queued run
is closed at once; a running one stops before its next chunk of cases. Either ends ``error`` with
"cancelled".

**The result.** ``{"runId", "number", "state", "verdict"}`` — the cases are in
``apiome.contract_run_case``, which the run routes read; nothing large is kept on the job.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, List, Mapping, Optional

from .job_contract import JobKind
from .job_handlers import JobContext, JobHandler, NonRetryableJobError

__all__ = [
    "CONTRACT_RUN",
    "MAX_RUNNING",
    "build_live_plan",
    "cancel_contract_run",
    "cancel_contract_run_feature",
    "contract_run_handlers",
    "contract_run_payload",
    "run_contract_run_job",
    "submit_contract_run",
]

log = logging.getLogger(__name__)

#: One contract run. Two attempts: the second resumes what the first recorded.
CONTRACT_RUN = JobKind("contract.run", max_attempts=2, lease_seconds=60)

#: Most runs one worker checks at once (the old per-process ``RunJobs`` limit).
MAX_RUNNING = 4

#: What a run closed because its version changed while it was queued says.
VERSION_CHANGED_MESSAGE = (
    "The version changed after the run was queued (its content stamp no longer matches). Start the run again."
)

#: What a run that could not be planned on its last attempt says.
UNEXPECTED_MESSAGE = "The run failed unexpectedly."

#: What a run cancelled before it started says.
CANCELLED_MESSAGE = "The run was cancelled before it finished."

#: The payload keys a handler cannot run without.
_REQUIRED = ("tenant_id", "contract_id", "run_id", "run_number")

# Test hook: run a submitted run at once, in the submitting process, as a worker would.
# ``tests/conftest.py`` turns it on; a route test has no worker.
_run_inline = False


def contract_run_payload(
    *,
    tenant_id: str,
    contract_id: str,
    run: Mapping[str, Any],
    cases: Optional[List[str]],
    today: date,
    live: Optional[Any] = None,
) -> Dict[str, Any]:
    """The job payload for one run.

    Args:
        tenant_id: The run's tenant.
        contract_id: The contract.
        run: The run as :func:`app.contract_run_store.start_run` returned it (``id``, ``number``).
        cases: The run's case filter, or ``None``.
        today: The day the run judges ignore-rule expiry on.
        live: The run's :class:`~app.contract_run_live.LivePlan`, for a live run.

    Returns:
        The payload (see the module docstring); no credential is in it.
    """
    return {
        "tenant_id": str(tenant_id),
        "contract_id": str(contract_id),
        "run_id": str(run["id"]),
        "run_number": int(run["number"]),
        "cases": list(cases) if cases else None,
        "today": today.isoformat(),
        "live": (
            {"target": live.target.model_dump(mode="json"), "allow_mutating": bool(live.allow_mutating)}
            if live is not None
            else None
        ),
    }


def submit_contract_run(payload: Mapping[str, Any], *, db: Any = None) -> Any:
    """Submit the ``contract.run`` job of one opened run.

    Args:
        payload: From :func:`contract_run_payload`.
        db: The caller's database handle; used only by the test hook that plays the worker.

    Returns:
        The job. Keyed by the run id, so one run is one job.
    """
    from .job_submit import submit_job

    job = submit_job(CONTRACT_RUN, payload, tenant_id=str(payload["tenant_id"]), key=str(payload["run_id"]))
    if _run_inline:
        _play_worker(db)
    return job


def _play_worker(db: Any = None) -> None:
    """Test hook: claim the queued runs and check each here, as a worker would."""
    from .job_contract import truncate_error
    from .job_submit import job_queue

    queue = job_queue()
    for claimed in queue.claim("inline-contract-run", [CONTRACT_RUN], limit=100, per_tenant=100):
        context = JobContext(
            job_id=claimed.id,
            kind=CONTRACT_RUN.name,
            tenant_id=claimed.job.tenant_id,
            attempt=claimed.attempt,
            payload=dict(claimed.job.payload or {}),
            db=db,
        )
        try:
            result = run_contract_run_job(context)
        except Exception as exc:  # noqa: BLE001 - recorded as the job's failure, as the runner does
            queue.fail(claimed, truncate_error(exc), retryable=False)
            continue
        queue.complete(claimed, result)


def cancel_contract_run(job_id: str, *, db: Any = None) -> Any:
    """Cancel a run's job, and close the run at once when the job had not started.

    A queued job is cancelled by the queue and never reaches a handler, so its run is closed here
    (``error``, "cancelled"). A running job is asked to stop; its handler closes the run before
    the next chunk of cases.

    Args:
        job_id: The ``contract.run`` job.
        db: The database (the shared handle when ``None``).

    Returns:
        The job after the change, or ``None`` when there is no such job.
    """
    from .contract_run_store import fail_run
    from .database import db as default_db
    from .job_contract import JobState
    from .job_submit import cancel_job

    job = cancel_job(job_id)
    if job is not None and job.state is JobState.CANCELLED:
        payload = job.payload or {}
        if payload.get("tenant_id") and payload.get("run_id"):
            fail_run(db or default_db, str(payload["tenant_id"]), str(payload["run_id"]), CANCELLED_MESSAGE)
    return job


async def cancel_contract_run_feature(tenant_slug: str, job_id: str) -> None:
    """``contract.run``'s entry in :data:`app.job_routes.FEATURE_CANCEL`.

    Args:
        tenant_slug: The job's tenant (already authorized by the job route).
        job_id: The job.
    """
    import asyncio

    _ = tenant_slug
    await asyncio.to_thread(cancel_contract_run, job_id)


def build_live_plan(tenant_id: str, target: Any, *, allow_mutating: bool, spec: Any) -> Any:
    """A live run's plan from a target already resolved: its credential and the answers' redactor.

    Used by the route (to refuse a credential that cannot be opened before the run is opened) and by
    the worker (which opens it again: a credential never travels in a job payload).

    Args:
        tenant_id: The run's tenant.
        target: The :class:`~app.verification_target.ResolvedTarget`.
        allow_mutating: The run's opt-in to requests that change data.
        spec: The version the run checks against (its document and revision feed the redactor).

    Returns:
        The :class:`~app.contract_run_live.LivePlan`.

    Raises:
        AuthResolutionError: The target's credential cannot be opened.
    """
    from .contract_redaction import build_redactor
    from .contract_run_live import LivePlan
    from .contract_service import version_mock_settings
    from .database import db
    from .intake_scrub_policy import load_tenant_scrub_policy
    from .target_credentials import target_auth_headers

    auth_headers = target_auth_headers(tenant_id, target.auth)
    revision_id = str(spec.coordinates.get("revisionId") or "")
    redact = build_redactor(
        document=spec.document,
        mock_settings=version_mock_settings(db.execute_query, tenant_id, revision_id) if revision_id else None,
        entropy_detection=bool(load_tenant_scrub_policy(tenant_id).entropy_detection),
    )
    return LivePlan(target=target, auth_headers=auth_headers, allow_mutating=allow_mutating, redact=redact)


def _result(run: Mapping[str, Any], **flags: bool) -> Dict[str, Any]:
    """The job result for a run."""
    return {
        "runId": str(run.get("id")),
        "number": run.get("number"),
        "state": run.get("state"),
        "verdict": run.get("verdict"),
        **{name: True for name, value in flags.items() if value},
    }


def _plan(db: Any, tenant_id: str, payload: Mapping[str, Any], run: Mapping[str, Any]) -> Any:
    """Rebuild a run's plan from its ids, pinned to the revision and version the run recorded.

    Args:
        db: The database.
        tenant_id: The run's tenant.
        payload: The job payload.
        run: The stored run.

    Returns:
        The :class:`~app.contract_run_service.RunPlan`, or a ``str`` that says why the run cannot be
        checked any more (the run is closed with it).
    """
    from .contract_check_service import CheckError
    from .contract_model import ContractInvalidError
    from .contract_run_service import (
        RunPlan,
        RunRefusedError,
        build_policy,
        has_schema_cases,
        resolve_target,
        select_cases,
    )
    from .contract_runner import AuthResolutionError
    from .contract_settings_service import workspace_ignore_rules
    from .contract_store import ContractNotFoundError, list_cases, read_contract, read_revision
    from .verification_target import ResolvedTarget

    contract_id = str(payload["contract_id"])
    try:
        contract = read_contract(db.execute_query, tenant_id, contract_id=contract_id, include_deleted=True)
        revision = read_revision(db.execute_query, tenant_id, contract_id, int(run["revision_number"]))
        cases, disabled = select_cases(
            revision["cases"], list_cases(db.execute_query, tenant_id, contract_id), payload.get("cases")
        )
        policy, policy_out = build_policy(
            contract, profile=run.get("profile"), workspace_ignore=workspace_ignore_rules(db.execute_query, tenant_id)
        )
        if not run.get("version_id"):
            return "The version this run checks was deleted before the run started."
        spec, _target = resolve_target(
            contract, tenant_id, db, version=str(run["version_id"]), schema_cases=has_schema_cases(cases)
        )
    except (ContractNotFoundError, ContractInvalidError, RunRefusedError, CheckError) as exc:
        return str(exc) or "The run can no longer be checked."
    if _target["spec_sha256"] != run.get("spec_sha256"):
        return VERSION_CHANGED_MESSAGE
    live = None
    if payload.get("live"):
        target = ResolvedTarget.model_validate(payload["live"]["target"])
        try:
            live = build_live_plan(
                tenant_id, target, allow_mutating=bool(payload["live"].get("allow_mutating")), spec=spec
            )
        except AuthResolutionError as exc:
            return f"The live target's credential could not be opened: {exc}"
    stored_target = {
        "version_id": run.get("version_id"),
        "version_label": run.get("version_label"),
        "spec_ref": run.get("spec_ref"),
        "spec_sha256": run.get("spec_sha256"),
    }
    today = date.fromisoformat(str(payload["today"])) if payload.get("today") else None
    options: Dict[str, Any] = {"today": today} if today is not None else {}
    return RunPlan(
        spec=spec,
        target=stored_target,
        policy=policy,
        policy_out=policy_out,
        cases=tuple(cases),
        disabled=disabled,
        live=live,
        **options,
    )


def _reread(db: Any, payload: Mapping[str, Any]) -> Dict[str, Any]:
    """The run as it is stored now."""
    from .contract_run_store import read_run

    tenant_id, contract_id = str(payload["tenant_id"]), str(payload["contract_id"])
    return read_run(db.execute_query, tenant_id, contract_id, int(payload["run_number"]))


def run_contract_run_job(context: JobContext) -> Optional[Dict[str, Any]]:
    """Check one opened contract run to its end (a ``thread`` handler).

    Args:
        context: The job; ``context.payload`` is the payload in the module docstring.

    Returns:
        The job result (see the module docstring).

    Raises:
        NonRetryableJobError: The payload is missing a field it cannot run without.
        Exception: Planning failed unexpectedly on an attempt that is not the last (retried).
    """
    from .contract_run_service import execute_run
    from .contract_run_store import RunNotFoundError, fail_run, list_run_cases
    from .database import db as default_db

    payload = context.payload or {}
    missing = [name for name in _REQUIRED if not payload.get(name)]
    if missing:
        raise NonRetryableJobError(f"contract.run payload is missing {', '.join(missing)}")
    db = context.db or default_db
    tenant_id = str(payload["tenant_id"])
    run_id = str(payload["run_id"])
    try:
        run = _reread(db, payload)
    except RunNotFoundError:
        return {"runId": run_id, "number": payload["run_number"], "state": None, "verdict": None, "skipped": True}
    if run.get("state") != "running":
        # An earlier attempt finished it, or the stale-run sweep closed it.
        return _result(run, skipped=True)
    if context.cancel_requested:
        fail_run(db, tenant_id, run_id, CANCELLED_MESSAGE)
        return _result(_reread(db, payload))
    try:
        plan = _plan(db, tenant_id, payload, run)
    except Exception:
        # Retried within the kind's attempts; the last one closes the run instead of leaving it
        # ``running`` until the stale-run sweep.
        if context.attempt >= CONTRACT_RUN.max_attempts:
            log.exception("contract.run: could not plan run %s", run_id)
            fail_run(db, tenant_id, run_id, UNEXPECTED_MESSAGE)
            return _result(_reread(db, payload))
        raise
    if isinstance(plan, str):
        fail_run(db, tenant_id, run_id, plan)
    else:
        recorded = list_run_cases(db.execute_query, tenant_id, run_id)
        execute_run(db, tenant_id, run_id, plan, recorded=recorded, should_stop=lambda: context.cancel_requested)
    return _result(_reread(db, payload), resumed=bool(context.attempt > 1))


def contract_run_handlers() -> List[JobHandler]:
    """The contract-run family's handlers, for :func:`app.job_handlers.default_registry`.

    Returns:
        ``contract.run`` on a worker thread, at most :data:`MAX_RUNNING` per worker. A thread is
        not stopped part-way: a cancel is honoured between chunks of cases. The runner heartbeats
        the 60 s lease from its own threads, so a long run keeps it; the lease is lost only when
        those heartbeats fail for a whole lease (the database away). A thread handler is not told
        of a lost lease, so the old holder runs on while the new attempt resumes from the recorded
        cases; the runner discards the old holder's outcome.
    """
    return [JobHandler(CONTRACT_RUN, run_contract_run_job, max_running=MAX_RUNNING)]
