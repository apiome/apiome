"""Contract tests for specification import REST surface (#3329)."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.main import app
from app.models import SpecImportJobStatus

client = TestClient(app)

_MOCK_AUTH = {
    "tenant_id": "550e8400-e29b-41d4-a716-446655440000",
    "tenant_slug": "acme",
    "user_id": "660e8400-e29b-41d4-a716-446655440001",
    "auth_method": "jwt",
}


@pytest.fixture(autouse=True)
def _auth_override():
    def _fake_auth(tenant_slug: str):
        return {**_MOCK_AUTH, "tenant_slug": tenant_slug}

    app.dependency_overrides[validate_authentication] = _fake_auth
    app.openapi_schema = None
    yield
    app.dependency_overrides.pop(validate_authentication, None)
    app.openapi_schema = None


@pytest.fixture(autouse=True)
def _clear_spec_import_jobs_between_tests():
    from app import spec_import_engine as sie

    sie._jobs.clear()
    yield
    sie._jobs.clear()


@pytest.fixture
def spec_import_fake_worker(monkeypatch):
    async def _fake(payload: dict) -> dict:
        jid = payload["rest_job_id"]
        md = payload["metadata"]
        return {
            "ok": True,
            "job_id": jid,
            "status": {
                "job_id": jid,
                "state": "completed",
                "percent": 100,
                "events": [],
                "summary": {},
                "result": {
                    "project_id": "550e8400-e29b-41d4-a716-446655440099",
                    "project_slug": md["project"]["slug"],
                    "version_id": md["version"]["version_id"],
                    "version_record_id": "660e8400-e29b-41d4-a716-446655440088",
                },
            },
        }

    monkeypatch.setattr("app.spec_import_engine._worker_runner", _fake)


@pytest.fixture
def spec_import_pending_worker(monkeypatch):
    async def _fake(payload: dict) -> dict:
        jid = payload["rest_job_id"]
        md = payload["metadata"]
        return {
            "ok": True,
            "job_id": jid,
            "status": {
                "job_id": jid,
                "state": "pending-approval",
                "percent": 100,
                "events": [],
                "summary": {},
                "result": {
                    "project_id": "550e8400-e29b-41d4-a716-446655440099",
                    "project_slug": md["project"]["slug"],
                    "version_id": md["version"]["version_id"],
                    "version_record_id": "660e8400-e29b-41d4-a716-446655440088",
                },
            },
        }

    monkeypatch.setattr("app.spec_import_engine._worker_runner", _fake)


def _wait_completed(job_id: str) -> dict:
    for _ in range(200):
        r = client.get(f"/v1/tenants/acme/imports/{job_id}")
        assert r.status_code == 200, r.text
        body = r.json()
        if body["state"] in ("completed", "failed", "pending-approval", "canceled", "rolled-back"):
            return body
        time.sleep(0.01)
    raise AssertionError("import job did not reach a gate state")


def test_openapi_lists_spec_import_paths_and_operations():
    spec = app.openapi()
    paths = spec["paths"]
    base = "/v1/tenants/{tenant_slug}/imports"
    upload = f"{base}/upload"
    job = f"{base}/{{job_id}}"
    assert base in paths
    assert "get" in paths[base]
    assert "post" in paths[base]
    assert upload in paths
    assert job in paths
    assert "get" in paths[job]
    assert "delete" in paths[job]
    assert f"{job}/commit" in paths
    assert f"{job}/rollback" in paths


def test_list_spec_import_jobs_empty():
    r = client.get("/v1/tenants/acme/imports", params={"include_total": "true"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["jobs"] == []
    assert body["total"] == 0
    assert body["has_more"] is False and body["next_cursor"] is None
    # The total is counted only on request (#7196).
    assert client.get("/v1/tenants/acme/imports").json()["total"] is None
    assert body["limit"] == 50
    assert body["offset"] == 0


def test_list_spec_import_jobs_rejects_a_malformed_cursor_and_caps_the_page():
    assert client.get("/v1/tenants/acme/imports", params={"cursor": "not-a-cursor"}).status_code == 400
    assert client.get("/v1/tenants/acme/imports", params={"limit": 201}).status_code == 422
    assert client.get("/v1/tenants/acme/imports", params={"offset": 10_001}).status_code == 422


def test_list_spec_import_jobs_includes_started_job(spec_import_fake_worker):
    body = {
        "metadata": {
            "source_kind": "openapi-3",
            "project": {"name": "Payments", "slug": "payments-api"},
            "version": {"version_id": "1.0.0"},
            "options": {},
        },
        "document_base64": "b3BlbmFwaTogMy4xLjA=",
        "filename": "spec.yaml",
    }
    started = client.post("/v1/tenants/acme/imports", json=body)
    assert started.status_code == 202, started.text
    job_id = started.json()["job_id"]

    listed = client.get("/v1/tenants/acme/imports?limit=10&offset=0&include_total=true")
    assert listed.status_code == 200, listed.text
    payload = listed.json()
    rows = payload["jobs"]
    assert payload["total"] >= 1
    assert payload["limit"] == 10
    assert payload["offset"] == 0
    assert any(j["job_id"] == job_id for j in rows)
    match = next(j for j in rows if j["job_id"] == job_id)
    assert match["status_path"].endswith(f"/imports/{job_id}")
    assert "state" in match and "percent" in match

    _wait_completed(job_id)


def test_list_spec_import_jobs_respects_state_filter(spec_import_fake_worker):
    body = {
        "metadata": {
            "source_kind": "openapi-3",
            "project": {"name": "Payments", "slug": "payments-api"},
            "version": {"version_id": "1.0.0"},
            "options": {},
        },
        "document_base64": "b3BlbmFwaTogMy4xLjA=",
        "filename": "spec.yaml",
    }
    started = client.post("/v1/tenants/acme/imports", json=body)
    assert started.status_code == 202, started.text
    job_id = started.json()["job_id"]
    _wait_completed(job_id)

    filtered = client.get("/v1/tenants/acme/imports?state=completed&limit=50")
    assert filtered.status_code == 200, filtered.text
    rows = filtered.json()["jobs"]
    assert any(j["job_id"] == job_id for j in rows)
    assert all(j["state"] == "completed" for j in rows)

    missing = client.get("/v1/tenants/acme/imports?state=failed")
    assert missing.status_code == 200, missing.text
    assert all(j["job_id"] != job_id for j in missing.json()["jobs"])


def test_start_spec_import_json_returns_202(spec_import_fake_worker):
    body = {
        "metadata": {
            "source_kind": "openapi-3",
            "project": {"name": "Payments", "slug": "payments-api"},
            "version": {"version_id": "1.0.0"},
            "options": {},
        },
        "document_base64": "b3BlbmFwaTogMy4xLjA=",
        "filename": "spec.yaml",
    }
    r = client.post("/v1/tenants/acme/imports", json=body)
    assert r.status_code == 202, r.text
    data = r.json()
    assert "job_id" in data and data["job_id"]
    assert data["status_path"].endswith(f"/imports/{data['job_id']}")

    final = _wait_completed(data["job_id"])
    assert final["state"] == "completed"
    assert final["result"]["project_slug"] == "payments-api"


def test_start_spec_import_multipart_returns_202(spec_import_fake_worker):
    meta = json.dumps(
        {
            "source_kind": "openapi-3",
            "project": {"name": "Payments", "slug": "payments-api"},
            "version": {"version_id": "1.0.0"},
            "options": {},
        }
    )
    r = client.post(
        "/v1/tenants/acme/imports/upload",
        files={"file": ("spec.yaml", b"openapi: 3.1.0\n", "application/yaml")},
        data={"metadata": meta},
    )
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    final = _wait_completed(job_id)
    assert final["state"] == "completed"


def test_get_cancel_commit_rollback(spec_import_fake_worker):
    body = {
        "metadata": {
            "source_kind": "openapi-3",
            "project": {"name": "Payments", "slug": "payments-api"},
            "version": {"version_id": "1.0.0"},
            "options": {},
        },
        "document_base64": "e30=",
    }
    r = client.post("/v1/tenants/acme/imports", json=body)
    job_id = r.json()["job_id"]
    _wait_completed(job_id)

    r = client.get(f"/v1/tenants/acme/imports/{job_id}")
    assert r.status_code == 200
    assert r.json()["state"] == "completed"

    r = client.post(f"/v1/tenants/acme/imports/{job_id}/commit")
    assert r.status_code == 200
    c = r.json()
    assert c["project_slug"] == "payments-api"
    assert c["version_id"] == "1.0.0"

    r = client.post(f"/v1/tenants/acme/imports/{job_id}/commit")
    assert r.status_code == 200

    r = client.post(f"/v1/tenants/acme/imports/{job_id}/rollback")
    assert r.status_code == 409

    r = client.delete(f"/v1/tenants/acme/imports/{job_id}")
    assert r.status_code == 204


def test_commit_returns_501_when_pending_approval(spec_import_pending_worker):
    body = {
        "metadata": {
            "source_kind": "openapi-3",
            "project": {"name": "Payments", "slug": "payments-api"},
            "version": {"version_id": "1.0.0"},
            "options": {},
        },
        "document_base64": "e30=",
    }
    r = client.post("/v1/tenants/acme/imports", json=body)
    job_id = r.json()["job_id"]
    final = _wait_completed(job_id)
    assert final["state"] == "pending-approval"

    r = client.post(f"/v1/tenants/acme/imports/{job_id}/commit")
    assert r.status_code == 501
    assert "held_preview_transaction" in r.json()["detail"]

    r = client.post(f"/v1/tenants/acme/imports/{job_id}/rollback")
    assert r.status_code == 501
    assert "held_preview_transaction" in r.json()["detail"]


def test_commit_from_non_owning_instance_via_shared_store(spec_import_fake_worker):
    """Clearing local _jobs (non-owner) still serves commit from the shared store (IXH-6.2)."""
    from app import spec_import_engine as sie

    body = {
        "metadata": {
            "source_kind": "openapi-3",
            "project": {"name": "Payments", "slug": "payments-api"},
            "version": {"version_id": "1.0.0"},
            "options": {},
        },
        "document_base64": "e30=",
    }
    r = client.post("/v1/tenants/acme/imports", json=body)
    job_id = r.json()["job_id"]
    _wait_completed(job_id)

    owner = client.post(f"/v1/tenants/acme/imports/{job_id}/commit")
    assert owner.status_code == 200, owner.text
    expected = owner.json()

    sie._jobs.clear()
    assert job_id not in sie._jobs

    remote = client.post(f"/v1/tenants/acme/imports/{job_id}/commit")
    assert remote.status_code == 200, remote.text
    assert remote.json() == expected

    again = client.post(f"/v1/tenants/acme/imports/{job_id}/commit")
    assert again.status_code == 200
    assert again.json() == expected


@pytest.mark.asyncio
async def test_rollback_idempotent_from_non_owning_instance_via_shared_store():
    """A rolled-back job's prior result is served from the shared store after _jobs.clear()."""
    import uuid

    from app import spec_import_engine as sie
    from app.models import SpecImportJobStatus, SpecImportRollbackResponse

    job_id = str(uuid.uuid4())
    status = SpecImportJobStatus(job_id=job_id, state="rolled-back", percent=100)
    response = SpecImportRollbackResponse(
        job_id=job_id,
        state="rolled-back",
        project_id="550e8400-e29b-41d4-a716-446655440099",
        version_record_id="660e8400-e29b-41d4-a716-446655440088",
    )
    sie._jobs[job_id] = sie._JobRecord(
        tenant_slug="acme",
        job_id=job_id,
        state="rolled-back",
        status=status,
        rollback_response=response,
    )
    await sie._mirror_job(job_id)
    sie._jobs.clear()
    assert job_id not in sie._jobs

    remote = await sie.rollback_spec_import_job("acme", job_id)
    assert remote.state == "rolled-back"
    assert remote.project_id == response.project_id
    assert remote.version_record_id == response.version_record_id

    again = await sie.rollback_spec_import_job("acme", job_id)
    assert again.model_dump() == remote.model_dump()


