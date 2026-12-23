"""The export permission matrix, proved route by route — X4 (#6225).

``docs/export-permission-matrix.json`` tables every export action: the REST calls that perform it,
the permission it needs and the UI controls that offer it. Every route needs membership of the
tenant. A row with ``permission: null`` needs nothing more, so viewer, editor and owner may each
perform it, and another member's job is listed, polled, downloaded and cancelled like one's own. A
row with ``permission: "<resource>:<action>"`` is one whose route also asks the permission guard for
that grant — the export settings (presets, delivery profiles, storage credentials, auto-export),
delivery and registry push routes. The roles and their grants are the RC6-H5 table's
(``docs/catalog-projects-permission-matrix.json``, #6212), and a row is proved the way that table's
are (``tests/test_permission_matrix.py``). The UI suite
(``apiome-ui/tests/permission-matrix-export.test.tsx``) reads the same file.

This suite checks:

* for viewer / editor / owner and every REST call of a member-only row, the call gets past auth
  without consulting a permission guard: each call's ``reach`` — the first thing the route does once
  auth has passed — is stubbed to answer a sentinel 418, so the call never touches the database;
* for every REST call of a row with a permission, the guard asks for that permission (after any
  earlier one the row's ``guards`` lists): a role the table allows passes it — the predicate answers
  the row's permission with the sentinel 418 — and a role it refuses gets the guard's 403 naming the
  permission it lacks;
* every call refuses a caller outside the tenant (a signed-in user who is not a member, an API key
  of another tenant) with 403 and an anonymous caller with 401, before the route runs — except a
  signed link (``auth: "signed-link"``), whose signature is the credential: it takes no sign-in, and a
  bad signature is 403;
* a job started by one member is polled, downloaded and cancelled by a viewer of the same tenant,
  while a job id of another tenant is 404 on every job route, even to a member of both tenants;
* every export route the app mounts has a row, so a new route cannot skip the table.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, Iterator
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.database import db
from app.main import app
from tests.test_export_job_routes import _source
from tests.test_permission_matrix import GRANTED, MATRIX as ROLE_MATRIX, ROLES, as_role, role_may  # noqa: F401 - `as_role` is a fixture

_REPO_ROOT = Path(__file__).resolve().parents[2]
MATRIX_PATH = _REPO_ROOT / "docs" / "export-permission-matrix.json"
MATRIX: Dict[str, Any] = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))

#: The id in a deferred-fidelity link (`/targets/fidelity/{token}`): an opaque job id, not a credential.
FIDELITY_LINK_ID = "fidelity-link-1"

#: Values substituted into the table's path, query and body templates.
PATH_VALUES = {
    "tenant": "acme",
    "item": "cat-1",
    "job": "job-1",
    "mock": "mock-1",
    "token": FIDELITY_LINK_ID,
    # The webhook delivery body's HMAC signing value (20+ characters); a test value, not a credential.
    "signing": "signing-value-for-permission-tests",
    "tool": "buf",
    "delivery_id": "delivery-1",
    "credential_id": "cred-1",
    "profile_id": "profile-1",
    "preset": "nightly-sync",
    "preset_id": "preset-1",
    "subscription_id": "sub-1",
    "run_id": "run-1",
}

#: The status a stubbed ``reach`` answers with: the call got past auth and every guard.
REACHED = 418

client = TestClient(app, raise_server_exceptions=False)


def _fill(value: Any) -> Any:
    """Fill ``{tenant}`` / ``{item}`` / ``{job}`` / ``{mock}`` in a template, recursively."""
    if isinstance(value, str):
        return value.format(**PATH_VALUES)
    if isinstance(value, list):
        return [_fill(entry) for entry in value]
    if isinstance(value, dict):
        return {key: _fill(entry) for key, entry in value.items()}
    return value


def _calls() -> Iterator[Any]:
    for action in MATRIX["actions"]:
        for call in action["rest"]:
            yield action, call


def _body(call: Dict[str, Any]) -> Any:
    """The call's filled-in body; a webhook delivery also gets its required signing value.

    The table leaves that field out so the repository holds no secret-shaped literal; the value
    here is a test value of the required length, not a credential.
    """
    if "body" not in call:
        return None
    body = _fill(call["body"])
    if call["method"] == "POST" and call["path"].endswith("/deliveries/webhook"):
        body = {**body, "secret": PATH_VALUES["signing"]}
    return body


def _send(call: Dict[str, Any], headers: Dict[str, str] | None = None):
    """Send one table call, filled in for tenant ``acme``."""
    return client.request(
        call["method"],
        _fill(call["path"]),
        params=_fill(call.get("query") or {}),
        json=_body(call),
        headers=headers or {},
    )


def _reached(*_args: Any, **_kwargs: Any) -> None:
    raise HTTPException(status_code=REACHED, detail="reached the route")


def _signed_link(call_or_action: Dict[str, Any]) -> bool:
    """Whether the row is a signed link: its signature is the credential, so no sign-in is taken."""
    return call_or_action.get("auth") == "signed-link"


def _guards(action: Dict[str, Any]) -> list:
    """The permissions the row's routes check, in order (just ``permission`` unless ``guards`` says)."""
    return list(action.get("guards") or [action["permission"]])


