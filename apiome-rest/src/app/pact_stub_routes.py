"""``/v1/tenants/{tenant_slug}/pact-stubs`` — serve pacts as a mock, PFX-9.7 (#7325).

A pact stub is a hosted mock that answers with what a provider's published pacts promise, served
by apiome-mock at ``/{tenant}/~pacts/{provider}/{name}/…`` (:mod:`app.pact_stub`). These routes
manage stubs and say what each serves:

* ``GET …/pact-stubs`` — the workspace's stubs, optionally of one provider (``pacts:view``);
* ``GET …/pact-stubs/{provider}/{name}`` — one stub and its **report**: the pacts its sources choose
  now, every interaction it answers, everything it does not with the reason (``pacts:view``);
* ``PUT …/pact-stubs/{provider}/{name}`` — create or replace a stub (``pacts:create``), audited as
  ``pacts.stub.save``;
* ``DELETE …/pact-stubs/{provider}/{name}`` — delete it; its URL stops answering (``pacts:delete``),
  audited as ``pacts.stub.delete``.

The mock compiles a stub on its first request and keeps it in memory; a change to the stub or to the
pacts, branches and deployments it is compiled from rebuilds it (V464's NOTIFY triggers), so serving
reads nothing from the database. The tenant is always the authenticated one, never the URL's. An
unknown field is refused (422).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from .auth import validate_authentication
from .consumer_contract_store import actor_from_auth
from .database import db
from .pact_broker_routes import _http_error
from .pact_capture_store import CaptureNotFoundError
from .pact_recording_store import mock_version
from .pact_stub import MAX_SOURCES, StubSource, StubSourceError, name_problem, parse_source, source_token
from .pact_stub_store import (
    StubNotFoundError,
    delete_stub,
    fallback_needs_mock,
    list_stubs,
    read_stub,
    save_stub,
    stub_report,
)
from .pacticipant import PacticipantRecord, PacticipantValidationError
from .pacticipant_store import get_pacticipant
from .permissions import Action, Resource, enforce_permission

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["pact-broker"])

_BASE = "/{tenant_slug}/pact-stubs"

#: :data:`app.pact_stub.FALLBACKS` as a type (``tests/test_pact_stub_routes.py`` holds them equal).
Fallback = Literal["spec", "not-implemented"]


# ---------------------------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------------------------


class PactStubMock(BaseModel):
    """The spec mock a stub falls back to: a project and one of its versions."""

    model_config = ConfigDict(extra="forbid")

    project: str = Field(min_length=1, max_length=200, description="Slug of the project.")
    version: str = Field(min_length=1, max_length=200, description="Version label.")


class PactStubSource(BaseModel):
    """Which pacts a stub serves."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["main", "deployed", "version"] = Field(
        description=(
            "`main`: each consumer's latest pact from its main branch; `deployed`: every consumer version deployed "
            "(to `environment`, or anywhere); `version`: one consumer version."
        )
    )
    environment: Optional[str] = Field(default=None, max_length=200, description="For `deployed`: the environment.")
    consumer: Optional[str] = Field(default=None, max_length=200, description="For `version`: the consumer.")
    version: Optional[str] = Field(default=None, max_length=200, description="For `version`: the consumer version.")


class PactStubSave(BaseModel):
    """``PUT …/pact-stubs/{provider}/{name}``."""

    model_config = ConfigDict(extra="forbid")

    sources: List[PactStubSource] = Field(min_length=1, max_length=MAX_SOURCES, description="The pacts to serve.")
    fallback: Fallback = Field(
        default="spec",
        description=(
            "What answers a request no interaction matches: the spec mock (`spec`) or a 501 (`not-implemented`)."
        ),
    )
    fallback_mock: Optional[PactStubMock] = Field(
        default=None, description="The spec mock to answer from; required with `fallback: spec`."
    )


class PactStub(BaseModel):
    """A stub."""

    id: str
    provider: str = Field(description="The provider's name.")
    provider_slug: str
    name: str = Field(description="The last segment of the stub's URL.")
    sources: List[PactStubSource]
    source_tokens: List[str] = Field(description="The sources as `apiome pact stub --pacts` writes them.")
    source_labels: List[str] = Field(description="The sources as a person reads them.")
    fallback: Fallback
    fallback_mock: Optional[PactStubMock] = Field(
        default=None, description="`null` when not set, or when the version was deleted (the stub then answers 501)."
    )
    path: str = Field(description="`/{tenant}/~pacts/{provider}/{name}` on the mock host.")
    url: str = Field(description="The stub's base URL: append the API path.")
    created_at: datetime
    updated_at: datetime
    updated_by_label: Optional[str] = None


