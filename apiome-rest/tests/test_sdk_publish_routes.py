"""Package publishing endpoints — SDK-4.1 (#4495).

Authentication is overridden and every collaborator below the route is patched, so these tests
assert the HTTP contract only: which permission each route enforces, how a scope is addressed, how
a refusal maps to a status, that every mutation is audited — and, for the two routes that touch a
credential, that no response body can carry one.
"""

from __future__ import annotations

import json
from typing import Any, Dict
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.envelope_crypto import EnvelopeEncryptionError
from app.export_source import ExportSourceError
from app.main import app
from app.permissions import Action, Resource
from app.sdk_publish_pipeline import (
    RUN_STATUS_DRY_RUN,
    RUN_STATUS_PUBLISHED,
    PublishError,
    PublishOutcome,
)
from app.sdk_registry_credentials import RegistryCredentialError, RegistryCredentialOut
from tests.keyset_paging_fakes import keyset_rows, stamps, walk

client = TestClient(app)

_MOCK_AUTH = {
    "tenant_id": "11111111-1111-4111-8111-111111111111",
    "user_id": "33333333-3333-4333-8333-333333333333",
    "auth_method": "jwt",
}
_TENANT_SLUG = "acme"
_PROJECT = "22222222-2222-4222-8222-222222222222"
_PROJECT_ROW = {"id": _PROJECT, "slug": "widgets"}
_REVISION = "44444444-4444-4444-8444-444444444444"
_RUN = "55555555-5555-4555-8555-555555555555"
_TOKEN = "npm_supersecrettokenvalue"

_PROJECT_CREDS = f"/v1/projects/{_TENANT_SLUG}/{_PROJECT}/sdk-registry-credentials"
_TENANT_CREDS = f"/v1/tenants/{_TENANT_SLUG}/governance/sdk-registry-credentials"
_PUBLISH = f"/v1/projects/{_TENANT_SLUG}/{_PROJECT}/sdk-publish"
_RUNS = f"/v1/projects/{_TENANT_SLUG}/{_PROJECT}/sdk-publish-runs"


@pytest.fixture(autouse=True)
def _auth():
    """Authenticate every request; permission enforcement is asserted per test."""
    app.dependency_overrides[validate_authentication] = lambda: _MOCK_AUTH
    yield
    app.dependency_overrides.clear()


def _project_lookup():
    """Patch the project resolver's two accessors to answer for ``_PROJECT``."""
    return patch(
        "app.sdk_publish_routes.db.get_project_core", return_value=dict(_PROJECT_ROW)
    )


def _credential(**fields: Any) -> RegistryCredentialOut:
    """A stored credential's metadata."""
    values: Dict[str, Any] = {
        "ecosystem": "npm",
        "scope": "tenant",
        "registry_url": "https://registry.npmjs.org",
        "token_prefix": "npm_",
        "token_length": len(_TOKEN),
        "token_fingerprint": "sha256:0123456789abcdef",
        "key_version": 1,
        "readable": True,
    }
    values.update(fields)
    return RegistryCredentialOut(**values)


def _outcome(**fields: Any) -> PublishOutcome:
    """A pipeline outcome to return from a patched pipeline."""
    values: Dict[str, Any] = {
        "run_id": _RUN,
        "status": RUN_STATUS_DRY_RUN,
        "dry_run": True,
        "ecosystem": "npm",
        "package_name": "@acme/widgets-sdk",
        "package_version": "1.4.3",
        "release_series": "1.4",
        "regen_counter": 3,
        "version_line": "1.4.2",
        "registry_url": "https://registry.npmjs.org",
        "credential_scope": "tenant",
        "artifact_filename": "acme-widgets-sdk-1.4.3.tgz",
        "artifact_sha256": "a" * 64,
        "artifact_bytes": 2048,
        "operation_count": 1,
    }
    values.update(fields)
    return PublishOutcome(**values)


class _Source:
    """A stand-in for the loaded export source."""

    api = object()
    version_record_id = _REVISION
    version_label = "1.4.2"
    source_text = "{}"
    source_format = "openapi-3.1"


#: The revision's core row, as the request-side check reads it.
_REVISION_ROW = {"id": _REVISION, "project_id": _PROJECT, "published": True, "version_id": "1.4.2"}