def test_preview_constraint_from_non_owning_instance_is_501_not_404(
    spec_import_pending_worker,
):
    """pending-approval on a non-owner returns the constraint-named 501, never a bare 404."""
    from app import spec_import_engine as sie

    body = {
        "metadata": {
            "source_kind": "openapi-3",
            "project": {"name": "Payments", "slug": "payments-api"},
            "version": {"version_id": "1.0.0"},
            "options": {},
        },
        "document_base64": "e30=",
    }
    r = client.post("/v1/tenants/acme/imports", json=body)
    job_id = r.json()["job_id"]
    final = _wait_completed(job_id)
    assert final["state"] == "pending-approval"

    sie._jobs.clear()
    assert job_id not in sie._jobs

    commit = client.post(f"/v1/tenants/acme/imports/{job_id}/commit")
    assert commit.status_code == 501, commit.text
    assert "held_preview_transaction" in commit.json()["detail"]

    rollback = client.post(f"/v1/tenants/acme/imports/{job_id}/rollback")
    assert rollback.status_code == 501, rollback.text
    assert "held_preview_transaction" in rollback.json()["detail"]


def test_shared_store_commit_rollback_are_tenant_scoped(spec_import_fake_worker):
    """Cross-tenant commit/rollback against a shared-store job is refused (404)."""
    from app import spec_import_engine as sie

    body = {
        "metadata": {
            "source_kind": "openapi-3",
            "project": {"name": "Payments", "slug": "payments-api"},
            "version": {"version_id": "1.0.0"},
            "options": {},
        },
        "document_base64": "e30=",
    }
    r = client.post("/v1/tenants/acme/imports", json=body)
    job_id = r.json()["job_id"]
    _wait_completed(job_id)
    sie._jobs.clear()

    assert client.post(f"/v1/tenants/other/imports/{job_id}/commit").status_code == 404
    assert client.post(f"/v1/tenants/other/imports/{job_id}/rollback").status_code == 404


