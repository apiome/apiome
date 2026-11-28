"""What a pact can be generated from, besides a recorded session — PFX-9.5 (#7323).

Two reads beside ``POST …/pact-broker/pacts/generate``, for the *Pact from a mock* page and for
scripts that build its request:

* ``GET …/pacts/generate/traffic`` — how many captured calls a past-traffic filter holds (one mock
  version, one consumer, a window, a caller), the callers in the window, and the retention;
* ``GET …/pacts/generate/scenarios`` — operations × the version's mock scenarios: what the mock
  answers to each pair, or why the pair cannot be served (:mod:`app.pact_generate_scenarios`).

Both store nothing, need ``pacts:view`` and ``versions:view``, and read inside the credential's
tenant only. They sit under the broker base URL beside ``generate``; neither is a Pact Broker
endpoint and the compatibility catalog lists both as Apiome additions.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from .database import db
from .pact_broker_auth import validate_broker_authentication
from .pact_broker_routes import _tenant_id
from .pact_capture import name_problem
from .pact_capture_store import CaptureNotFoundError
from .pact_generate_scenarios import scenario_matrix
from .pact_generate_sources_store import CALLER_NONE, TrafficFilter, find_version, traffic_summary
from .pact_generate_spec import SpecView
from .pact_generate_store import spec_document
from .permissions import Action, Resource, enforce_permission
from .revision_deprecation import is_uuid_string

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["pact-broker"])

#: A query value the routes refuse.
CODE_INVALID_QUERY = "pact-generate-invalid-query"


def _refuse(pointer: str, message: str) -> HTTPException:
    return HTTPException(status_code=422, detail={"code": CODE_INVALID_QUERY, "message": message, "pointer": pointer})


def _authorize(auth_data: Dict[str, Any]) -> str:
    """Enforce ``pacts:view`` and ``versions:view``; return the tenant."""
    enforce_permission(db, auth_data, Resource.PACTS, Action.VIEW)
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.VIEW)
    return _tenant_id(auth_data)


def _version(tenant_id: str, project: str, version: str) -> Dict[str, Any]:
    try:
        return find_version(db.execute_query, tenant_id, project, version)
    except CaptureNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": exc.code, "message": str(exc)}) from exc


@router.get(
    "/{tenant_slug}/pact-broker/pacts/generate/traffic",
    summary="Count the past traffic a pact can be generated from",
    description=(
        "How many live captured calls one mock version holds for one consumer (any of its versions), in a "
        "window and from a caller: `calls`, `sessions`, `first_call_at`, `last_call_at`. `callers` lists every "
        "caller of the window whatever `caller` says — an API key (`id`, `name`; `name` is null for a deleted "
        "key) or `none` for calls made without one — most calls first, at most 50. `max_calls` is how many one "
        "generation reads (the newest); `retention_days` how long captures are kept. Captured calls carry no "
        "environment label, so the history cannot be narrowed by one.\n\n"
        "Requires `pacts:view` and `versions:view`. Not a Pact Broker endpoint."
    ),
    responses={
        404: {"description": "`capture-version-not-found`: the mock version is not the workspace's."},
        422: {"description": "`pact-generate-invalid-query`: a bad consumer, window or caller."},
    },
)
def get_generate_traffic(
    tenant_slug: str,
    project: str = Query(min_length=1, max_length=200, description="The mocked project's slug."),
    version: str = Query(min_length=1, max_length=200, description="The mocked version's label."),
    consumer: str = Query(min_length=1, max_length=200, description="The consumer the calls were tagged for."),
    since: Optional[datetime] = Query(default=None, description="Only calls captured at or after this instant."),
    until: Optional[datetime] = Query(default=None, description="Only calls captured before this instant."),
    caller: Optional[str] = Query(
        default=None, max_length=64, description="An API key id, or `none` for calls made without one."
    ),
    auth_data: Dict[str, Any] = Depends(validate_broker_authentication),
) -> Dict[str, Any]:
    """Summarise a past-traffic filter.

    Args:
        tenant_slug: The tenant in the URL (the credential's tenant is used).
        project: The mocked project's slug.
        version: The mocked version's label.
        consumer: The consumer.
        since: Window start.
        until: Window end.
        caller: The caller filter.
        auth_data: The authenticated principal.

    Returns:
        The summary (see the route description).

    Raises:
        HTTPException: 403 without a permission; 404 for another workspace's version; 422 for a bad query.
    """
    del tenant_slug  # the tenant comes from the credential
    tenant_id = _authorize(auth_data)
    problem = name_problem(consumer, "consumer")
    if problem:
        raise _refuse("consumer", problem)
    for name, value in (("since", since), ("until", until)):
        if value is not None and value.tzinfo is None:
            raise _refuse(name, f"{name} must carry a time zone, e.g. 2026-11-28T09:00:00Z.")
    if since is not None and until is not None and since >= until:
        raise _refuse("since", "since must be before until.")
    if caller is not None and caller != CALLER_NONE and not is_uuid_string(caller):
        raise _refuse("caller", "caller must be an API key id or 'none'.")
    found = _version(tenant_id, project, version)
    summary = traffic_summary(
        db.execute_query, tenant_id, TrafficFilter(found["version_id"], consumer, since, until, caller)
    )
    return {"project": project, "version": version, "consumer": consumer, "caller": caller, **summary}


@router.get(
    "/{tenant_slug}/pact-broker/pacts/generate/scenarios",
    summary="List the operation × scenario pairs a pact can be built from",
    description=(
        "Every operation of the mocked spec × every scenario the version resolves (the four built-ins, then "
        "the stored ones): for each pair, whether the mock serves it as one fixed answer (`servable`, "
        "`status`, a `note` such as the first of a sequence) or why not (`reason`): the scenario does not "
        "change the operation, answers by rules over the request, renders a template, is marked off-spec, or "
        "answers a status the spec does not declare. `default_scenario` (`happy-path`) answers with the spec's "
        "success response. At most 300 operations are listed (`truncated`, `operations_total`). `spec_reason` "
        "says why there are no operations when the spec cannot be read.\n\n"
        "Send the ticked pairs as `scenarios.pairs` to `POST …/pacts/generate`. "
        "Requires `pacts:view` and `versions:view`. Not a Pact Broker endpoint."
    ),
    responses={404: {"description": "`capture-version-not-found`: the mock version is not the workspace's."}},
)
def get_generate_scenarios(
    tenant_slug: str,
    project: str = Query(min_length=1, max_length=200, description="The mocked project's slug."),
    version: str = Query(min_length=1, max_length=200, description="The mocked version's label."),
    auth_data: Dict[str, Any] = Depends(validate_broker_authentication),
) -> Dict[str, Any]:
    """The operations × scenarios matrix of one mocked version.

    Args:
        tenant_slug: The tenant in the URL (the credential's tenant is used).
        project: The mocked project's slug.
        version: The mocked version's label.
        auth_data: The authenticated principal.

    Returns:
        :func:`app.pact_generate_scenarios.scenario_matrix`, with ``project``, ``version`` and
        ``spec_reason``.

    Raises:
        HTTPException: 403 without a permission; 404 for another workspace's version.
    """
    del tenant_slug  # the tenant comes from the credential
    tenant_id = _authorize(auth_data)
    found = _version(tenant_id, project, version)
    document, spec_reason = spec_document(db, tenant_id, found["version_id"])
    matrix = scenario_matrix(SpecView(document), found["mock_settings"])
    return {"project": project, "version": version, "spec_reason": spec_reason, **matrix}