def _publishable():
    """Patch the request's checks and the worker's source loader so a publish can proceed.

    Returns:
        The patches: the revision resolver and lookup, the pre-flight, the worker's source loader,
        and the worker's run lookup (no run yet).
    """
    return (
        patch("app.sdk_publish_routes.resolve_revision_id", return_value=_REVISION),
        patch("app.sdk_publish_routes.db.get_version_core", return_value=dict(_REVISION_ROW)),
        patch("app.sdk_publish_routes.preflight", return_value="npm"),
        patch("app.export_source.load_export_source", return_value=_Source()),
        patch("app.sdk_publish_jobs.db.get_sdk_publish_run", return_value=None),
    )


@pytest.fixture
def inline_worker(monkeypatch):
    """Run each submitted ``sdk.publish`` job at once, as a worker would, before the route waits.

    The route submits to the in-memory queue (``conftest``); this claims the job, runs the real
    handler and records its outcome the way the runner does, so the route's wait finds it done.
    """
    from app import job_submit
    from app.job_handlers import JobContext, job_outcome
    from app.sdk_publish_jobs import SDK_PUBLISH, run_sdk_publish_job

    real_submit = job_submit.submit_job

    def submit(kind, payload, **kwargs):
        job = real_submit(kind, payload, **kwargs)
        queue = job_submit.job_queue()
        (claimed,) = queue.claim("worker-1", [SDK_PUBLISH], limit=1)
        context = JobContext(
            job_id=job.id, kind=job.kind, tenant_id=job.tenant_id, attempt=1, payload=dict(job.payload)
        )
        result, result_ref = job_outcome(run_sdk_publish_job(context), job.tenant_id)
        queue.complete(claimed, result, result_ref)
        return job

    monkeypatch.setattr(job_submit, "submit_job", submit)


def _queued_jobs():
    """Every job in the test's queue."""
    from app import job_submit

    return job_submit.job_queue().list_jobs(tenant_id=_MOCK_AUTH["tenant_id"], limit=50)


# ============================================================================
# Credentials — listing
# ============================================================================
def test_listing_tenant_credentials_requires_projects_view():
    with patch("app.sdk_publish_routes.enforce_permission") as guard, patch(
        "app.sdk_publish_routes.list_credentials", return_value=[]
    ), patch("app.sdk_publish_routes.credential_encryption_configured", return_value=True):
        response = client.get(_TENANT_CREDS)
    assert response.status_code == 200
    guard.assert_called_once()
    assert guard.call_args.args[2:] == (Resource.PROJECTS, Action.VIEW)
    body = response.json()
    assert body["scope"] == "tenant"
    assert body["ecosystems"] == ["npm", "pypi"]
    assert body["encryptionConfigured"] is True


def test_listing_project_credentials_shows_both_scopes():
    with patch("app.sdk_publish_routes.enforce_permission"), _project_lookup(), patch(
        "app.sdk_publish_routes.list_credentials",
        return_value=[_credential(), _credential(scope="project", project_id=_PROJECT)],
    ), patch("app.sdk_publish_routes.credential_encryption_configured", return_value=True):
        response = client.get(_PROJECT_CREDS)
    assert response.status_code == 200
    assert [row["scope"] for row in response.json()["credentials"]] == ["tenant", "project"]


def test_a_credential_response_never_carries_a_token():
    """There is no reveal route, and the listing projection has no field that could hold one."""
    with patch("app.sdk_publish_routes.enforce_permission"), patch(
        "app.sdk_publish_routes.list_credentials", return_value=[_credential()]
    ), patch("app.sdk_publish_routes.credential_encryption_configured", return_value=True):
        response = client.get(_TENANT_CREDS)
    assert _TOKEN not in response.text
    assert "token" not in json.dumps(response.json()["credentials"][0]).replace(
        "tokenPrefix", ""
    ).replace("tokenLength", "").replace("tokenFingerprint", "")


def test_listing_a_project_that_does_not_exist_is_404():
    with patch("app.sdk_publish_routes.enforce_permission"), patch(
        "app.sdk_publish_routes.db.get_project_core", return_value=None
    ), patch("app.sdk_publish_routes.db.get_project_by_slug", return_value=None):
        response = client.get(_PROJECT_CREDS)
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "project-not-found"