def test_format_adapter_runs_end_to_end_through_job_api():
    """MFI-1.2 acceptance: a registered format adapter runs end-to-end via the job API.

    The no-op ``sample`` source resolves to the in-process ImportSource pipeline (no
    ``tsx`` worker, no monkeypatch), exercising submit → poll → terminal status through
    the same REST surface OpenAPI uses.
    """
    body = {
        "metadata": {
            "source_kind": "sample",
            "project": {"name": "Sample", "slug": "sample-api"},
            "version": {"version_id": "1.0.0"},
            "options": {},
        },
        "document_base64": "aGVsbG8gc2FtcGxl",  # "hello sample"
        "filename": "sample.txt",
    }
    started = client.post("/v1/tenants/acme/imports", json=body)
    assert started.status_code == 202, started.text
    job_id = started.json()["job_id"]

    final = _wait_completed(job_id)
    assert final["state"] == "completed"
    assert final["percent"] == 100
    assert final["summary"]["source"] == "sample"
    assert final["summary"]["fingerprint"].startswith("sha256:")
    assert final["summary"]["persisted"] is False
    codes = [e["code"] for e in final["events"]]
    assert "PARSE_OK" in codes and "NORMALIZE_OK" in codes and "IMPORT_COMPLETED" in codes

    # The in-process preview path writes no catalog version, so there is nothing to commit.
    commit = client.post(f"/v1/tenants/acme/imports/{job_id}/commit")
    assert commit.status_code == 409, commit.text


def test_adapter_job_appears_in_list_and_is_cancelable():
    """An adapter-driven job is visible in the tenant job list like a worker job."""
    body = {
        "metadata": {
            "source_kind": "sample",
            "project": {"name": "Sample", "slug": "sample-api"},
            "version": {"version_id": "2.0.0"},
            "options": {"dry_run": True},
        },
        "document_base64": "ZHJ5LXJ1bg==",  # "dry-run"
    }
    started = client.post("/v1/tenants/acme/imports", json=body)
    assert started.status_code == 202, started.text
    job_id = started.json()["job_id"]
    final = _wait_completed(job_id)
    assert final["state"] == "completed"
    assert final["summary"]["dry_run"] is True

    listed = client.get("/v1/tenants/acme/imports")
    assert listed.status_code == 200, listed.text
    assert any(j["job_id"] == job_id for j in listed.json()["jobs"])

    # Cancel after a terminal state is a no-op 204 (mirrors the worker path).
    assert client.delete(f"/v1/tenants/acme/imports/{job_id}").status_code == 204


def test_spec_import_options_accepts_skip_duplicate_versions():
    from app.models import SpecImportOptions

    assert SpecImportOptions().skip_duplicate_versions is False
    assert SpecImportOptions(skip_duplicate_versions=True).skip_duplicate_versions is True


def test_spec_import_options_accepts_input_kind():
    """The intake method (file/url/paste) is accepted and validated (MFI-26.2)."""
    import pytest
    from pydantic import ValidationError

    from app.models import SpecImportOptions

    # Omitted → None (the pipeline defaults the recorded inputKind to 'file').
    assert SpecImportOptions().input_kind is None
    for kind in ("file", "url", "paste", "discovery", "fileset"):
        assert SpecImportOptions(input_kind=kind).input_kind == kind
    # An unrecognized intake token is rejected rather than silently stored.
    with pytest.raises(ValidationError):
        SpecImportOptions(input_kind="carrier-pigeon")


def test_resolve_spec_import_worker_argv_env_json(monkeypatch):
    monkeypatch.setenv("SPEC_IMPORT_WORKER_ARGV", '["/bin/true"]')
    from app.spec_import_engine import resolve_spec_import_worker_argv

    assert resolve_spec_import_worker_argv() == ["/bin/true"]


def test_resolve_worker_subprocess_stream_limit_default(monkeypatch):
    monkeypatch.delenv("SPEC_IMPORT_WORKER_STREAM_LIMIT", raising=False)
    monkeypatch.delenv("APIOME_SPEC_IMPORT_WORKER_STREAM_LIMIT", raising=False)
    from app.spec_import_engine import (
        _DEFAULT_WORKER_STREAM_LIMIT,
        _resolve_worker_subprocess_stream_limit,
    )

    assert _resolve_worker_subprocess_stream_limit() == _DEFAULT_WORKER_STREAM_LIMIT


