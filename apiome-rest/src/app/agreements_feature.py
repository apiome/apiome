"""Contract Agreements on or off: the ``FEATURE_AGREEMENTS`` server switch — SCP-6 (#8041).

Contract Agreements (CAG epics 1 and 2) are not finished, so the 1.0 release ships them turned
off. One setting, :attr:`app.config.Settings.feature_agreements` (``FEATURE_AGREEMENTS``, off by
default), decides everything here:

* **Routes.** :func:`mount_agreement_routers` mounts the ten agreement routers only while the
  switch is on (``app.main`` calls it). While off, every ``/v1/tenants/{t}/agreements…`` and
  ``…/agreement-templates…`` path answers ``404`` and the OpenAPI document has no agreement
  operation. The routers stay importable and tested.
* **Background work.** :func:`scheduled_jobs_in_service` leaves the ``agreement_lifecycle`` sweep
  out of what the scheduler runs; :func:`follow_up_allowed` stops the agreement e-mail steps of
  ``notify.follow_up`` from being queued; a job of either kind already queued is cancelled with
  :data:`OFF_REASON` when a worker reaches it (:func:`refuse_when_off`).
* **Access.** :func:`offered_resources` drops the ``agreements`` permission from what a role can
  be given; :func:`role_pairs_to_store` keeps a role's existing agreements grants untouched.
* **Data.** Nothing is migrated or deleted: turning the switch on is the only change needed later.

Every reader of the switch calls :func:`agreements_enabled` at the moment it decides, so a test can
flip :data:`app.config.settings` with ``monkeypatch``.
"""

from __future__ import annotations

from typing import Any, Iterable, List, Sequence, Set, Tuple

from .config import settings

__all__ = [
    "AGREEMENT_RESOURCE",
    "AGREEMENT_SCHEDULE",
    "AGREEMENT_STEP_PREFIX",
    "OFF_REASON",
    "agreement_routers",
    "agreements_enabled",
    "follow_up_allowed",
    "is_agreement_step",
    "mount_agreement_routers",
    "offered_resources",
    "refuse_when_off",
    "role_pairs_to_store",
    "scheduled_jobs_in_service",
]

#: Why agreement work is refused while the switch is off (kept as a cancelled job's ``last_error``).
OFF_REASON = "Contract Agreements are turned off on this server (FEATURE_AGREEMENTS is off)"

#: The ``notify.follow_up`` steps that belong to agreements start with this.
AGREEMENT_STEP_PREFIX = "agreement."

#: The schedule row (and :class:`app.scheduled_jobs.ScheduledJob` name) of the agreement lifecycle sweep.
AGREEMENT_SCHEDULE = "agreement_lifecycle"

#: The permission resource of agreements (:attr:`app.permissions.Resource.AGREEMENTS`).
AGREEMENT_RESOURCE = "agreements"


def agreements_enabled(source: Any = None) -> bool:
    """Whether Contract Agreements are served on this server.

    Args:
        source: A settings object; :data:`app.config.settings` when left out.

    Returns:
        The value of ``feature_agreements`` (``False`` when the object has none).
    """
    return bool(getattr(source if source is not None else settings, "feature_agreements", False))


def agreement_routers() -> List[Any]:
    """The ten agreement routers, in the order they must be mounted.

    The lifecycle and data-sharing routers come before ``agreement_router`` so
    ``GET …/agreements/dashboard`` and ``GET …/agreements/shareable-schemas`` are not read as an
    agreement id. Imported here, on demand, so importing this module stays cheap.

    Returns:
        The ``APIRouter`` of each agreement routes module.
    """
    from .agreement_consent_routes import router as agreement_consent_router
    from .agreement_data_sharing_routes import router as agreement_data_sharing_router
    from .agreement_lifecycle_routes import router as agreement_lifecycle_router
    from .agreement_negotiation_routes import router as agreement_negotiation_router
    from .agreement_recall_routes import router as agreement_recall_router
    from .agreement_renewal_routes import router as agreement_renewal_router
    from .agreement_routes import router as agreement_router
    from .agreement_signing_routes import router as agreement_signing_router
    from .agreement_template_routes import router as agreement_template_router
    from .agreement_usage_routes import router as agreement_usage_router

    return [
        # The dashboard counts and reported breaches (CAG-1.6, #6980).
        agreement_lifecycle_router,
        # Schema-based data sharing (CAG-2.1, #6981).
        agreement_data_sharing_router,
        # The append-only consent log of an agreement's data sharing (CAG-2.2, #6982).
        agreement_consent_router,
        # Renewal settings, renewing, opting out and history (CAG-2.3, #6983).
        agreement_renewal_router,
        # Data usage monitoring against an agreement's data sharing (CAG-2.4, #6984).
        agreement_usage_router,
        # Data recall notices a consent revocation sends (CAG-2.5, #6985).
        agreement_recall_router,
        # SLA agreements, their versions, events and status moves (CAG-1.1, #6975).
        agreement_router,
        # Comments, proposed revisions and party approvals in review (CAG-1.4, #6978).
        agreement_negotiation_router,
        # Click-to-sign signatures, automatic activation and the signed PDF (CAG-1.5, #6979).
        agreement_signing_router,
        # The Contract Template Library at /v1/tenants/{t}/agreement-templates (CAG-1.3, #6977).
        agreement_template_router,
    ]