# ============================================================================
# Credentials — storing
# ============================================================================
def test_storing_a_tenant_credential_requires_projects_edit_and_is_audited():
    with patch("app.sdk_publish_routes.enforce_permission") as guard, patch(
        "app.sdk_publish_routes.save_credential", return_value=_credential()
    ) as save, patch("app.sdk_publish_routes.db.write_access_audit") as audit:
        response = client.put(f"{_TENANT_CREDS}/npm", json={"token": _TOKEN})
    assert response.status_code == 200
    assert guard.call_args.args[2:] == (Resource.PROJECTS, Action.EDIT)
    assert save.call_args.kwargs["project_id"] is None
    detail = audit.call_args.kwargs["detail"]
    assert audit.call_args.kwargs["action"] == "governance.sdk_registry_credential.update"
    # The audit row records the fingerprint, never the token.
    assert detail["tokenFingerprint"] == "sha256:0123456789abcdef"
    assert _TOKEN not in json.dumps(detail)


def test_storing_a_project_credential_names_the_project():
    with patch("app.sdk_publish_routes.enforce_permission"), _project_lookup(), patch(
        "app.sdk_publish_routes.save_credential",
        return_value=_credential(scope="project", project_id=_PROJECT),
    ) as save, patch("app.sdk_publish_routes.db.write_access_audit"):
        response = client.put(
            f"{_PROJECT_CREDS}/npm",
            json={"token": _TOKEN, "registryUrl": "https://npm.acme.dev/"},
        )
    assert response.status_code == 200
    assert save.call_args.kwargs["project_id"] == _PROJECT
    assert save.call_args.kwargs["registry_url"] == "https://npm.acme.dev/"


def test_an_invalid_token_is_a_422_listing_every_problem():
    with patch("app.sdk_publish_routes.enforce_permission"), patch(
        "app.sdk_publish_routes.save_credential",
        side_effect=RegistryCredentialError("token is required", "registryUrl must be https"),
    ):
        response = client.put(f"{_TENANT_CREDS}/npm", json={"token": "x" * 9})
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "sdk-registry-credential-invalid"
    assert len(detail["errors"]) == 2


def test_an_unconfigured_deployment_answers_503_naming_the_variable():
    with patch("app.sdk_publish_routes.enforce_permission"), patch(
        "app.sdk_publish_routes.save_credential",
        side_effect=EnvelopeEncryptionError("encryption is not configured"),
    ):
        response = client.put(f"{_TENANT_CREDS}/npm", json={"token": _TOKEN})
    assert response.status_code == 503
    assert "APIOME_SDK_REGISTRY_CREDENTIAL_ENCRYPTION_KEYS" in response.json()["detail"]["message"]


def test_a_body_naming_an_unknown_field_is_rejected():
    """``extra="forbid"``: a mis-spelled ``registry_url`` must not silently store a default."""
    with patch("app.sdk_publish_routes.enforce_permission"):
        response = client.put(
            f"{_TENANT_CREDS}/npm", json={"token": _TOKEN, "registry": "https://x.dev"}
        )
    assert response.status_code == 422


# ============================================================================
# Credentials — clearing
# ============================================================================
def test_clearing_a_credential_is_audited_only_when_one_was_stored():
    with patch("app.sdk_publish_routes.enforce_permission"), patch(
        "app.sdk_publish_routes.delete_credential", return_value=True
    ), patch("app.sdk_publish_routes.db.write_access_audit") as audit:
        assert client.delete(f"{_TENANT_CREDS}/npm").json() == {"cleared": True}
    assert audit.call_args.kwargs["action"] == "governance.sdk_registry_credential.clear"

    with patch("app.sdk_publish_routes.enforce_permission"), patch(
        "app.sdk_publish_routes.delete_credential", return_value=False
    ), patch("app.sdk_publish_routes.db.write_access_audit") as audit:
        assert client.delete(f"{_TENANT_CREDS}/npm").json() == {"cleared": False}
    audit.assert_not_called()


def test_clearing_an_unknown_ecosystem_is_422():
    with patch("app.sdk_publish_routes.enforce_permission"), patch(
        "app.sdk_publish_routes.delete_credential",
        side_effect=RegistryCredentialError("ecosystem must be one of npm, pypi"),
    ):
        response = client.delete(f"{_TENANT_CREDS}/gomod")
    assert response.status_code == 422


# ============================================================================
# Publishing
# ============================================================================
_ASYNC = {"Prefer": "respond-async"}


