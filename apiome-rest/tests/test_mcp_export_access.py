"""Who may export over MCP, and which revisions — RCM-8 (#7639).

Regression tests for the MCP export routes (``POST /v1/internal/mcp/export/targets`` and ``…/run``), which
used to trust the tenant alone and export any revision of an in-scope project:

* the key is re-read from ``keyId`` and its owner needs ``versions:view``;
* only a published, enabled, non-deleted revision resolves — a draft answers ``404 mcp-export-unknown-spec``
  and ``version`` omitted means the latest *published* revision, never a newer draft;
* an export of a private revision writes one ``mcp_access_audit`` row;
* a ``jobId`` is collected only when it is tied to one published revision, and every answer names the
  job's artifact so the MCP server can check the key's scope in every state.

The database is a fake that answers by statement; the emitter registry and job engine are real.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import mcp_export_access
from app.canonical_model import ApiIdentity, ApiParadigm, CanonicalApi, Operation, OperationKind, Service
from app.config import settings
from app.export_job_engine import ExportJobStartRequest, _jobs, schedule_export_job
from app.export_source import ExportSource
from app.main import app
from app.mcp_export_access import (
    CODE_JOB_UNKNOWN,
    CODE_KEY_NO_OWNER,
    CODE_KEY_UNKNOWN,
    CODE_UNKNOWN_SPEC,
    PublishedRevision,
    job_revision,
    key_auth_data,
    record_private_read,
    require_export_access,
    resolve_published_revision,
)
from tests.test_mcp_export_routes import TOKEN  # the shared fake internal service token

client = TestClient(app)

TENANT = "550e8400-e29b-41d4-a716-446655440000"
OTHER_TENANT = "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d"
HEADERS = {"X-Internal-Service-Token": TOKEN}
KEY = "6f1c2b9e-0a4d-4e3b-9c1d-2a7e5f8b3c40"
OWNER = "11111111-2222-3333-4444-555555555555"
ARTIFACT = "0b6f3c1e-5d2a-4f8e-9a7b-1c3d5e7f9a20"
PUBLISHED = "7d2e4f60-1a3b-4c5d-8e9f-0a1b2c3d4e5f"
DRAFT = "3c4d5e6f-7a8b-4c9d-8e0f-1a2b3c4d5e6f"


class FakeDb:
    """Answers the statements :mod:`app.mcp_export_access` runs, by the table they read.

    Attributes:
        key_rows: What the ``mcp_api_keys`` read returns.
        revision_rows: What the published-revision read returns (the SQL filters drafts out).
        allowed: Whether the key's owner holds the permission asked for.
        writes: Every ``_execute_write`` call, as ``(sql, params)``.
        revision_queries: Every published-revision read, as ``(sql, params)``.
    """

    def __init__(self) -> None:
        self.key_rows: List[Dict[str, Any]] = [{"created_by": OWNER, "label": "agent"}]
        self.revision_rows: List[Dict[str, Any]] = [
            {"id": PUBLISHED, "project_id": ARTIFACT, "visibility": "public"}
        ]
        self.allowed = True
        self.writes: List[Any] = []
        self.revision_queries: List[Any] = []
        self.permissions: List[Any] = []

    def execute_query(self, sql: str, params: Any = None) -> List[Dict[str, Any]]:
        if "mcp_api_keys" in sql:
            return list(self.key_rows)
        if "apiome.versions" in sql:
            self.revision_queries.append((sql, params))
            return list(self.revision_rows)
        return []

    def _execute_write(self, sql: str, params: Any = None) -> int:
        self.writes.append((sql, params))
        return 1

    def user_has_permission(self, tenant_id: str, user_id: str, resource: str, action: str) -> bool:
        self.permissions.append((tenant_id, user_id, resource, action))
        return self.allowed

    def __getattr__(self, name: str) -> Any:  # the denial audit and anything else: a no-op
        return MagicMock()


def _source(revision: str = PUBLISHED) -> ExportSource:
    op = Operation(key="GET /widgets", name="listWidgets", kind=OperationKind.QUERY)
    api = CanonicalApi(paradigm=ApiParadigm.REST, format="openapi-3.1", identity=ApiIdentity(name="widgets"),
                       services=[Service(key="widgets", name="widgets", operations=[op])], types=[])
    return ExportSource(api=api, artifact_id=ARTIFACT, version_record_id=revision, version_label="1.0.0")


@pytest.fixture
def fake_db():
    fake = FakeDb()
    with patch.object(mcp_export_access, "db", fake):
        yield fake


@pytest.fixture
def routes(monkeypatch, fake_db):
    """The real routes over the fake database; ``load`` records which revision each source load asked for."""
    monkeypatch.setattr(settings, "internal_service_token", TOKEN)
    _jobs.clear()
    loads: List[Any] = []

    def _load(tenant_id: str, artifact: str, version: Optional[str] = None) -> ExportSource:
        loads.append((tenant_id, artifact, version))
        return _source(version or DRAFT)  # the UI loader's "latest" is the newer draft

    with patch("app.mcp_export_routes.db.get_tenant_slug_by_id", return_value="acme"), \
            patch("app.export_job_engine.load_export_source", side_effect=_load), \
            patch("app.mcp_export_routes.load_export_source", side_effect=_load):
        yield SimpleNamespace(db=fake_db, loads=loads)
    _jobs.clear()


def _run(body: Dict[str, Any]) -> Any:
    return client.post("/v1/internal/mcp/export/run",
                       json={"tenantId": TENANT, "keyId": KEY, "waitSeconds": 30, **body}, headers=HEADERS)


def _targets(body: Dict[str, Any]) -> Any:
    return client.post("/v1/internal/mcp/export/targets", json={"tenantId": TENANT, "keyId": KEY, **body},
                       headers=HEADERS)


# ---------------------------------------------------------------------------------------------
# The routes (the regression: before RCM-8 these exported drafts for any catalog key)
# ---------------------------------------------------------------------------------------------


def test_a_draft_revision_is_refused_like_an_unknown_spec(routes) -> None:
    routes.db.revision_rows = []  # the revision exists, but is not published
    response = _run({"artifact": ARTIFACT, "version": DRAFT, "target": "openapi"})
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == {"code": CODE_UNKNOWN_SPEC, "message": "Unknown or non-public spec."}
    assert routes.loads == [] and _jobs == {}
    targets = _targets({"artifact": ARTIFACT, "version": DRAFT})
    assert targets.status_code == 404 and targets.json()["detail"]["code"] == CODE_UNKNOWN_SPEC


def test_version_omitted_exports_the_latest_published_revision_not_a_newer_draft(routes) -> None:
    response = _run({"artifact": ARTIFACT, "target": "openapi"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "completed"
    assert body["versionRecordId"] == PUBLISHED and body["artifact"] == ARTIFACT
    # Every load named the published revision — never "latest" (None), which the UI resolves to the draft.
    assert routes.loads and all(version == PUBLISHED for _, _, version in routes.loads)
    sql, params = routes.db.revision_queries[0]
    assert "v.published IS TRUE" in sql and "v.enabled IS TRUE" in sql and "v.deleted_at IS NULL" in sql
    assert params == (ARTIFACT, TENANT)
    targets = _targets({"artifact": ARTIFACT})
    assert targets.status_code == 200 and targets.json()["version_record_id"] == PUBLISHED


def test_the_key_owner_needs_versions_view(routes) -> None:
    routes.db.allowed = False
    response = _run({"artifact": ARTIFACT, "target": "openapi"})
    assert response.status_code == 403
    assert routes.db.permissions == [(TENANT, OWNER, "versions", "view")]
    assert routes.loads == [] and _jobs == {}
    assert _targets({"artifact": ARTIFACT}).status_code == 403


def test_the_key_id_is_required_and_must_be_live(routes) -> None:
    missing = client.post("/v1/internal/mcp/export/run", json={"tenantId": TENANT, "artifact": ARTIFACT,
                                                               "target": "openapi"}, headers=HEADERS)
    assert missing.status_code == 422
    routes.db.key_rows = []
    revoked = _run({"artifact": ARTIFACT, "target": "openapi"})
    assert revoked.status_code == 403 and revoked.json()["detail"]["code"] == CODE_KEY_UNKNOWN


def test_an_export_of_a_private_revision_is_audited(routes) -> None:
    routes.db.revision_rows = [{"id": PUBLISHED, "project_id": ARTIFACT, "visibility": "private"}]
    assert _run({"artifact": ARTIFACT, "target": "openapi"}).status_code == 200
    assert _targets({"artifact": ARTIFACT}).status_code == 200
    audited = [params for sql, params in routes.db.writes if "mcp_access_audit" in sql]
    assert audited == [(KEY, "version.export", PUBLISHED), (KEY, "export.targets", PUBLISHED)]


def test_a_public_revision_writes_no_audit_row(routes) -> None:
    assert _run({"artifact": ARTIFACT, "target": "openapi"}).status_code == 200
    assert routes.db.writes == []


@pytest.mark.asyncio
async def test_a_job_the_ui_started_for_a_draft_is_not_collectable(routes) -> None:
    # The Studio export of "latest" (no version) exports the newer draft.
    accepted = await schedule_export_job("acme", TENANT, ExportJobStartRequest(artifact=ARTIFACT, target="openapi"))
    routes.db.revision_rows = []  # DRAFT is not a published revision
    response = _run({"jobId": accepted.job_id})
    assert response.status_code == 404
    assert response.json()["detail"]["code"] in (CODE_JOB_UNKNOWN, CODE_UNKNOWN_SPEC)


def test_a_collected_job_names_its_artifact_in_every_state(routes) -> None:
    first = _run({"artifact": ARTIFACT, "target": "openapi", "waitSeconds": 0}).json()
    assert first["artifact"] == ARTIFACT  # also while queued / running
    collected = _run({"jobId": first["jobId"], "waitSeconds": 0}).json()
    assert collected["artifact"] == ARTIFACT and collected["versionRecordId"] == PUBLISHED


# ---------------------------------------------------------------------------------------------
# The access module
# ---------------------------------------------------------------------------------------------


def _code(exc: pytest.ExceptionInfo) -> str:
    return exc.value.detail["code"]


def test_key_auth_data_acts_as_the_key_owner(fake_db) -> None:
    auth = key_auth_data(TENANT, KEY)
    assert auth == {"tenant_id": TENANT, "user_id": OWNER, "auth_method": "api_key", "user_name": "MCP key agent"}


def test_key_auth_data_refuses_a_bad_unknown_or_ownerless_key(fake_db) -> None:
    with pytest.raises(HTTPException) as bad:
        key_auth_data(TENANT, "not-a-uuid")
    assert bad.value.status_code == 403 and _code(bad) == CODE_KEY_UNKNOWN
    fake_db.key_rows = []
    with pytest.raises(HTTPException) as unknown:
        key_auth_data(TENANT, KEY)
    assert _code(unknown) == CODE_KEY_UNKNOWN
    fake_db.key_rows = [{"created_by": None, "label": "orphan"}]
    with pytest.raises(HTTPException) as orphan:
        key_auth_data(TENANT, KEY)
    assert _code(orphan) == CODE_KEY_NO_OWNER


def test_require_export_access_checks_versions_view(fake_db) -> None:
    assert require_export_access(TENANT, KEY, ARTIFACT)["user_id"] == OWNER
    fake_db.allowed = False
    with pytest.raises(HTTPException) as denied:
        require_export_access(TENANT, KEY, ARTIFACT)
    assert denied.value.status_code == 403
    assert fake_db.permissions[-1] == (TENANT, OWNER, "versions", "view")


@pytest.mark.parametrize(
    ("version", "clause", "extra"),
    [(None, None, ()), ("  ", None, ()), (PUBLISHED, "AND v.id = %s::uuid", (PUBLISHED,)),
     ("1.0.0", "AND v.version_id = %s", ("1.0.0",))],
)
def test_resolve_published_revision_matches_by_id_label_or_latest(fake_db, version, clause, extra) -> None:
    revision = resolve_published_revision(TENANT, ARTIFACT, version)
    assert revision == PublishedRevision(ARTIFACT, PUBLISHED, "public")
    sql, params = fake_db.revision_queries[-1]
    assert params == (ARTIFACT, TENANT, *extra)
    assert "v.published IS TRUE" in sql and "p.enabled IS TRUE" in sql and "p.deleted_at IS NULL" in sql
    assert "ORDER BY v.published_at DESC" in sql
    if clause:
        assert clause in sql
    else:
        assert "v.id = %s" not in sql and "v.version_id = %s" not in sql


def test_resolve_published_revision_refuses_drafts_and_bad_ids(fake_db) -> None:
    fake_db.revision_rows = []
    with pytest.raises(HTTPException) as draft:
        resolve_published_revision(TENANT, ARTIFACT, DRAFT)
    assert draft.value.status_code == 404 and _code(draft) == CODE_UNKNOWN_SPEC
    queries = len(fake_db.revision_queries)
    for artifact in (None, "", "not-a-uuid"):
        with pytest.raises(HTTPException) as bad:
            resolve_published_revision(TENANT, artifact, None)
        assert _code(bad) == CODE_UNKNOWN_SPEC
    assert len(fake_db.revision_queries) == queries  # refused before any query


def test_record_private_read_writes_only_for_private_revisions(fake_db) -> None:
    record_private_read(KEY, "version.export", PublishedRevision(ARTIFACT, PUBLISHED, "public"))
    assert fake_db.writes == []
    record_private_read(KEY, "version.export", PublishedRevision(ARTIFACT, PUBLISHED, "private"))
    assert len(fake_db.writes) == 1
    sql, params = fake_db.writes[0]
    assert "INSERT INTO apiome.mcp_access_audit" in sql and params == (KEY, "version.export", PUBLISHED)


def test_record_private_read_is_best_effort(fake_db) -> None:
    fake_db._execute_write = MagicMock(side_effect=RuntimeError("db down"))  # type: ignore[method-assign]
    record_private_read(KEY, "version.export", PublishedRevision(ARTIFACT, PUBLISHED, "private"))


def _status(result: Any = None) -> Any:
    return SimpleNamespace(result=result)


def _queued(request: Dict[str, Any], tenant: str = TENANT, kind: str = "export.run") -> Any:
    job = SimpleNamespace(kind=kind, tenant_id=tenant, payload={"request": request})
    return patch("app.job_submit.get_job", return_value=job)


def test_job_revision_reads_the_result_first() -> None:
    result = SimpleNamespace(artifact=ARTIFACT, version_record_id=PUBLISHED)
    assert job_revision(TENANT, "job-1", _status(result)) == (ARTIFACT, PUBLISHED)


def test_job_revision_reads_a_running_job_s_queued_revision_id() -> None:
    with _queued({"artifact": ARTIFACT, "version": PUBLISHED, "target": "openapi"}):
        assert job_revision(TENANT, "job-1", _status()) == (ARTIFACT, PUBLISHED)


@pytest.mark.parametrize(
    "request_body",
    [
        {"artifact": ARTIFACT, "target": "openapi"},  # "latest": the UI's, maybe a draft
        {"artifact": ARTIFACT, "version": "1.0.0", "target": "openapi"},  # a label
        {"artifact": ARTIFACT, "versions": [PUBLISHED], "target": "openapi"},  # a batch
    ],
)
def test_job_revision_refuses_a_running_job_not_tied_to_one_revision(request_body) -> None:
    with _queued(request_body), pytest.raises(HTTPException) as refused:
        job_revision(TENANT, "job-1", _status())
    assert refused.value.status_code == 404 and _code(refused) == CODE_JOB_UNKNOWN


def test_job_revision_refuses_another_tenant_s_or_kind_s_job_and_a_gone_job() -> None:
    request = {"artifact": ARTIFACT, "version": PUBLISHED, "target": "openapi"}
    for queued in (_queued(request, tenant=OTHER_TENANT), _queued(request, kind="lint.run"),
                   patch("app.job_submit.get_job", return_value=None),
                   patch("app.job_submit.get_job", side_effect=RuntimeError("queue down"))):
        with queued, pytest.raises(HTTPException) as refused:
            job_revision(TENANT, "job-1", _status())
        assert _code(refused) == CODE_JOB_UNKNOWN