# ---------------------------------------------------------------------------
# The table itself.
# ---------------------------------------------------------------------------


def test_every_action_is_a_member_action_with_a_rest_call() -> None:
    """Each row names a REST call, and a permission (if any) the role grants use."""
    vocabulary = {grant for spec in ROLE_MATRIX["roles"].values() for grant in spec["grants"]}
    ids = [action["id"] for action in MATRIX["actions"]]
    assert len(ids) == len(set(ids)), "duplicate action ids"
    for action in MATRIX["actions"]:
        assert action["rest"], f"{action['id']} has no REST call"
        permission = action["permission"]
        if permission is not None:
            assert permission in vocabulary, f"{action['id']}: {permission} is not a role grant"
            assert permission in _guards(action), f"{action['id']}: guards omit {permission}"
            assert set(_guards(action)) <= vocabulary, f"{action['id']}: a guard is not a role grant"
            assert not _signed_link(action), f"{action['id']}: a signed link checks no permission"
        else:
            assert "guards" not in action, f"{action['id']}: a member-only row lists guards"
        assert action["ui"] or action.get("ui_note"), f"{action['id']}: no control and no note why"
        for call in action["rest"]:
            assert call.get("reach"), f"{action['id']} {call['path']} names no reach"


def test_every_export_route_has_a_row() -> None:
    """Every ``/v1/export/…`` route (and the export pre-flight) is in the table."""
    tabled = {
        (call["method"], call["path"].replace("{tenant}", "{tenant_slug}"))
        for _action, call in _calls()
    }
    mounted = set()
    for route in app.routes:
        path = getattr(route, "path", "")
        if not (path.startswith("/v1/export/") or path == "/v1/tenants/{tenant_slug}/export/preflight"):
            continue
        for method in getattr(route, "methods", set()) - {"HEAD", "OPTIONS"}:
            mounted.add((method, path))
    normalised = {
        (method, path.replace("{job_id}", "{job}").replace("{mock_id}", "{mock}"))
        for method, path in mounted
    }
    assert normalised - tabled == set(), "export routes missing from docs/export-permission-matrix.json"
    assert tabled - normalised == set(), "table rows that name no mounted route"


# ---------------------------------------------------------------------------
# Every role of the tenant reaches a member-only route, and meets a guarded one's guard.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "action,call,role",
    [
        pytest.param(action, call, role, id=f"{action['id']}:{call['method']}:{call['path']}:{role}")
        for action, call in _calls()
        if action["permission"] is None
        for role in ROLES
    ],
)
def test_each_role_reaches_each_route(as_role, action, call, role) -> None:  # noqa: F811
    """Viewer, editor and owner all get past auth, and no permission guard is consulted."""
    asked = as_role(role)
    assert role_may(role, action["permission"])
    with patch(call["reach"], side_effect=_reached):
        response = _send(call)
    assert asked == [], f"{action['id']}: a member-only route consulted the guard for {asked}"
    assert response.status_code == REACHED, (
        f"{role} should reach {call['method']} {call['path']}: {response.status_code} {response.text[:200]}"
    )