def mount_agreement_routers(app: Any, source: Any = None) -> int:
    """Mount the agreement routers on ``app`` when the switch is on.

    Args:
        app: The FastAPI application.
        source: A settings object; :data:`app.config.settings` when left out.

    Returns:
        How many routers were mounted: ten when on, ``0`` when off.
    """
    if not agreements_enabled(source):
        return 0
    routers = agreement_routers()
    for router in routers:
        app.include_router(router)
    return len(routers)


def is_agreement_step(step: str) -> bool:
    """Whether a ``notify.follow_up`` step belongs to agreements (its e-mails).

    Args:
        step: A step name of :data:`app.notification_jobs.STEPS`.

    Returns:
        ``True`` for ``agreement.*`` steps.
    """
    return str(step or "").startswith(AGREEMENT_STEP_PREFIX)


def follow_up_allowed(step: str) -> bool:
    """Whether a ``notify.follow_up`` step may be queued or run now.

    Args:
        step: The step name.

    Returns:
        ``False`` for an agreement step while the switch is off; ``True`` otherwise.
    """
    return agreements_enabled() or not is_agreement_step(step)


def refuse_when_off() -> None:
    """Stop an agreement job from running while the switch is off.

    Raises:
        app.job_handlers.JobCancelledError: The switch is off; the runner ends the job
            ``cancelled`` with :data:`OFF_REASON` and never retries it.
    """
    if not agreements_enabled():
        from .job_handlers import JobCancelledError

        raise JobCancelledError(OFF_REASON)


def scheduled_jobs_in_service(jobs: Iterable[Any], source: Any = None) -> List[Any]:
    """The scheduled jobs the scheduler runs: without the agreement sweep while the switch is off.

    Args:
        jobs: The :class:`app.scheduled_jobs.ScheduledJob` list.
        source: A settings object; :data:`app.config.settings` when left out.

    Returns:
        ``jobs`` in order, less :data:`AGREEMENT_SCHEDULE` when off.
    """
    if agreements_enabled(source):
        return list(jobs)
    return [job for job in jobs if getattr(job, "name", None) != AGREEMENT_SCHEDULE]


def offered_resources(resources: Iterable[str]) -> Set[str]:
    """The permission resources a role can be given now.

    Args:
        resources: The canonical vocabulary (:data:`app.permissions.RESOURCES`).

    Returns:
        ``resources`` less :data:`AGREEMENT_RESOURCE` while the switch is off.
    """
    if agreements_enabled():
        return set(resources)
    return {resource for resource in resources if resource != AGREEMENT_RESOURCE}


def role_pairs_to_store(
    requested: Sequence[Tuple[str, str]], existing: Sequence[Tuple[str, str]] = ()
) -> List[Tuple[str, str]]:
    """The ``(resource, action)`` grid to store for a role.

    While the switch is off, agreement cells in the request are ignored (not offered) and the
    role's existing agreement grants are kept as they are. While on, the request is stored as is.

    Args:
        requested: The validated cells of the create or update request.
        existing: The role's current cells (empty for a new role).

    Returns:
        ``requested`` unchanged while on; while off, the cells to store without duplicates, in a
        stable order.
    """
    if agreements_enabled():
        return list(requested)
    pairs = [pair for pair in requested if pair[0] != AGREEMENT_RESOURCE]
    pairs += [pair for pair in existing if pair[0] == AGREEMENT_RESOURCE]
    return sorted(set(pairs))