def test_resolve_worker_subprocess_stream_limit_from_env(monkeypatch):
    monkeypatch.delenv("APIOME_SPEC_IMPORT_WORKER_STREAM_LIMIT", raising=False)
    monkeypatch.setenv("SPEC_IMPORT_WORKER_STREAM_LIMIT", "2097152")
    from app.spec_import_engine import _resolve_worker_subprocess_stream_limit

    assert _resolve_worker_subprocess_stream_limit() == 2097152


def test_resolve_worker_subprocess_stream_limit_prefers_first_env(monkeypatch):
    monkeypatch.setenv("SPEC_IMPORT_WORKER_STREAM_LIMIT", "131072")
    monkeypatch.setenv("APIOME_SPEC_IMPORT_WORKER_STREAM_LIMIT", "262144")
    from app.spec_import_engine import _resolve_worker_subprocess_stream_limit

    assert _resolve_worker_subprocess_stream_limit() == 131072


def test_resolve_worker_subprocess_stream_limit_invalid_falls_back(monkeypatch):
    monkeypatch.delenv("APIOME_SPEC_IMPORT_WORKER_STREAM_LIMIT", raising=False)
    monkeypatch.setenv("SPEC_IMPORT_WORKER_STREAM_LIMIT", "not-int")
    from app.spec_import_engine import (
        _DEFAULT_WORKER_STREAM_LIMIT,
        _resolve_worker_subprocess_stream_limit,
    )

    assert _resolve_worker_subprocess_stream_limit() == _DEFAULT_WORKER_STREAM_LIMIT


def test_resolve_worker_subprocess_stream_limit_below_min_ignored(monkeypatch):
    monkeypatch.delenv("APIOME_SPEC_IMPORT_WORKER_STREAM_LIMIT", raising=False)
    monkeypatch.setenv("SPEC_IMPORT_WORKER_STREAM_LIMIT", "1000")
    from app.spec_import_engine import (
        _DEFAULT_WORKER_STREAM_LIMIT,
        _resolve_worker_subprocess_stream_limit,
    )

    assert _resolve_worker_subprocess_stream_limit() == _DEFAULT_WORKER_STREAM_LIMIT


def test_resolve_spec_import_worker_argv_prefers_yarn_when_on_path(monkeypatch):
    monkeypatch.delenv("SPEC_IMPORT_WORKER_ARGV", raising=False)
    monkeypatch.delenv("APIOME_SPEC_IMPORT_WORKER_ARGV", raising=False)

    def _which(cmd: str):
        return f"/fake/{cmd}" if cmd == "yarn" else None

    monkeypatch.setattr("app.spec_import_engine.shutil.which", _which)
    from app.spec_import_engine import resolve_spec_import_worker_argv

    argv = resolve_spec_import_worker_argv()
    assert argv[:4] == ["yarn", "workspace", "apiome-ui", "exec"]


async def test_apply_streaming_spec_import_status_updates_percent():
    """Partial worker lines should refresh poll-visible percent/progress before the job finishes."""
    from app import spec_import_engine as sie

    jid = "11111111-1111-1111-1111-111111111111"
    sie._jobs[jid] = sie._JobRecord(
        tenant_slug="acme",
        job_id=jid,
        state="running",
        status=SpecImportJobStatus(job_id=jid, state="running", percent=0, events=[]),
    )
    await sie._apply_streaming_spec_import_status(
        jid,
        {
            "job_id": jid,
            "state": "running",
            "percent": 37,
            "events": [],
            "progress": {
                "phase": "creating-classes",
                "total": 10,
                "completed": 3,
                "current_item": "Pet",
            },
        },
    )
    assert sie._jobs[jid].status.percent == 37
    assert sie._jobs[jid].status.progress is not None
    assert sie._jobs[jid].status.progress.completed == 3

    await sie._apply_streaming_spec_import_status(
        jid,
        {"job_id": "wrong-id", "state": "running", "percent": 99, "events": []},
    )
    assert sie._jobs[jid].status.percent == 37


def test_resolve_spec_import_worker_argv_falls_back_to_npm(monkeypatch):
    monkeypatch.delenv("SPEC_IMPORT_WORKER_ARGV", raising=False)
    monkeypatch.delenv("APIOME_SPEC_IMPORT_WORKER_ARGV", raising=False)

    def _which(cmd: str):
        return f"/fake/{cmd}" if cmd == "npm" else None

    monkeypatch.setattr("app.spec_import_engine.shutil.which", _which)
    from app.spec_import_engine import resolve_spec_import_worker_argv

    argv = resolve_spec_import_worker_argv()
    assert argv[:3] == ["npm", "exec", "--workspace=apiome-ui"]


def test_resolve_spec_import_worker_invocation_uses_local_tsx_bin(monkeypatch, tmp_path):
    monkeypatch.delenv("SPEC_IMPORT_WORKER_ARGV", raising=False)
    monkeypatch.delenv("APIOME_SPEC_IMPORT_WORKER_ARGV", raising=False)
    repo = tmp_path
    ui = repo / "apiome-ui"
    scripts = ui / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "rest-spec-import-worker.ts").write_text("//", encoding="utf-8")
    bin_dir = ui / "node_modules" / ".bin"
    bin_dir.mkdir(parents=True)
    tsx_sh = bin_dir / "tsx"
    tsx_sh.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr("app.spec_import_engine._REPO_ROOT", repo)
    monkeypatch.setattr("app.spec_import_engine.shutil.which", lambda _: None)

    from app.spec_import_engine import resolve_spec_import_worker_invocation

    argv, cwd = resolve_spec_import_worker_invocation()
    assert cwd == ui
    assert argv[0] == str(tsx_sh)
    assert argv[1] == "scripts/rest-spec-import-worker.ts"


def test_resolve_spec_import_worker_invocation_raises_without_runner(monkeypatch, tmp_path):
    monkeypatch.delenv("SPEC_IMPORT_WORKER_ARGV", raising=False)
    monkeypatch.delenv("APIOME_SPEC_IMPORT_WORKER_ARGV", raising=False)
    repo = tmp_path
    ui = repo / "apiome-ui"
    scripts = ui / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "rest-spec-import-worker.ts").write_text("//", encoding="utf-8")
    monkeypatch.setattr("app.spec_import_engine._REPO_ROOT", repo)
    monkeypatch.setattr("app.spec_import_engine.shutil.which", lambda _: None)

    from app.spec_import_engine import resolve_spec_import_worker_invocation

    with pytest.raises(RuntimeError, match="SPEC_IMPORT_WORKER_ARGV"):
        resolve_spec_import_worker_invocation()


