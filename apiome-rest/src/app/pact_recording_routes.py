"""Standing CI recording and the "pact got looser" policy — PFX-9.6 (#7324).

A consumer's CI keeps its pact current by running ``apiome pact record --publish -- <tests>``
against the hosted mock on every build. What a recorded pact does next is set per mocked version
and consumer (:mod:`app.pact_recording`):

* ``POST …/pact-broker/pacts/record`` — apply the policy to one recorded pact: publish it (through
  the publish route's path), hold it for review, or skip it; always with the reason. Under the
  broker base URL, so ``apiome pact record`` reaches it with ``PACT_BROKER_BASE_URL``; catalogued as
  an Apiome addition. Requires ``pacts:create``.
* ``GET`` / ``PUT …/pact-recording/settings`` — the policy of one mock and consumer and its last run
  (``pacts:view`` / ``pacts:edit``).
* ``GET …/pact-recording/held`` and ``GET …/pact-recording/held/{id}`` — pacts held for review
  (``pacts:view``); ``POST …/held/{id}/approve`` publishes exactly the held document
  (``pacts:create``); ``POST …/held/{id}/discard`` decides not to, keeping the row (``pacts:edit``).

The tenant is always the authenticated one, never the URL's. An unknown field is refused (422).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from .auth import validate_authentication
from .consumer_contract_store import actor_from_auth
from .database import db
from .pact_audit import audited_write
from .pact_broker_auth import validate_broker_authentication
from .pact_broker_routes import _base_url, _enforce_publish_budget, _http_error
from .pact_capture import MAX_NAME_CHARS, name_problem
from .pact_capture_store import CaptureNotFoundError
from .pact_publication import PactPublicationError
from .pact_recording import Policy
from .pact_recording_service import RecordingError, approve_held, held_detail, run_recording
from .pact_recording_store import (
    HeldPactError,
    count_held,
    discard_held,
    list_held,
    mock_version,
    read_setting,
    save_setting,
)
from .pacticipant import PacticipantValidationError
from .permissions import Action, Resource, enforce_permission, has_permission

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["pact-broker"])

_BASE = "/{tenant_slug}/pact-recording"

#: :data:`app.pact_recording.PUBLISH_WHEN` and :data:`~app.pact_recording.IF_LOOSER` as types
#: (``tests/test_pact_recording.py`` holds them equal).
PublishWhen = Literal["tests-pass", "always"]
IfLooser = Literal["publish-notify", "hold"]

_Tag = Annotated[str, StringConstraints(min_length=1, max_length=200)]


# ---------------------------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------------------------


class _MockAndConsumer(BaseModel):
    """A mocked version and a consumer."""

    model_config = ConfigDict(extra="forbid")

    project: str = Field(min_length=1, max_length=200, description="Slug of the mocked project.")
    version: str = Field(min_length=1, max_length=200, description="Version label of the mocked API.")
    consumer: str = Field(min_length=1, max_length=MAX_NAME_CHARS, description="The consumer, as its pacts name it.")

    @field_validator("consumer")
    @classmethod
    def _consumer(cls, value: str) -> str:
        problem = name_problem(value, "consumer")
        if problem:
            raise ValueError(problem)
        return value


class PactRecordingSettingSave(_MockAndConsumer):
    """The policy to save for one mock and consumer."""

    publish_when: PublishWhen = Field(
        description="`tests-pass`: publish only when the tests passed; `always`: publish whatever they did."
    )
    if_looser: IfLooser = Field(
        description=(
            "When the pact no longer expects an interaction or field the previous one did: `publish-notify` "
            "publishes it and tells the provider's and consumer's owners; `hold` keeps it for review."
        )
    )


class PactRecordingLastRun(BaseModel):
    """The last run recorded for the mock and consumer."""

    model_config = ConfigDict(extra="allow")

    outcome: str = Field(description="`published`, `held` or `skipped`.")
    reason: str
    consumer_version: str
    branch: Optional[str] = None
    provider: Optional[str] = None
    interactions: int = 0
    change: str = Field(description="`first`, `unchanged`, `changed` or `looser`.")
    tests_passed: bool = True
    held_id: Optional[str] = None


class PactRecordingSetting(BaseModel):
    """The policy of one mock and consumer."""

    project: str
    version: str
    consumer: str
    publish_when: PublishWhen
    if_looser: IfLooser
    saved: bool = Field(description="False while the defaults apply (nobody saved a policy).")
    saved_at: Optional[datetime] = None
    updated_by_label: Optional[str] = None
    last_run: Optional[PactRecordingLastRun] = None
    last_run_at: Optional[datetime] = None
    can_edit: bool = Field(description="Whether the caller may change it (`pacts:edit`).")


class PactRecordBody(BaseModel):
    """One recorded pact and the test run behind it."""

    model_config = ConfigDict(extra="forbid")

    session: str = Field(
        min_length=1,
        max_length=64,
        description="The capture session the pact was generated from; it names the mock, consumer and version.",
    )
    pact: Dict[str, Any] = Field(description="The generated Pact document (`POST …/pacts/generate`'s `pact`).")
    tests_passed: bool = Field(description="Whether the wrapped test command passed.")
    test_exit_code: Optional[int] = Field(default=None, description="Its exit code, for the reason.")
    branch: Optional[str] = Field(default=None, max_length=200, description="The consumer build's branch.")
    tags: List[_Tag] = Field(default_factory=list, max_length=20, description="Tags for the consumer version.")
    build_url: Optional[str] = Field(default=None, max_length=2000, description="http(s) URL of the CI build.")


class PactHeld(BaseModel):
    """A pact held for review."""

    id: str
    project: str
    version: str
    consumer: str
    provider: str
    consumer_version: str
    branch: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    build_url: Optional[str] = None
    sha: str = Field(description="The pact version it becomes when published.")
    interaction_count: int
    changes: Dict[str, Any] = Field(
        description="What changed since the previous pact: `added`, `removed`, `changed`, `unchanged`, `looser`."
    )
    previous_consumer_version: Optional[str] = None
    status: Literal["held", "published", "discarded"]
    held_by_label: Optional[str] = None
    held_at: datetime
    decided_by_label: Optional[str] = None
    decided_at: Optional[datetime] = None
    decision_note: Optional[str] = None


class PactHeldDetail(PactHeld):
    """A held pact with its document."""

    pact: Dict[str, Any] = Field(description="The document approving publishes, exactly.")


class PactHeldList(BaseModel):
    """Held pacts, newest first."""

    held: List[PactHeld]
    held_count: int = Field(description="How many of the workspace's pacts wait for review (any filter aside).")


class PactHeldDiscardBody(BaseModel):
    """Why the held pact is not published."""

    model_config = ConfigDict(extra="forbid")

    note: Optional[str] = Field(default=None, max_length=1000)


class PactHeldApproval(BaseModel):
    """A held pact, published."""

    held: PactHeld
    publish: Dict[str, Any] = Field(description="The publish result, as `POST …/contracts/publish` answers it.")


# ---------------------------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------------------------


def _tenant_id(auth_data: Dict[str, Any]) -> str:
    """The authenticated tenant id, or a 403."""
    tenant_id = auth_data.get("tenant_id")
    if not tenant_id:
        raise HTTPException(status_code=403, detail="No tenant context for this credential.")
    return str(tenant_id)


def _not_found(exc: CaptureNotFoundError) -> HTTPException:
    return HTTPException(status_code=404, detail={"code": exc.code, "message": str(exc)})


def _held_error(exc: HeldPactError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)})


def _setting(tenant_id: str, body: _MockAndConsumer, *, can_edit: bool) -> PactRecordingSetting:
    try:
        mock = mock_version(db.execute_query, tenant_id, body.project, body.version)
    except CaptureNotFoundError as exc:
        raise _not_found(exc) from exc
    return PactRecordingSetting(**read_setting(db.execute_query, tenant_id, mock, body.consumer), can_edit=can_edit)


# ---------------------------------------------------------------------------------------------
# Record
# ---------------------------------------------------------------------------------------------


@router.post(
    "/{tenant_slug}/pact-broker/pacts/record",
    summary="Publish, hold or skip a pact recorded in CI",
    description=(
        "Apply the mock's standing recording policy to one pact `apiome pact record --publish` generated from a "
        "capture session. The session names the mocked version, the consumer and the consumer version; the "
        "policy of that version and consumer (`GET …/pact-recording/settings`) decides:\n\n"
        "1. **Publish when.** Under `tests-pass` (the default) a run whose tests failed publishes nothing "
        "(`outcome: skipped`); under `always` it publishes anyway.\n"
        "2. **If the pact got looser.** The pact is compared with the consumer's latest published pact for the "
        "provider (the generator's diff: interactions and response fields no longer expected). When it got "
        "looser, `publish-notify` (the default) publishes it and tells the provider's and the consumer's owner "
        "teams (`notified`); `hold` stores the document for review instead (`outcome: held`, `held`), where "
        "approving publishes exactly that document.\n"
        "3. Anything else is published through the same path as `POST …/contracts/publish` (webhooks, commit "
        "statuses, comparisons), and `publish` is that route's answer.\n\n"
        "`reason` says why in one sentence, whatever the outcome. The run is kept as the setting's `last_run`.\n\n"
        "Requires `pacts:create`. Not a Pact Broker endpoint."
    ),
    responses={
        404: {"description": "`capture-session-not-found`: unknown, expired or another workspace's session."},
        409: {"description": "The consumer version already has a different pact for the provider."},
        422: {
            "description": (
                "`pact-invalid` (with a pointer), `pact-record-provider-missing`, or an invalid body (an unknown "
                "field)."
            )
        },
        429: {"description": "Over the workspace's publish budget; see `Retry-After`."},
    },
)
@audited_write("pacts.recording.run", "pact-broker/pacts/record")
def record_pact(
    tenant_slug: str,
    request: Request,
    body: PactRecordBody,
    auth_data: Dict[str, Any] = Depends(validate_broker_authentication),
) -> Dict[str, Any]:
    """Apply the recording policy to one pact.

    Returns:
        ``outcome``, ``reason``, ``looser``, ``change``, ``changes``, ``previous_consumer_version``,
        ``consumer``, ``consumer_version``, ``provider``, ``sha``, ``interactions``, ``setting``,
        ``held``, ``publish``, ``notified``.

    Raises:
        HTTPException: 403 without ``pacts:create``; 404 for an unknown session; 409 / 422 for a refused
            publish or an invalid pact; 429 over the budget.
    """
    user_id = enforce_permission(db, auth_data, Resource.PACTS, Action.CREATE, target="pact-broker/pacts/record")
    tenant_id = _tenant_id(auth_data)
    _enforce_publish_budget(tenant_id)
    try:
        return run_recording(
            db,
            tenant_id,
            tenant_slug,
            _base_url(request, tenant_slug),
            session_id=body.session,
            pact=body.pact,
            tests_passed=body.tests_passed,
            test_exit_code=body.test_exit_code,
            branch=body.branch,
            tags=body.tags,
            build_url=body.build_url,
            actor=actor_from_auth(auth_data, user_id),
        )
    except CaptureNotFoundError as exc:
        raise _not_found(exc) from exc
    except RecordingError as exc:
        raise HTTPException(
            status_code=422, detail={"code": exc.code, "message": str(exc), "pointer": exc.pointer}
        ) from exc
    except (PactPublicationError, PacticipantValidationError) as exc:
        raise _http_error(exc) from exc


# ---------------------------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------------------------


@router.get(
    f"{_BASE}/settings",
    response_model=PactRecordingSetting,
    summary="Read the standing recording policy of a mock and consumer",
    description=(
        "What a pact recorded in CI for this mocked version and consumer does next — *Publish when* "
        "(`tests-pass` / `always`) and *If the pact got looser* (`publish-notify` / `hold`) — and the last run. "
        "With nothing saved, the defaults (`tests-pass`, `publish-notify`) and `saved: false`.\n\n"
        "Requires `pacts:view`."
    ),
    responses={404: {"description": "`capture-version-not-found`: the version is not the workspace's."}},
)
def read_recording_setting(
    tenant_slug: str,
    project: str = Query(min_length=1, max_length=200),
    version: str = Query(min_length=1, max_length=200),
    consumer: str = Query(min_length=1, max_length=MAX_NAME_CHARS),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> PactRecordingSetting:
    """Read one policy.

    Raises:
        HTTPException: 403 without ``pacts:view``; 404 for an unknown version; 422 for a bad consumer name.
    """
    enforce_permission(db, auth_data, Resource.PACTS, Action.VIEW)
    _ = tenant_slug
    problem = name_problem(consumer, "consumer")
    if problem:
        raise HTTPException(status_code=422, detail={"code": "pact-record-consumer-invalid", "message": problem})
    tenant_id = _tenant_id(auth_data)
    can_edit = has_permission(db, auth_data, Resource.PACTS, Action.EDIT)
    return _setting(
        tenant_id,
        _MockAndConsumer.model_construct(project=project, version=version, consumer=consumer),
        can_edit=can_edit,
    )


@router.put(
    f"{_BASE}/settings",
    response_model=PactRecordingSetting,
    summary="Save the standing recording policy of a mock and consumer",
    description=(
        "Set *Publish when* and *If the pact got looser* for one mocked version and consumer. It applies to the "
        "next run; pacts already held stay held. Audited as `pacts.recording.settings`.\n\nRequires `pacts:edit`."
    ),
    responses={404: {"description": "`capture-version-not-found`: the version is not the workspace's."}},
)
def save_recording_setting(
    tenant_slug: str,
    body: PactRecordingSettingSave,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> PactRecordingSetting:
    """Save one policy.

    Raises:
        HTTPException: 403 without ``pacts:edit``; 404 for an unknown version; 422 for an unknown field or value.
    """
    user_id = enforce_permission(db, auth_data, Resource.PACTS, Action.EDIT, target="pact-recording/settings")
    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    try:
        mock = mock_version(db.execute_query, tenant_id, body.project, body.version)
    except CaptureNotFoundError as exc:
        raise _not_found(exc) from exc
    saved = save_setting(
        db,
        tenant_id,
        mock,
        body.consumer,
        Policy(publish_when=body.publish_when, if_looser=body.if_looser),
        actor=actor_from_auth(auth_data, user_id),
    )
    return PactRecordingSetting(**saved, can_edit=True)


# ---------------------------------------------------------------------------------------------
# Held pacts
# ---------------------------------------------------------------------------------------------


@router.get(
    f"{_BASE}/held",
    response_model=PactHeldList,
    summary="List pacts held for review",
    description=(
        "Pacts recorded in CI that got looser under a `hold` policy, newest first. `status` filters (`held` by "
        "default; `all` for every status); `held_count` always counts those still waiting.\n\nRequires `pacts:view`."
    ),
)
def list_held_pacts(
    tenant_slug: str,
    status: Literal["held", "published", "discarded", "all"] = Query("held"),
    limit: int = Query(50, ge=1, le=200),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> PactHeldList:
    """List held pacts.

    Raises:
        HTTPException: 403 without ``pacts:view``.
    """
    enforce_permission(db, auth_data, Resource.PACTS, Action.VIEW)
    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    rows = list_held(db.execute_query, tenant_id, status=None if status == "all" else status, limit=limit)
    return PactHeldList(held=[PactHeld(**row) for row in rows], held_count=count_held(db.execute_query, tenant_id))


@router.get(
    f"{_BASE}/held/{{held_id}}",
    response_model=PactHeldDetail,
    summary="Read a held pact",
    description="One held pact with the document approving it publishes.\n\nRequires `pacts:view`.",
    responses={404: {"description": "`pact-held-not-found`."}},
)
def read_held_pact(
    tenant_slug: str,
    held_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> PactHeldDetail:
    """Read one held pact.

    Raises:
        HTTPException: 403 without ``pacts:view``; 404 for an unknown or other workspace's pact.
    """
    enforce_permission(db, auth_data, Resource.PACTS, Action.VIEW)
    _ = tenant_slug
    try:
        return PactHeldDetail(**held_detail(db, _tenant_id(auth_data), held_id))
    except HeldPactError as exc:
        raise _held_error(exc) from exc


@router.post(
    f"{_BASE}/held/{{held_id}}/approve",
    response_model=PactHeldApproval,
    summary="Publish a held pact",
    description=(
        "Publish exactly the held document for the consumer version it was recorded for (its branch, tags and "
        "build), through the same path as `POST …/contracts/publish`. The pact is then `published`; if the "
        "publish is refused it stays held. Audited as `pacts.held.approve`.\n\nRequires `pacts:create`."
    ),
    responses={
        404: {"description": "`pact-held-not-found`."},
        409: {
            "description": (
                "`pact-held-already-decided`, or the consumer version already has a different pact for the provider."
            )
        },
    },
)
@audited_write("pacts.held.approve", "pact-recording/held/{held_id}")
def approve_held_pact(
    tenant_slug: str,
    held_id: str,
    request: Request,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> PactHeldApproval:
    """Publish one held pact.

    Raises:
        HTTPException: 403 without ``pacts:create``; 404 unknown; 409 already decided or a conflicting pact;
            429 over the publish budget.
    """
    user_id = enforce_permission(db, auth_data, Resource.PACTS, Action.CREATE, target=f"pact-recording/held/{held_id}")
    tenant_id = _tenant_id(auth_data)
    _enforce_publish_budget(tenant_id)
    try:
        answer = approve_held(
            db,
            tenant_id,
            tenant_slug,
            _base_url(request, tenant_slug),
            held_id,
            actor=actor_from_auth(auth_data, user_id),
        )
    except HeldPactError as exc:
        raise _held_error(exc) from exc
    except (PactPublicationError, PacticipantValidationError) as exc:
        raise _http_error(exc) from exc
    return PactHeldApproval(held=PactHeld(**answer["held"]), publish=answer["publish"])


@router.post(
    f"{_BASE}/held/{{held_id}}/discard",
    response_model=PactHeld,
    summary="Discard a held pact",
    description=(
        "Decide not to publish a held pact. It is kept, marked `discarded`, with the note. Audited as "
        "`pacts.held.discard`.\n\nRequires `pacts:edit`."
    ),
    responses={404: {"description": "`pact-held-not-found`."}, 409: {"description": "`pact-held-already-decided`."}},
)
def discard_held_pact(
    tenant_slug: str,
    held_id: str,
    body: PactHeldDiscardBody,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> PactHeld:
    """Discard one held pact.

    Raises:
        HTTPException: 403 without ``pacts:edit``; 404 unknown; 409 already decided.
    """
    user_id = enforce_permission(db, auth_data, Resource.PACTS, Action.EDIT, target=f"pact-recording/held/{held_id}")
    _ = tenant_slug
    try:
        row = discard_held(
            db, _tenant_id(auth_data), held_id, note=body.note, actor=actor_from_auth(auth_data, user_id)
        )
    except HeldPactError as exc:
        raise _held_error(exc) from exc
    return PactHeld(**row)