def test_publishing_requires_versions_publish_and_answers_202_with_the_job():
    patches = _publishable()
    with patch("app.sdk_publish_routes.enforce_permission") as guard, _project_lookup(), \
        patches[0], patches[1], patches[2]:
        response = client.post(_PUBLISH, json={"ecosystem": "npm"}, headers=_ASYNC)
    assert response.status_code == 202
    assert guard.call_args.args[2:] == (Resource.VERSIONS, Action.PUBLISH)
    body = response.json()
    from app.sdk_publish_jobs import publish_run_id

    assert body["runId"] == publish_run_id(body["jobId"])
    assert body["state"] == "queued"
    assert body["jobUrl"] == f"/v1/jobs/{body['jobId']}"
    assert body["runUrl"] == f"{_RUNS}/{body['runId']}"
    assert response.headers["Location"] == body["jobUrl"]
    assert int(response.headers["Retry-After"]) >= 1


def test_the_request_builds_and_uploads_nothing():
    """JOB-1.17: the request only checks and submits; the archive is built in the worker."""
    patches = _publishable()
    with patch("app.sdk_publish_routes.enforce_permission"), _project_lookup(), patches[0], \
        patches[1], patches[2], patch("app.sdk_publish_jobs.publish") as run, patch(
            "app.export_source.load_export_source"
        ) as load:
        response = client.post(_PUBLISH, json={"ecosystem": "npm"}, headers=_ASYNC)
    assert response.status_code == 202
    run.assert_not_called()
    load.assert_not_called()
    (job,) = _queued_jobs()
    assert job.kind == "sdk.publish"
    assert job.tenant_id == _MOCK_AUTH["tenant_id"]


def test_a_publish_defaults_to_a_dry_run():
    """Uploading to a public registry is irreversible, so it is never the default."""
    patches = _publishable()
    with patch("app.sdk_publish_routes.enforce_permission"), _project_lookup(), patches[0], \
        patches[1], patches[2]:
        client.post(_PUBLISH, json={"ecosystem": "npm"}, headers=_ASYNC)
    (job,) = _queued_jobs()
    assert job.payload["dry_run"] is True
    assert job.payload["version_record_id"] == _REVISION
    assert job.payload["version_line"] == "1.4.2"
    assert job.payload["project_slug"] == "widgets"
    assert job.payload["actor_id"] == _MOCK_AUTH["user_id"]


def test_publishing_for_real_is_the_deliberate_choice(inline_worker):
    patches = _publishable()
    with patch("app.sdk_publish_routes.enforce_permission"), _project_lookup(), patches[0], \
        patches[1], patches[2], patches[3], patches[4], patch(
            "app.sdk_publish_jobs.publish",
            return_value=_outcome(status=RUN_STATUS_PUBLISHED, dry_run=False),
        ) as run, patch("app.sdk_publish_jobs.db.write_access_audit") as audit:
        response = client.post(_PUBLISH, json={"ecosystem": "npm", "dryRun": False})
    assert response.status_code == 200
    assert run.call_args.kwargs["dry_run"] is False
    body = response.json()
    assert body["status"] == "published"
    assert body["packageVersion"] == "1.4.3"
    assert body["releaseSeries"] == "1.4"
    assert body["regenCounter"] == 3
    assert audit.call_args.kwargs["action"] == "sdk.package_publish"
    assert audit.call_args.kwargs["detail"]["packageName"] == "@acme/widgets-sdk"
    assert audit.call_args.kwargs["actor_id"] == _MOCK_AUTH["user_id"]


def test_the_worker_pins_the_run_id_to_the_job(inline_worker):
    from app.sdk_publish_jobs import publish_run_id

    patches = _publishable()
    with patch("app.sdk_publish_routes.enforce_permission"), _project_lookup(), patches[0], \
        patches[1], patches[2], patches[3], patches[4], patch(
            "app.sdk_publish_jobs.publish", return_value=_outcome()
        ) as run, patch("app.sdk_publish_jobs.db.write_access_audit"):
        client.post(_PUBLISH, json={"ecosystem": "npm"})
    (job,) = _queued_jobs()
    assert run.call_args.kwargs["run_id"] == publish_run_id(job.id)