def test_negative_corpus_never_yields_5xx_through_job_api():
    """IXH-1.3 acceptance: adversarial input never surfaces as an HTTP 5xx.

    Drives one negative corpus fixture per failure class (from tool-free,
    in-process adapters) through submit -> poll: submission is a 202, every
    poll is a 200, and the terminal state is ``failed`` with a taxonomy error
    payload. ``dry_run`` keeps an unexpectedly-parsing fixture from writing.
    """
    import base64

    from corpus_loader import ValidityClass, load_corpus

    from app.import_source import get_import_source, load_builtin_import_sources

    load_builtin_import_sources()

    picked = {}
    for entry in load_corpus(validity_class=ValidityClass.INVALID):
        if entry.adapter_key is None or entry.adapter_key == "openapi":
            continue  # the OpenAPI source_kind routes to the tsx worker
        if get_import_source(entry.adapter_key).required_tools:
            continue
        picked.setdefault(entry.failure_class, entry)
    assert picked, "no eligible negative corpus entries"

    for entry in picked.values():
        body = {
            "metadata": {
                "source_kind": entry.adapter_key,
                "project": {"name": "Negative", "slug": "negative-smoke"},
                "version": {"version_id": "0.0.1"},
                "options": {"dry_run": True},
            },
            "document_base64": base64.standard_b64encode(entry.read_bytes()).decode("ascii"),
            "filename": entry.path.rsplit("/", 1)[-1],
        }
        started = client.post("/v1/tenants/acme/imports", json=body)
        assert started.status_code == 202, f"{entry.path}: {started.status_code} {started.text}"
        final = _wait_completed(started.json()["job_id"])  # asserts 200 on every poll
        assert final["state"] == "failed", f"{entry.path}: reached {final['state']}"
        assert final.get("error"), f"{entry.path}: failed job carries no error payload"
        assert final["error"]["code"] == entry.expected_error_code, entry.path
        assert final["error"]["remediation"].strip(), entry.path


def test_adversarial_corpus_never_yields_5xx_through_job_api():
    """IXH-1.4: hostile documents fail cleanly over HTTP, never as a 5xx.

    Submits one committed adversarial fixture per guard through the real job API and
    asserts submission is a 202, every poll is a 200, and the terminal state carries
    the guard's taxonomy code (or completes with a scrub report). ``dry_run`` keeps a
    scrubbing fixture from writing to the catalog.
    """
    import base64

    from corpus_loader import ValidityClass, load_corpus

    from app.import_source import get_import_source, load_builtin_import_sources

    load_builtin_import_sources()

    picked = {}
    for entry in load_corpus(validity_class=ValidityClass.ADVERSARIAL):
        if entry.adapter_key is None or entry.adapter_key == "openapi":
            continue  # the OpenAPI source_kind routes to the tsx worker
        if get_import_source(entry.adapter_key).required_tools:
            continue
        picked.setdefault(entry.guard, entry)
    assert picked, "no eligible adversarial corpus entries"

    for entry in picked.values():
        body = {
            "metadata": {
                "source_kind": entry.adapter_key,
                "project": {"name": "Adversarial", "slug": "adversarial-smoke"},
                "version": {"version_id": "0.0.1"},
                "options": {"dry_run": True},
            },
            "document_base64": base64.standard_b64encode(entry.read_bytes()).decode("ascii"),
            "filename": entry.path.rsplit("/", 1)[-1],
        }
        started = client.post("/v1/tenants/acme/imports", json=body)
        assert started.status_code == 202, f"{entry.path}: {started.status_code} {started.text}"
        final = _wait_completed(started.json()["job_id"])  # asserts 200 on every poll
        if entry.expected_error_code is not None:
            assert final["state"] == "failed", f"{entry.path}: reached {final['state']}"
            assert final.get("error"), f"{entry.path}: no error payload"
            assert final["error"]["code"] == entry.expected_error_code, entry.path
            assert final["error"]["remediation"].strip(), entry.path
        else:
            assert final["state"] == "completed", f"{entry.path}: reached {final['state']}"
            assert (final["summary"] or {}).get("secret_scrub", {}).get("scrubbed") is True


# ---------------------------------------------------------------------------
# IXH-6.6: observability — stage metrics, failure counters, correlation ids
# ---------------------------------------------------------------------------


@pytest.fixture()
def _reset_import_export_metrics():
    from app.import_export_metrics import import_export_metrics

    import_export_metrics.reset()
    yield import_export_metrics
    import_export_metrics.reset()


def test_import_job_records_stage_and_job_metrics_and_correlation(
    _reset_import_export_metrics,
):
    """An in-process import feeds the stage/job metrics, and the polled status carries
    the correlation id the submitting response echoed as X-Request-ID (AC1/AC3)."""
    registry = _reset_import_export_metrics
    body = {
        "metadata": {
            "source_kind": "sample",
            "project": {"name": "Sample", "slug": "sample-api"},
            "version": {"version_id": "1.0.0"},
            "options": {},
        },
        "document_base64": "aGVsbG8gc2FtcGxl",
        "filename": "sample.txt",
    }
    started = client.post("/v1/tenants/acme/imports", json=body)
    assert started.status_code == 202, started.text
    request_id = started.headers["X-Request-ID"]
    job_id = started.json()["job_id"]

    final = _wait_completed(job_id)
    assert final["state"] == "completed"
    # AC3: request → job: the poll payload names the submitting request.
    assert final["correlation_id"] == request_id

    snap = registry.snapshot()
    stages = snap["stages"]["import"]
    for stage in ("intake", "parse", "normalize", "lint", "finalize"):
        assert stages[stage]["completed"]["count"] >= 1, stage
        assert stages[stage]["completed"]["total_duration_ms"] >= 0
    # AC1: the terminal job total is keyed by the adapter, with the source bytes.
    job_cell = snap["jobs"]["import"]["sample"]["sample"]["completed"]
    assert job_cell["count"] == 1
    assert job_cell["bytes_in_total"] == len(b"hello sample")
    assert job_cell["total_duration_ms"] > 0