class PactStubList(BaseModel):
    """The workspace's stubs."""

    stubs: List[PactStub]


class PactStubReportPact(BaseModel):
    """A pact a stub serves."""

    consumer: str
    consumer_version: str
    sha: str
    interactions: int = Field(description="Interactions of this pact the stub answers.")
    sources: List[str] = Field(description="The sources that chose it.")


class PactStubReportInteraction(BaseModel):
    """An interaction a stub answers."""

    consumer: str
    consumer_version: str
    description: str
    method: str
    path: str
    status: int
    states: List[str] = Field(description="Provider states; send one as `X-Mock-Scenario` to be answered in it.")


class PactStubSkipped(BaseModel):
    """Something a stub does not serve, with the reason."""

    reason: str
    source: Optional[str] = Field(default=None, description="A source that chose no pact.")
    consumer: Optional[str] = None
    consumer_version: Optional[str] = None
    description: Optional[str] = None
    pointer: Optional[str] = Field(default=None, description="JSON Pointer of the interaction in its pact.")


class PactStubReport(BaseModel):
    """What a stub serves right now."""

    pacts: List[PactStubReportPact]
    interactions: List[PactStubReportInteraction]
    skipped: List[PactStubSkipped] = Field(description="Never silently dropped: each item says why.")
    notes: List[str]
    scenarios: List[str] = Field(description="Every provider state an interaction was recorded in.")


class PactStubDetail(PactStub):
    """A stub and its report."""

    report: PactStubReport
    created: Optional[bool] = Field(default=None, description="On `PUT`: whether the stub is new.")


# ---------------------------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------------------------


def _tenant_id(auth_data: Dict[str, Any]) -> str:
    """The authenticated tenant id, or a 403."""
    tenant_id = auth_data.get("tenant_id")
    if not tenant_id:
        raise HTTPException(status_code=403, detail="No tenant context for this credential.")
    return str(tenant_id)