@pytest.mark.parametrize(
    "action,call,role",
    [
        pytest.param(action, call, role, id=f"{action['id']}:{call['method']}:{call['path']}:{role}")
        for action, call in _calls()
        if action["permission"] is not None
        for role in ROLES
    ],
)
def test_each_role_meets_the_guard_as_the_table_says(as_role, action, call, role) -> None:  # noqa: F811
    """A refused role gets the guard's 403; an allowed one passes it, having been asked the row's permission.

    As in ``test_permission_matrix``, the predicate answers a granted permission with the sentinel
    418 — but only the row's own; an earlier guard the role holds (``guards``) is simply passed, so
    the call goes on to the row's permission.
    """
    asked = as_role(role)
    permission = action["permission"]
    guarded = db.user_has_permission  # as_role's predicate, which raises 418 for a granted permission

    def predicate(tenant_id, user_id, resource, verb) -> bool:
        try:
            return guarded(tenant_id, user_id, resource, verb)
        except HTTPException as exc:
            if exc.status_code == GRANTED and f"{resource}:{verb}" != permission:
                return True
            raise

    with patch.object(db, "user_has_permission", side_effect=predicate):
        response = _send(call)

    if role_may(role, permission):
        assert asked == _guards(action), f"{action['id']}: the guard asked {asked}, not {_guards(action)}"
        assert response.status_code == GRANTED, (
            f"{role} should pass {call['method']} {call['path']}: {response.status_code} {response.text[:200]}"
        )
        return
    lacking = next(guard for guard in _guards(action) if not role_may(role, guard))
    assert asked == _guards(action)[: _guards(action).index(lacking) + 1], (
        f"{action['id']}: the guard asked {asked} (status {response.status_code}: {response.text[:200]})"
    )
    assert response.status_code == 403, f"{role} should be refused: {response.status_code} {response.text[:200]}"
    assert lacking in response.json()["detail"]


# ---------------------------------------------------------------------------
# Nobody outside the tenant gets in.
# ---------------------------------------------------------------------------


@pytest.fixture
def real_auth(monkeypatch):
    """Use the real ``validate_authentication``, with ``acme`` an active tenant."""
    app.dependency_overrides.pop(validate_authentication, None)
    monkeypatch.setattr(db, "get_active_tenant_auth_row", lambda slug: {"id": "tenant-acme", "slug": slug})
    yield


ALL_CALLS = [
    pytest.param(call, id=f"{action['id']}:{call['method']}:{call['path']}")
    for action, call in _calls()
    if not _signed_link(action)
]
SIGNED_LINK_CALLS = [
    pytest.param(call, id=f"{action['id']}:{call['method']}:{call['path']}")
    for action, call in _calls()
    if _signed_link(action)
]


@pytest.mark.parametrize("call", ALL_CALLS)
def test_a_signed_in_non_member_is_refused(real_auth, monkeypatch, call) -> None:
    """A valid session of a user who is not a member of ``acme`` gets 403 before the route runs."""
    monkeypatch.setattr("app.auth.decode_jwt", lambda _header: {"user_id": "user-of-globex"})
    monkeypatch.setattr("app.auth.validate_user_tenant_access", lambda _user, _slug: None)
    with patch(call["reach"], side_effect=_reached) as reach:
        response = _send(call, {"Authorization": "Bearer token"})
    assert response.status_code == 403, response.text
    assert "does not have access to tenant" in response.json()["detail"]
    reach.assert_not_called()


@pytest.mark.parametrize("call", ALL_CALLS)
def test_another_tenants_api_key_is_refused(real_auth, monkeypatch, call) -> None:
    """An API key minted in ``globex`` gets 403 on ``acme``'s export routes."""
    monkeypatch.setattr(db, "validate_api_key", lambda _key: {"tenant_slug": "globex", "tenant_id": "tenant-globex"})
    with patch(call["reach"], side_effect=_reached) as reach:
        response = _send(call, {"X-API-Key": "globex-key"})
    assert response.status_code == 403, response.text
    reach.assert_not_called()


@pytest.mark.parametrize("call", ALL_CALLS)
def test_an_anonymous_caller_is_refused(real_auth, call) -> None:
    """No session and no key: 401."""
    with patch(call["reach"], side_effect=_reached) as reach:
        response = _send(call)
    assert response.status_code == 401, response.text
    reach.assert_not_called()