def test_failed_import_counts_the_taxonomy_code_and_returns_the_correlation_id(
    _reset_import_export_metrics,
):
    """A failed import increments failures.import.<code>.<adapter> and the error the
    caller polls carries the correlation id (AC2/AC3)."""
    registry = _reset_import_export_metrics
    body = {
        "metadata": {
            "source_kind": "asyncapi",
            "project": {"name": "Broken", "slug": "broken-api"},
            "version": {"version_id": "1.0.0"},
            "options": {},
        },
        # "hello sample" — not an AsyncAPI document in any encoding.
        "document_base64": "aGVsbG8gc2FtcGxl",
        "filename": "broken.yaml",
    }
    started = client.post("/v1/tenants/acme/imports", json=body)
    assert started.status_code == 202, started.text
    request_id = started.headers["X-Request-ID"]

    final = _wait_completed(started.json()["job_id"])
    assert final["state"] == "failed"
    error = final["error"]
    assert error is not None

    from app.intake_error_taxonomy import INTAKE_ERROR_TAXONOMY

    assert error["code"] in INTAKE_ERROR_TAXONOMY
    # AC3: the failure names the submitting request, structurally.
    assert error["correlation_id"] == request_id
    assert final["correlation_id"] == request_id

    # AC2: the failure counter is keyed by taxonomy code and adapter.
    failures = registry.snapshot()["failures"]["import"]
    assert failures[error["code"]]["asyncapi"] == 1
    # And by the stage it stopped in (#8180): the document did not parse.
    assert registry.failures_by_stage() == {("import", "asyncapi", "parse"): 1}


@pytest.mark.parametrize(
    "events,code,category,stage",
    [
        # The pipeline timed the stage that failed.
        ([("normalize", "failed")], "INTERNAL_ERROR", "internal", "normalize"),
        # Only finished stages were timed: the error's code says which one failed.
        ([("phase:verify", None)], "INTERNAL_PERSIST_FAULT", "internal", "persist"),
        ([], "FETCH_TIMEOUT", "transport", "intake"),
        ([], "INPUT_EMPTY", "input", "parse"),
        ([], "QUALITY_POLICY_BLOCKED", "policy", "lint"),
        # Nothing says which.
        ([], "INTERNAL_ERROR", "internal", None),
    ],
)
def test_the_stage_of_a_failed_import(events, code, category, stage):
    from types import SimpleNamespace

    from app import spec_import_engine as sie

    status = SimpleNamespace(
        events=[
            SimpleNamespace(code="PHASE_TIMING", context={"phase": phase, **({"outcome": outcome} if outcome else {})})
            for phase, outcome in events
        ],
        error=SimpleNamespace(code=code, category=category),
    )
    assert sie._failed_import_stage(status) == stage


async def test_worker_phase_timings_are_ingested_once_despite_redelivery(
    _reset_import_export_metrics,
):
    """A worker PHASE_TIMING event streamed twice (partial snapshot + final snapshot)
    lands in the stage metrics exactly once — the event-id dedupe is the metrics seam
    (AC1, no double counting)."""
    from app import spec_import_engine as sie
    from app.models import SpecImportJobStatus

    registry = _reset_import_export_metrics
    job_id = "test-worker-job"
    sie._jobs[job_id] = sie._JobRecord(
        tenant_slug="acme",
        job_id=job_id,
        state="running",
        status=SpecImportJobStatus(job_id=job_id, state="running", percent=10),
        correlation_id="req-worker-1",
    )
    snapshot = {
        "job_id": job_id,
        "state": "running",
        "percent": 40,
        "events": [
            {
                "id": "w-1",
                "ts": 0,
                "level": "info",
                "code": "PHASE_TIMING",
                "message": "Phase phase:importPaths completed in 12.5ms",
                "context": {"phase": "phase:importPaths", "ms": 12.5},
            }
        ],
    }
    from unittest.mock import AsyncMock, patch

    with patch.object(sie, "_mirror_job", new=AsyncMock()):
        await sie._apply_streaming_spec_import_status(job_id, snapshot)
        # Redelivery: the final snapshot carries the same event id again.
        await sie._apply_streaming_spec_import_status(job_id, snapshot)

    cell = registry.snapshot()["stages"]["import"]["phase:importPaths"]["completed"]
    assert cell["count"] == 1
    assert cell["total_duration_ms"] == 12.5
    # The engine stamped the correlation id onto the worker-produced status.
    assert sie._jobs[job_id].status.correlation_id == "req-worker-1"


# ===========================================================================
# BLK-1.1 (#5523) — existing-project target on the import contract
# ===========================================================================

_TARGET_PROJECT_ID = "770e8400-e29b-41d4-a716-446655440077"


class _TargetDb:
    """Fake DB serving the reads the target resolver makes."""

    def __init__(self, project=None, taken_versions=()):
        self._project = project
        self._taken = set(taken_versions)

    def get_project_by_id(self, project_id, tenant_id):
        if self._project and project_id == self._project["id"]:
            return dict(self._project)
        return None

    def get_version_by_version_id(self, project_id, version_id, tenant_id):
        return {"id": "v-rec"} if version_id in self._taken else None

    def execute_query(self, sql, params=()):
        """No deleted version holds a label (#7784)."""
        return []


def _with_job_store(fake):
    """Give a stand-in ``db`` the shared job store of the real one (the conftest's in-memory fake).

    Since JOB-1.6 (#7904) a poll reads the shared store only — the API keeps no record of its
    own — so a test that swaps the whole ``db`` must keep the store for its job to be found.
    """
    from app.database import db as real

    for name in (
        "create_async_job",
        "upsert_async_job",
        "get_async_job",
        "list_async_jobs",
        "request_async_job_cancel",
        "async_job_cancel_requested",
    ):
        setattr(fake, name, getattr(real, name))
    return fake


def _publishable_target_db(**kwargs):
    return _TargetDb(
        project={
            "id": _TARGET_PROJECT_ID,
            "name": "Payments",
            "slug": "payments-api",
            "publishable": True,
        },
        **kwargs,
    )