def _refuse(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _provider(tenant_id: str, provider: str) -> PacticipantRecord:
    try:
        return get_pacticipant(db, tenant_id, provider)
    except PacticipantValidationError as exc:
        raise _http_error(exc) from exc


def _detail(stub: Dict[str, Any], provider: PacticipantRecord, created: Optional[bool] = None) -> PactStubDetail:
    sources = [parse_source(item) for item in stub["sources"]]
    return PactStubDetail(
        **stub, report=PactStubReport(**stub_report(db.execute_query, provider, sources)), created=created
    )


def _sources(body: PactStubSave) -> List[StubSource]:
    sources: List[StubSource] = []
    for index, item in enumerate(body.sources):
        try:
            source = parse_source(item.model_dump(exclude_none=True))
        except StubSourceError as exc:
            raise _refuse(422, "pact-stub-source-invalid", f"Source {index + 1}: {exc}") from exc
        if source in sources:
            raise _refuse(
                422, "pact-stub-source-invalid", f"Source {index + 1} ({source_token(source)}) is given twice."
            )
        sources.append(source)
    return sources


# ---------------------------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------------------------


@router.get(
    _BASE,
    response_model=PactStubList,
    summary="List pact stubs",
    description="The workspace's pact stubs, newest change first; `provider` narrows to one.\n\nRequires `pacts:view`.",
    responses={404: {"description": "`pacticipant-not-found`: an unknown provider."}},
)
def list_pact_stubs(
    tenant_slug: str,
    provider: Optional[str] = Query(None, max_length=200, description="The provider, by handle, id or name."),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> PactStubList:
    """List stubs.

    Raises:
        HTTPException: 403 without ``pacts:view``; 404 for an unknown provider.
    """
    enforce_permission(db, auth_data, Resource.PACTS, Action.VIEW)
    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    provider_id = _provider(tenant_id, provider).id if provider else None
    return PactStubList(stubs=[PactStub(**row) for row in list_stubs(db.execute_query, tenant_id, provider_id)])


@router.get(
    f"{_BASE}/{{provider}}/{{name}}",
    response_model=PactStubDetail,
    summary="Read a pact stub and what it serves",
    description=(
        "One stub and its report: the pacts its sources choose now, every interaction it answers (with the provider "
        "states to send as `X-Mock-Scenario`), and everything it does not serve with the reason.\n\nRequires "
        "`pacts:view`."
    ),
    responses={404: {"description": "`pacticipant-not-found` or `pact-stub-not-found`."}},
)
def read_pact_stub(
    tenant_slug: str,
    provider: str,
    name: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> PactStubDetail:
    """Read one stub.

    Raises:
        HTTPException: 403 without ``pacts:view``; 404 for an unknown provider or stub.
    """
    enforce_permission(db, auth_data, Resource.PACTS, Action.VIEW)
    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    record = _provider(tenant_id, provider)
    try:
        stub = read_stub(db.execute_query, tenant_id, record.id, name)
    except StubNotFoundError as exc:
        raise _refuse(404, exc.code, str(exc)) from exc
    return _detail(stub, record)


@router.put(
    f"{_BASE}/{{provider}}/{{name}}",
    response_model=PactStubDetail,
    summary="Create or replace a pact stub",
    description=(
        "Serve a provider's pacts as a mock at `{mock}/{tenant}/~pacts/{provider}/{name}/…`. `sources` chooses the "
        "pacts (each consumer's latest from its main branch, whatever is deployed, or one consumer version); a "
        "request no interaction matches is answered by `fallback_mock` (`fallback: spec`) or with a 501. The mock "
        "rebuilds the stub when the stub or its pacts change. Audited as `pacts.stub.save`.\n\nRequires "
        "`pacts:create`."
    ),
    responses={
        404: {"description": "`pacticipant-not-found`, or `capture-version-not-found` for the fallback mock."},
        422: {
            "description": (
                "`pact-stub-name-invalid`, `pact-stub-source-invalid`, or `pact-stub-fallback-mock-required` (a spec "
                "fallback with no mock); or an unknown field."
            )
        },
    },
)
def save_pact_stub(
    tenant_slug: str,
    provider: str,
    name: str,
    body: PactStubSave,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> PactStubDetail:
    """Create or replace one stub.

    Raises:
        HTTPException: 403 without ``pacts:create``; 404 for an unknown provider or fallback mock; 422 for a bad
            name, source or fallback.
    """
    user_id = enforce_permission(db, auth_data, Resource.PACTS, Action.CREATE, target=f"pact-stubs/{provider}/{name}")
    _ = tenant_slug
    problem = name_problem(name)
    if problem:
        raise _refuse(422, "pact-stub-name-invalid", problem)
    sources = _sources(body)
    tenant_id = _tenant_id(auth_data)
    record = _provider(tenant_id, provider)
    mock = None
    if body.fallback_mock is not None:
        try:
            mock = mock_version(db.execute_query, tenant_id, body.fallback_mock.project, body.fallback_mock.version)
        except CaptureNotFoundError as exc:
            raise _refuse(404, exc.code, str(exc)) from exc
    if fallback_needs_mock(body.fallback, mock):
        raise _refuse(
            422,
            "pact-stub-fallback-mock-required",
            "Answering from the spec needs the spec mock: give fallback_mock (a project and a version), or fall back "
            "to not-implemented.",
        )
    stub, created = save_stub(
        db, tenant_id, record, name, sources, body.fallback, mock, actor=actor_from_auth(auth_data, user_id)
    )
    return _detail(stub, record, created)


@router.delete(
    f"{_BASE}/{{provider}}/{{name}}",
    status_code=204,
    summary="Delete a pact stub",
    description=(
        "Stop serving a stub; its URL answers 404 from then on. Audited as `pacts.stub.delete`.\n\n"
        "Requires `pacts:delete`."
    ),
    responses={404: {"description": "`pacticipant-not-found` or `pact-stub-not-found`."}},
)
def delete_pact_stub(
    tenant_slug: str,
    provider: str,
    name: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Response:
    """Delete one stub.

    Raises:
        HTTPException: 403 without ``pacts:delete``; 404 for an unknown provider or stub.
    """
    user_id = enforce_permission(db, auth_data, Resource.PACTS, Action.DELETE, target=f"pact-stubs/{provider}/{name}")
    _ = tenant_slug
    tenant_id = _tenant_id(auth_data)
    record = _provider(tenant_id, provider)
    try:
        delete_stub(db, tenant_id, record, name, actor=actor_from_auth(auth_data, user_id))
    except StubNotFoundError as exc:
        raise _refuse(404, exc.code, str(exc)) from exc
    return Response(status_code=204)