def test_an_unpublished_revision_cannot_be_released():
    with patch("app.sdk_publish_routes.enforce_permission"), _project_lookup(), patch(
        "app.sdk_publish_routes.resolve_revision_id", return_value=_REVISION
    ), patch(
        "app.sdk_publish_routes.db.get_version_core",
        return_value={**_REVISION_ROW, "published": False},
    ):
        response = client.post(_PUBLISH, json={"ecosystem": "npm"})
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "sdk-publish-not-published"
    assert _queued_jobs() == []


def test_a_revision_of_another_project_is_404():
    with patch("app.sdk_publish_routes.enforce_permission"), _project_lookup(), patch(
        "app.sdk_publish_routes.resolve_revision_id", return_value=_REVISION
    ), patch(
        "app.sdk_publish_routes.db.get_version_core",
        return_value={**_REVISION_ROW, "project_id": "66666666-6666-4666-8666-666666666666"},
    ):
        response = client.post(_PUBLISH, json={"ecosystem": "npm"})
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "sdk-publish-source-unavailable"


def test_an_unresolvable_version_keeps_the_source_loaders_status():
    with patch("app.sdk_publish_routes.enforce_permission"), _project_lookup(), patch(
        "app.sdk_publish_routes.resolve_revision_id",
        side_effect=ExportSourceError("Version '9.9' was not found.", status_code=404),
    ):
        response = client.post(_PUBLISH, json={"ecosystem": "npm", "version": "9.9"})
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "sdk-publish-source-unavailable"


@pytest.mark.parametrize(
    "code, status",
    [
        ("sdk-publish-ecosystem-unsupported", 400),
        ("sdk-publish-credential-missing", 422),
        ("sdk-publish-encryption-unconfigured", 503),
    ],
)
def test_a_preflight_refusal_keeps_its_code_and_status_and_submits_nothing(code, status):
    patches = _publishable()
    with patch("app.sdk_publish_routes.enforce_permission"), _project_lookup(), patches[0], \
        patches[1], patch(
            "app.sdk_publish_routes.preflight",
            side_effect=PublishError(code, "nope", status_code=status, detail={"ecosystem": "npm"}),
        ):
        response = client.post(_PUBLISH, json={"ecosystem": "npm"})
    assert response.status_code == status
    assert response.json()["detail"]["code"] == code
    assert response.json()["detail"]["ecosystem"] == "npm"
    assert _queued_jobs() == []


def test_a_refusal_the_worker_finds_keeps_its_code_and_status(inline_worker):
    patches = _publishable()
    with patch("app.sdk_publish_routes.enforce_permission"), _project_lookup(), patches[0], \
        patches[1], patches[2], patches[3], patches[4], patch(
            "app.sdk_publish_jobs.publish",
            side_effect=PublishError(
                "sdk-publish-version-unavailable", "taken", status_code=409, detail={"releaseSeries": "1.4"}
            ),
        ):
        response = client.post(_PUBLISH, json={"ecosystem": "npm", "dryRun": False})
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert (detail["code"], detail["message"], detail["releaseSeries"]) == (
        "sdk-publish-version-unavailable",
        "taken",
        "1.4",
    )


def test_a_large_run_comes_back_from_object_storage(inline_worker):
    """A run whose log is over the job row's limit is kept by reference and still answered."""
    entries = [{"at": "2026-12-12T00:00:00Z", "step": "build", "level": "info", "message": "x" * 400}] * 200
    patches = _publishable()
    with patch("app.sdk_publish_routes.enforce_permission"), _project_lookup(), patches[0], \
        patches[1], patches[2], patches[3], patches[4], patch(
            "app.sdk_publish_jobs.publish", return_value=_outcome(log=entries)
        ), patch("app.sdk_publish_jobs.db.write_access_audit"):
        response = client.post(_PUBLISH, json={"ecosystem": "npm"})
    assert response.status_code == 200
    assert len(response.json()["log"]) == 200
    (job,) = _queued_jobs()
    assert job.result is None and job.result_ref


def test_a_forbidden_caller_never_submits_a_job():
    with patch(
        "app.sdk_publish_routes.enforce_permission",
        side_effect=HTTPException(status_code=403, detail="denied"),
    ):
        assert client.post(_PUBLISH, json={"ecosystem": "npm"}).status_code == 403
    assert _queued_jobs() == []