def _start_body(project: dict, version_id: str = "2.0.0") -> dict:
    return {
        "metadata": {
            "source_kind": "openapi-3",
            "project": project,
            "version": {"version_id": version_id},
            "options": {},
        },
        "document_base64": "b3BlbmFwaTogMy4xLjA=",
        "filename": "spec.yaml",
    }


def test_openapi_documents_the_existing_project_target():
    """The new field is on the contract, and name/slug are no longer unconditionally required."""
    schema = app.openapi()["components"]["schemas"]["SpecImportProjectTarget"]
    assert "project_id" in schema["properties"]
    description = schema["properties"]["project_id"]["description"]
    assert "TARGET_NOT_PUBLISHABLE" in description
    assert "TARGET_VERSION_EXISTS" in description
    # name/slug are conditional now (enforced by the model validator), so neither is declared
    # required — a project_id-only target is a valid document.
    assert set(schema.get("required", [])) == set()


def test_start_with_project_id_appends_to_that_project(monkeypatch, spec_import_fake_worker):
    """AC1: a start request carrying project_id appends a version instead of creating a project."""
    captured = {}

    async def _capture(payload: dict) -> dict:
        captured["metadata"] = payload["metadata"]
        jid = payload["rest_job_id"]
        return {
            "ok": True,
            "job_id": jid,
            "status": {
                "job_id": jid,
                "state": "completed",
                "percent": 100,
                "events": [],
                "summary": {},
                "result": {
                    "project_id": _TARGET_PROJECT_ID,
                    "project_slug": payload["metadata"]["project"]["slug"],
                    "version_id": payload["metadata"]["version"]["version_id"],
                    "version_record_id": "660e8400-e29b-41d4-a716-446655440088",
                },
            },
        }

    monkeypatch.setattr("app.database.db", _with_job_store(_publishable_target_db()))
    monkeypatch.setattr("app.spec_import_engine._worker_runner", _capture)

    r = client.post("/v1/tenants/acme/imports", json=_start_body({"project_id": _TARGET_PROJECT_ID}))
    assert r.status_code == 202, r.text
    final = _wait_completed(r.json()["job_id"])

    assert final["state"] == "completed"
    # The target is normalized onto the field both persistence paths read...
    assert captured["metadata"]["existing_project_id"] == _TARGET_PROJECT_ID
    # ...and the target project's own identity is backfilled for the job result.
    assert captured["metadata"]["project"]["slug"] == "payments-api"
    assert captured["metadata"]["project"]["name"] == "Payments"
    assert final["result"]["project_id"] == _TARGET_PROJECT_ID


def test_start_without_project_id_is_unchanged(monkeypatch, spec_import_fake_worker):
    """AC2: the name/slug shape behaves exactly as before — and consults no project."""

    class _ExplodingDb:
        def get_project_by_id(self, *a, **k):  # pragma: no cover - must not be called
            raise AssertionError("the create-a-project branch must not resolve a target")

        def get_version_by_version_id(self, *a, **k):  # pragma: no cover
            raise AssertionError("the create-a-project branch must not resolve a version")

    monkeypatch.setattr("app.database.db", _with_job_store(_ExplodingDb()))

    r = client.post(
        "/v1/tenants/acme/imports",
        json=_start_body({"name": "Payments", "slug": "payments-api"}),
    )
    assert r.status_code == 202, r.text
    final = _wait_completed(r.json()["job_id"])
    assert final["state"] == "completed"
    assert final["result"]["project_slug"] == "payments-api"


def test_start_with_a_cross_tenant_project_id_is_404(monkeypatch):
    """AC3: a project id this tenant cannot see is a 404, and no job is created."""
    from app import spec_import_engine as sie

    monkeypatch.setattr("app.database.db", _TargetDb(project=None))

    r = client.post("/v1/tenants/acme/imports", json=_start_body({"project_id": _TARGET_PROJECT_ID}))

    assert r.status_code == 404, r.text
    assert r.json()["detail"]["code"] == "TARGET_PROJECT_NOT_FOUND"
    assert sie._jobs == {}


def test_start_targeting_a_catalog_item_names_the_convert_flow(monkeypatch):
    """AC3: a publishable=false target is refused with a typed, actionable error."""
    from app import spec_import_engine as sie

    monkeypatch.setattr(
        "app.database.db",
        _TargetDb(
            project={
                "id": _TARGET_PROJECT_ID,
                "name": "Orders (proto)",
                "slug": "orders-proto",
                "publishable": False,
            }
        ),
    )

    r = client.post("/v1/tenants/acme/imports", json=_start_body({"project_id": _TARGET_PROJECT_ID}))

    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "TARGET_NOT_PUBLISHABLE"
    assert detail["category"] == "policy"
    assert "Convert to OpenAPI" in detail["remediation"]
    assert detail["retriable"] is False
    assert sie._jobs == {}


def test_start_with_a_colliding_version_writes_nothing(monkeypatch):
    """AC4: a version id the target already holds fails typed, before any job exists."""
    from app import spec_import_engine as sie

    monkeypatch.setattr("app.database.db", _publishable_target_db(taken_versions=("2.0.0",)))

    r = client.post("/v1/tenants/acme/imports", json=_start_body({"project_id": _TARGET_PROJECT_ID}))

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "TARGET_VERSION_EXISTS"
    assert sie._jobs == {}


def test_multipart_start_resolves_the_project_target_too(monkeypatch):
    """The upload entry point shares the seam, so it refuses the same targets."""
    from app import spec_import_engine as sie

    monkeypatch.setattr("app.database.db", _TargetDb(project=None))
    meta = json.dumps(
        {
            "source_kind": "openapi-3",
            "project": {"project_id": _TARGET_PROJECT_ID},
            "version": {"version_id": "2.0.0"},
            "options": {},
        }
    )

    r = client.post(
        "/v1/tenants/acme/imports/upload",
        files={"file": ("spec.yaml", b"openapi: 3.1.0", "application/yaml")},
        data={"metadata": meta},
    )

    assert r.status_code == 404, r.text
    assert r.json()["detail"]["code"] == "TARGET_PROJECT_NOT_FOUND"
    assert sie._jobs == {}