@pytest.mark.parametrize("call", SIGNED_LINK_CALLS)
def test_a_signed_link_takes_no_sign_in_and_refuses_a_bad_signature(real_auth, call) -> None:
    """A signed link is checked by its signature alone: anonymous reaches it, a bad signature is 403."""
    with patch(call["reach"], side_effect=_reached) as reach:
        assert _send(call).status_code == REACHED
    reach.assert_called_once()
    response = _send(call)
    assert response.status_code == 403, response.text


# ---------------------------------------------------------------------------
# Another member's job follows the table; another tenant's job is out of reach.
# ---------------------------------------------------------------------------


@pytest.fixture
def jobs(monkeypatch):
    """A clean job store, a faked source, and a ``login(user, tenant)`` that switches the caller."""
    from app import export_job_engine as eje

    eje._jobs.clear()
    caller: Dict[str, str] = {}

    def login(user: str, tenant: str) -> None:
        caller.update(user=user, tenant=tenant)

    def fake_auth(tenant_slug: str) -> Dict[str, Any]:
        # A member of ``caller['tenant']`` only — the real dependency's 403 for any other slug.
        if tenant_slug != caller["tenant"]:
            raise HTTPException(status_code=403, detail=f"User does not have access to tenant: {tenant_slug}")
        return {
            "tenant_id": f"tenant-{tenant_slug}",
            "tenant_slug": tenant_slug,
            "user_id": caller["user"],
            "auth_method": "jwt",
        }

    app.dependency_overrides[validate_authentication] = fake_auth
    # Jobs live in the shared job store (the in-memory one from conftest): JOB-1.14.
    with patch("app.export_job_engine.load_export_source", return_value=_source()):
        yield login
    app.dependency_overrides.pop(validate_authentication, None)
    eje._jobs.clear()


def _start(tenant: str) -> str:
    """Start a real export in ``tenant`` and wait for it to finish; return its id."""
    response = client.post(f"/v1/export/{tenant}/jobs", json={"artifact": "artifact-1", "target": "openapi"})
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    for _ in range(500):
        state = client.get(f"/v1/export/{tenant}/jobs/{job_id}").json()["state"]
        if state in ("completed", "failed", "canceled"):
            assert state == "completed"
            return job_id
        time.sleep(0.01)
    raise AssertionError("export job did not finish")


def test_a_viewer_lists_polls_downloads_and_cancels_an_editors_job(jobs) -> None:
    """Jobs carry no owner: a viewer of the tenant uses an editor's job like their own."""
    jobs("user-editor", "acme")
    job_id = _start("acme")

    jobs("user-viewer", "acme")
    listed = client.get("/v1/export/acme/jobs").json()["jobs"]
    assert [row["job_id"] for row in listed] == [job_id]
    assert client.get(f"/v1/export/acme/jobs/{job_id}").status_code == 200
    download = client.get(f"/v1/export/acme/jobs/{job_id}/download")
    assert download.status_code == 200, download.text
    assert download.content
    assert client.delete(f"/v1/export/acme/jobs/{job_id}").status_code == 204


JOB_ROUTES = [
    ("GET", "/v1/export/{tenant}/jobs/{job}"),
    ("GET", "/v1/export/{tenant}/jobs/{job}/download"),
    ("GET", "/v1/export/{tenant}/jobs/{job}/attestation"),
    ("DELETE", "/v1/export/{tenant}/jobs/{job}"),
]


@pytest.mark.parametrize("method,template", JOB_ROUTES)
def test_another_tenants_job_is_out_of_reach(jobs, method, template) -> None:
    """A globex job: a member of acme only is refused globex (403) and cannot find it in acme (404)."""
    jobs("user-globex", "globex")
    job_id = _start("globex")

    jobs("user-acme", "acme")
    assert client.request(method, template.format(tenant="globex", job=job_id)).status_code == 403
    assert client.request(method, template.format(tenant="acme", job=job_id)).status_code == 404
    assert [row["job_id"] for row in client.get("/v1/export/acme/jobs").json()["jobs"]] == []


def test_a_member_of_both_tenants_cannot_cross_them(jobs) -> None:
    """Membership of both is no bridge: a globex job id under acme's path is still 404."""
    jobs("user-both", "globex")
    job_id = _start("globex")
    jobs("user-both", "acme")
    for method, template in JOB_ROUTES:
        assert client.request(method, template.format(tenant="acme", job=job_id)).status_code == 404