# ============================================================================
# History
# ============================================================================
def test_listing_runs_requires_versions_view_and_pages():
    row = {
        "id": _RUN,
        "status": RUN_STATUS_PUBLISHED,
        "dry_run": False,
        "ecosystem": "npm",
        "package_name": "@acme/widgets-sdk",
        "package_version": "1.4.3",
        "release_series": "1.4",
        "regen_counter": 3,
        "project_id": _PROJECT,
    }
    with patch("app.sdk_publish_routes.enforce_permission") as guard, _project_lookup(), patch(
        "app.sdk_publish_routes.db.list_sdk_publish_runs", return_value=[row]
    ) as listed, patch("app.sdk_publish_routes.db.count_sdk_publish_runs", return_value=1):
        response = client.get(f"{_RUNS}?ecosystem=npm&limit=10&offset=5&include_total=true")
    assert response.status_code == 200
    assert guard.call_args.args[2:] == (Resource.VERSIONS, Action.VIEW)
    # One row more than the page is read, to learn whether another page follows (#7196).
    assert listed.call_args.kwargs == {"ecosystem": "npm", "limit": 11, "offset": 5, "cursor": None}
    body = response.json()
    assert body["total"] == 1
    assert body["runs"][0]["packageVersion"] == "1.4.3"


def test_reading_a_run_belonging_to_another_project_is_404():
    with patch("app.sdk_publish_routes.enforce_permission"), _project_lookup(), patch(
        "app.sdk_publish_routes.db.get_sdk_publish_run",
        return_value={"id": _RUN, "project_id": "99999999-9999-4999-8999-999999999999"},
    ):
        response = client.get(f"{_RUNS}/{_RUN}")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "sdk-publish-run-not-found"


def test_reading_a_run_returns_its_log():
    with patch("app.sdk_publish_routes.enforce_permission"), _project_lookup(), patch(
        "app.sdk_publish_routes.db.get_sdk_publish_run",
        return_value={
            "id": _RUN,
            "project_id": _PROJECT,
            "status": RUN_STATUS_PUBLISHED,
            "dry_run": False,
            "ecosystem": "npm",
            "package_name": "@acme/widgets-sdk",
            "package_version": "1.4.3",
            "release_series": "1.4",
            "regen_counter": 3,
            "log": [{"step": "upload", "message": "Published @acme/widgets-sdk@1.4.3."}],
        },
    ):
        response = client.get(f"{_RUNS}/{_RUN}")
    assert response.status_code == 200
    assert response.json()["log"][0]["step"] == "upload"


def test_the_history_page_size_is_bounded():
    with patch("app.sdk_publish_routes.enforce_permission"), _project_lookup():
        assert client.get(f"{_RUNS}?limit=5000").status_code == 422


# --------------------------------------------------------------------------------------------
# Keyset paging (DBP-1.13, #7196)
# --------------------------------------------------------------------------------------------


def _publish_history(count: int = 5) -> list:
    return [
        {"id": f"00000000-0000-4000-8000-{index:012d}", "project_id": _PROJECT, "started_at": stamp}
        for index, stamp in enumerate(stamps(count))
    ]


def test_the_publish_history_pages_by_cursor_to_the_end_without_duplicates():
    rows = _publish_history()
    with patch("app.sdk_publish_routes.enforce_permission"), _project_lookup(), patch(
        "app.sdk_publish_routes.db.list_sdk_publish_runs", side_effect=keyset_rows(rows, "started_at")
    ), patch(
        "app.sdk_publish_routes.db.count_sdk_publish_runs", side_effect=AssertionError("counted")
    ):
        first = client.get(_RUNS, params={"limit": 2}).json()
        seen = walk(lambda params: client.get(_RUNS, params=params), "runs",
                    has_more_key="hasMore", next_cursor_key="nextCursor")
    assert first["total"] is None and first["hasMore"] is True and first["nextCursor"]
    ids = [run["runId"] for run in seen]
    assert ids == sorted((row["id"] for row in rows), reverse=True)
    assert len(ids) == len(set(ids)) == 5


def test_a_malformed_publish_history_cursor_is_a_400_and_the_page_size_is_capped():
    with patch("app.sdk_publish_routes.enforce_permission"), _project_lookup():
        assert client.get(_RUNS, params={"cursor": "not-a-cursor"}).status_code == 400
        assert client.get(_RUNS, params={"limit": 201}).status_code == 422
        assert client.get(_RUNS, params={"offset": 10_001}).status_code == 422