def test_start_without_name_slug_or_project_id_is_422():
    r = client.post("/v1/tenants/acme/imports", json=_start_body({"name": "Payments"}))
    assert r.status_code == 422, r.text


# ---------------------------------------------------------------------------
# Streamed upload → worker document contract (IXH-6.5)
# ---------------------------------------------------------------------------
#
# ``POST …/imports/upload`` streams the file to a tempfile and hands the worker its
# ``document_path`` — not ``document_base64``. The apiome-ui worker
# (``lib/repository-auto-refresh-import.ts`` ``readPayloadDocument``) reads that path; the
# engine deletes the tempfile when the job ends.

_UPLOAD_META = json.dumps(
    {
        "source_kind": "openapi-3",
        "project": {"name": "Payments", "slug": "payments-api"},
        "version": {"version_id": "1.0.0"},
        "options": {},
    }
)
_UPLOAD_BYTES = b'{"openapi": "3.1.0", "info": {"title": "Payments", "version": "1.0.0"}, "paths": {}}'


def _wait_until_removed(path: str) -> bool:
    """The tempfile is removed in ``_drive_job``'s ``finally``, just after the terminal state."""
    import os

    for _ in range(200):
        if not os.path.exists(path):
            return True
        time.sleep(0.01)
    return False


def _recording_worker(seen: dict, *, ok: bool):
    async def _fake(payload: dict) -> dict:
        import os

        path = payload.get("document_path")
        seen["document_path"] = path
        seen["document_base64"] = payload.get("document_base64")
        seen["bytes"] = open(path, "rb").read() if path and os.path.exists(path) else None
        if not ok:
            return {"ok": False, "error": "Could not parse specification document: boom"}
        jid = payload["rest_job_id"]
        md = payload["metadata"]
        return {
            "ok": True,
            "job_id": jid,
            "status": {
                "job_id": jid,
                "state": "completed",
                "percent": 100,
                "events": [],
                "summary": {},
                "result": {
                    "project_id": "550e8400-e29b-41d4-a716-446655440099",
                    "project_slug": md["project"]["slug"],
                    "version_id": md["version"]["version_id"],
                    "version_record_id": "660e8400-e29b-41d4-a716-446655440088",
                },
            },
        }

    return _fake


def test_upload_hands_the_worker_a_readable_document_path(monkeypatch):
    seen: dict = {}
    monkeypatch.setattr("app.spec_import_engine._worker_runner", _recording_worker(seen, ok=True))
    r = client.post(
        "/v1/tenants/acme/imports/upload",
        files={"file": ("openapi.json", _UPLOAD_BYTES, "application/json")},
        data={"metadata": _UPLOAD_META},
    )
    assert r.status_code == 202, r.text
    assert _wait_completed(r.json()["job_id"])["state"] == "completed"
    assert seen["document_base64"] is None
    assert isinstance(seen["document_path"], str) and seen["document_path"]
    assert seen["bytes"] == _UPLOAD_BYTES


@pytest.mark.parametrize("ok", [True, False], ids=["completed", "worker-failed"])
def test_upload_tempfile_is_removed_when_the_job_ends(monkeypatch, ok):
    seen: dict = {}
    monkeypatch.setattr("app.spec_import_engine._worker_runner", _recording_worker(seen, ok=ok))
    r = client.post(
        "/v1/tenants/acme/imports/upload",
        files={"file": ("openapi.json", _UPLOAD_BYTES, "application/json")},
        data={"metadata": _UPLOAD_META},
    )
    assert r.status_code == 202, r.text
    final = _wait_completed(r.json()["job_id"])
    assert final["state"] == ("completed" if ok else "failed")
    assert seen["bytes"] == _UPLOAD_BYTES
    assert _wait_until_removed(seen["document_path"]), "the upload tempfile outlived its job"


# ---------------------------------------------------------------------------
# In-process adapter jobs mirror their terminal status
# ---------------------------------------------------------------------------
#
# The jobs list (and every non-owning reader) serves the shared store. The in-process runner
# mirrored each progress snapshot but not the final status, so a finished job was listed at its
# last snapshot — ``running`` at the pipeline's 90% lint step — forever.


def _inprocess_record(job_id: str):
    from app import spec_import_engine as sie

    sie._jobs[job_id] = sie._JobRecord(
        tenant_slug="acme",
        job_id=job_id,
        state="running",
        status=SpecImportJobStatus(job_id=job_id, state="running", percent=5),
    )
    return sie


def _stub_pipeline(monkeypatch, sie, final_state: str):
    async def _run(adapter, payload, *, on_snapshot, is_canceled):
        jid = payload["rest_job_id"]
        await on_snapshot(SpecImportJobStatus(job_id=jid, state="running", percent=90))
        return SpecImportJobStatus(job_id=jid, state=final_state, percent=100 if final_state == "completed" else 0)

    monkeypatch.setattr(sie, "run_adapter_import_job", _run)


@pytest.mark.parametrize("final_state", ["completed", "failed"])
async def test_inprocess_job_mirrors_its_terminal_status(monkeypatch, final_state):
    import uuid

    from app.database import db

    job_id = str(uuid.uuid4())
    sie = _inprocess_record(job_id)
    _stub_pipeline(monkeypatch, sie, final_state)

    await sie._run_inprocess_adapter_job(job_id, object(), {"rest_job_id": job_id})

    row = db.get_async_job(job_id, "acme", sie._SHARED_JOB_KIND)
    assert row is not None
    assert row["state"] == final_state
    assert row["status"]["percent"] == (100 if final_state == "completed" else 0)
    listed = await sie.list_spec_import_jobs("acme")
    [item] = [j for j in listed.jobs if j.job_id == job_id]
    assert (item.state, item.percent) == (final_state, 100 if final_state == "completed" else 0)


async def test_inprocess_job_mirrors_a_cancel(monkeypatch):
    import uuid

    from app.database import db

    job_id = str(uuid.uuid4())
    sie = _inprocess_record(job_id)
    _stub_pipeline(monkeypatch, sie, "completed")
    sie._jobs[job_id].cancel_requested = True

    await sie._run_inprocess_adapter_job(job_id, object(), {"rest_job_id": job_id})

    assert db.get_async_job(job_id, "acme", sie._SHARED_JOB_KIND)["state"] == "canceled"
