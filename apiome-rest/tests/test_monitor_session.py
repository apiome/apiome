"""The monitor site's session in apiome-rest (OPS-1.26, #8383).

Pins :mod:`app.monitor_session` and :mod:`app.monitor_routes`:

* a token minted the way apiome-ui mints it verifies; a forged, expired or signed-out one does not;
* an admin session never opens a monitor route, and a monitor session never opens an admin route;
* with ``MONITOR_PASSWORD`` unset every ``/v1/monitor`` route answers 404;
* the same password (or secret) for both sites is refused at start-up;
* the sign-out list works with PostgreSQL stopped: memory first, PostgreSQL second, and after a
  restart a token older than the process is refused until the list is read;
* the monitor site is read-only: the routes under ``/v1/monitor`` are listed, and the test fails
  when one accepts a write other than signing out; a write made with a monitor session is refused.

PostgreSQL is :func:`app.monitor_session._db_execute`, replaced by :class:`FakeDatabase`.
"""

from __future__ import annotations

import base64
import hmac
import json
import threading
import time
from hashlib import sha256

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app import monitor_session
from app.config import settings
from app.main import app
from app.monitor_routes import (
    MONITOR_PREFIX,
    MONITOR_WRITE_ROUTES,
    SAFE_METHODS,
    _carries_monitor_session,
    refuses_write,
)
from app.monitor_session import (
    read_monitor_session_claims,
    reset_monitor_revocations_for_tests,
    revoke_monitor_session,
    validate_monitor_settings,
    verify_monitor_session_token,
)

client = TestClient(app)

_MONITOR_SECRET = "test-monitor-session-secret"
_ADMIN_SECRET = "test-admin-session-secret"
_JTI = "6f1c1f2e-0d7a-4b8e-9a51-3f4c2b1d0e9a"
_OTHER_JTI = "00000000-0000-4000-8000-000000000001"
_HOUR_MS = 60 * 60 * 1000


def _now_ms() -> int:
    return int(time.time() * 1000)


def _mint(
    key: str = _MONITOR_SECRET,
    *,
    v: int = 1,
    sub: str = "monitor",
    jti: str = _JTI,
    iat: int | None = None,
    exp: int | None = None,
) -> str:
    """Mint a token the way apiome-ui's ``mintSignedSessionToken`` does."""
    issued = iat if iat is not None else _now_ms()
    payload = {"v": v, "sub": sub, "jti": jti, "iat": issued, "exp": exp if exp is not None else issued + 8 * _HOUR_MS}
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    digest = hmac.new(key.encode(), encoded.encode(), sha256).digest()
    return f"{encoded}.{base64.urlsafe_b64encode(digest).rstrip(b'=').decode()}"


def _admin_token() -> str:
    """An admin console token, as the provider-config tests mint it."""
    return _mint(_ADMIN_SECRET, v=2, sub="admin", iat=0, exp=9_999_999_999_999)


class FakeDatabase:
    """Stand-in for ``apiome.monitor_session_revocations``; ``down`` fails every call."""

    def __init__(self) -> None:
        self.down = False
        self.rows: dict[str, int] = {}
        self.calls = 0

    def __call__(self, sql: str, params: tuple = ()) -> list:
        self.calls += 1
        if self.down:
            raise ConnectionError("could not connect to server")
        if sql.startswith("INSERT"):
            self.rows[params[0]] = int(params[1])
            return [{"jti": params[0]}]
        if "WHERE jti = %s" in sql:
            exp = self.rows.get(params[0])
            return [] if exp is None else [{"exp": exp}]
        if sql.startswith("SELECT jti::text"):
            return [{"jti": jti, "exp": exp} for jti, exp in self.rows.items()]
        return []


@pytest.fixture(autouse=True)
def database(monkeypatch):
    """A fresh fake PostgreSQL and an empty sign-out list for each test, as after a long uptime."""
    fake = FakeDatabase()
    monkeypatch.setattr(monitor_session, "_db_execute", fake)
    monkeypatch.setattr("app.admin_session.is_admin_session_revoked", lambda jti: False)
    reset_monitor_revocations_for_tests(started_at_ms=0)
    yield fake
    reset_monitor_revocations_for_tests(started_at_ms=0)


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    """Both sites on, with different passwords and secrets."""
    monkeypatch.setattr(settings, "monitor_password", "monitor-password")
    monkeypatch.setattr(settings, "monitor_session_secret", _MONITOR_SECRET)
    monkeypatch.setattr(settings, "admin_password", "admin-password")
    monkeypatch.setattr(settings, "admin_session_secret", _ADMIN_SECRET)


# ---------------------------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------------------------


def test_a_token_minted_like_the_ui_verifies():
    assert verify_monitor_session_token(_mint()) is True


def test_the_key_is_derived_from_the_password_without_a_secret(monkeypatch):
    monkeypatch.setattr(settings, "monitor_session_secret", None)
    assert verify_monitor_session_token(_mint("apiome-monitor-session:monitor-password")) is True
    assert verify_monitor_session_token(_mint(_MONITOR_SECRET)) is False


@pytest.mark.parametrize(
    "token",
    [
        _mint("not-the-key"),
        _mint(sub="admin"),
        _mint(v=2),
        _mint(jti="not-a-uuid"),
        "monitor",
        "",
        None,
    ],
)
def test_a_forged_token_is_refused(token):
    assert verify_monitor_session_token(token) is False


def test_an_expired_token_is_refused():
    issued = _now_ms() - 9 * _HOUR_MS
    assert verify_monitor_session_token(_mint(iat=issued, exp=issued + 8 * _HOUR_MS)) is False


def test_an_admin_token_is_refused_even_under_a_shared_key(monkeypatch):
    monkeypatch.setattr(settings, "monitor_session_secret", _ADMIN_SECRET)
    assert verify_monitor_session_token(_admin_token()) is False


def test_the_site_off_refuses_every_token(monkeypatch):
    monkeypatch.setattr(settings, "monitor_password", None)
    assert verify_monitor_session_token(_mint()) is False


# ---------------------------------------------------------------------------------------------
# Start-up
# ---------------------------------------------------------------------------------------------


def test_the_same_password_for_both_sites_is_refused(monkeypatch):
    monkeypatch.setattr(settings, "monitor_password", "admin-password")
    with pytest.raises(RuntimeError, match="MONITOR_PASSWORD is the same as ADMIN_PASSWORD"):
        validate_monitor_settings()


def test_the_same_session_secret_for_both_sites_is_refused(monkeypatch):
    monkeypatch.setattr(settings, "monitor_session_secret", _ADMIN_SECRET)
    with pytest.raises(RuntimeError, match="MONITOR_SESSION_SECRET is the same"):
        validate_monitor_settings()


def test_different_settings_or_the_site_off_start(monkeypatch):
    validate_monitor_settings()
    monkeypatch.setattr(settings, "monitor_password", None)
    monkeypatch.setattr(settings, "admin_password", None)
    validate_monitor_settings()


# ---------------------------------------------------------------------------------------------
# The sign-out list
# ---------------------------------------------------------------------------------------------


def test_a_signed_out_token_is_refused_and_postgresql_has_it(database):
    token = _mint()
    claims = read_monitor_session_claims(token)
    assert revoke_monitor_session(claims["jti"], claims["exp"]) is True
    assert database.rows[_JTI] == claims["exp"]
    assert verify_monitor_session_token(token) is False
    assert verify_monitor_session_token(_mint(jti=_OTHER_JTI)) is True


def test_a_sign_out_written_by_the_ui_is_read_from_postgresql(database):
    token = _mint()
    assert verify_monitor_session_token(token) is True
    database.rows[_JTI] = _now_ms() + _HOUR_MS
    assert verify_monitor_session_token(token) is False


def test_with_postgresql_stopped_a_new_session_works_and_a_signed_out_one_is_refused(database):
    database.down = True
    token = _mint()
    assert verify_monitor_session_token(token) is True
    claims = read_monitor_session_claims(token)
    assert revoke_monitor_session(claims["jti"], claims["exp"]) is False
    assert verify_monitor_session_token(token) is False


def test_a_sign_out_made_while_postgresql_was_down_is_written_later(database, monkeypatch):
    database.down = True
    claims = read_monitor_session_claims(_mint())
    revoke_monitor_session(claims["jti"], claims["exp"])
    database.down = False
    monkeypatch.setitem(monitor_session._state, "database_quiet_until", 0.0)
    verify_monitor_session_token(_mint(jti=_OTHER_JTI))
    assert _JTI in database.rows


def test_postgresql_is_not_asked_again_while_it_is_down(database):
    database.down = True
    verify_monitor_session_token(_mint())
    calls = database.calls
    verify_monitor_session_token(_mint(jti=_OTHER_JTI))
    assert database.calls == calls


def test_a_postgresql_that_hangs_holds_a_check_for_a_moment_only(database, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(monitor_session, "DATABASE_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(monitor_session, "_db_execute", lambda sql, params=(): release.wait(10) and [])
    began = time.monotonic()
    try:
        assert verify_monitor_session_token(_mint()) is True
        assert verify_monitor_session_token(_mint(jti=_OTHER_JTI)) is True
        assert time.monotonic() - began < 2
    finally:
        release.set()


def test_after_a_restart_an_older_token_is_refused_until_the_list_is_read(database):
    older = _mint(iat=_now_ms() - 60_000)
    reset_monitor_revocations_for_tests(started_at_ms=_now_ms())
    database.down = True
    assert verify_monitor_session_token(older) is False
    assert verify_monitor_session_token(_mint(jti=_OTHER_JTI, iat=_now_ms() + 1)) is True


def test_once_the_list_is_read_it_answers_from_memory(database):
    issued = _now_ms() - 60_000
    database.rows[_OTHER_JTI] = issued + 8 * _HOUR_MS
    reset_monitor_revocations_for_tests(started_at_ms=_now_ms())
    assert verify_monitor_session_token(_mint(iat=issued)) is True
    database.down = True
    assert verify_monitor_session_token(_mint(iat=issued)) is True
    assert verify_monitor_session_token(_mint(jti=_OTHER_JTI, iat=issued)) is False


# ---------------------------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------------------------


def test_get_session_answers_for_a_monitor_session():
    response = client.get(f"{MONITOR_PREFIX}/session", headers={"X-Monitor-Session": _mint()})
    assert response.status_code == 200
    assert response.json()["subject"] == "monitor"


def test_get_session_reads_the_cookie_too():
    response = client.get(f"{MONITOR_PREFIX}/session", headers={"Cookie": f"monitor_session={_mint()}"})
    assert response.status_code == 200


def test_get_session_without_a_session_is_a_401():
    assert client.get(f"{MONITOR_PREFIX}/session").status_code == 401


def test_get_session_with_a_forged_session_is_a_403():
    response = client.get(f"{MONITOR_PREFIX}/session", headers={"X-Monitor-Session": _mint("x")})
    assert response.status_code == 403


def test_an_admin_session_does_not_open_a_monitor_route():
    response = client.get(f"{MONITOR_PREFIX}/session", headers={"X-Admin-Session": _admin_token()})
    assert response.status_code == 401
    response = client.get(f"{MONITOR_PREFIX}/session", headers={"X-Monitor-Session": _admin_token()})
    assert response.status_code == 403


def test_a_monitor_session_does_not_open_an_admin_route():
    response = client.get("/v1/admin/signup-policy", headers={"X-Admin-Session": _mint()})
    assert response.status_code == 403
    response = client.get("/v1/admin/signup-policy", headers={"X-Monitor-Session": _mint()})
    assert response.status_code == 401


def test_sign_out_ends_the_session_at_once(database):
    token = _mint()
    response = client.delete(f"{MONITOR_PREFIX}/session", headers={"X-Monitor-Session": token})
    assert response.status_code == 200
    assert response.json() == {"signed_out": True, "database": True}
    after = client.get(f"{MONITOR_PREFIX}/session", headers={"X-Monitor-Session": token})
    assert after.status_code == 403


def test_sign_out_with_postgresql_stopped_still_refuses_the_cookie(database):
    database.down = True
    token = _mint()
    response = client.delete(f"{MONITOR_PREFIX}/session", headers={"X-Monitor-Session": token})
    assert response.json() == {"signed_out": True, "database": False}
    after = client.get(f"{MONITOR_PREFIX}/session", headers={"X-Monitor-Session": token})
    assert after.status_code == 403


def test_sign_out_without_a_session_is_a_401():
    assert client.delete(f"{MONITOR_PREFIX}/session").status_code == 401


def test_sign_out_of_a_forged_token_signs_nothing_out():
    response = client.delete(f"{MONITOR_PREFIX}/session", headers={"X-Monitor-Session": "forged.token"})
    assert response.json() == {"signed_out": False, "database": False}


@pytest.mark.parametrize("method", ["GET", "DELETE", "POST", "PUT"])
def test_with_the_site_off_every_monitor_route_is_a_404(monkeypatch, method):
    monkeypatch.setattr(settings, "monitor_password", None)
    response = client.request(method, f"{MONITOR_PREFIX}/session", headers={"X-Monitor-Session": _mint()})
    assert response.status_code == 404


# ---------------------------------------------------------------------------------------------
# Read-only
# ---------------------------------------------------------------------------------------------


def _monitor_routes() -> list[tuple[str, str]]:
    """Every (method, path) the API serves under the monitor prefix."""
    found = []
    for route in app.routes:
        if isinstance(route, APIRoute) and route.path.startswith(MONITOR_PREFIX):
            found.extend((method, route.path) for method in sorted(route.methods))
    return found


def test_the_monitor_routes_are_listed():
    assert ("GET", f"{MONITOR_PREFIX}/session") in _monitor_routes()


def test_no_monitor_route_accepts_a_write_but_signing_out():
    writes = [
        (method, path)
        for method, path in _monitor_routes()
        if method not in SAFE_METHODS and (method, path) not in MONITOR_WRITE_ROUTES
    ]
    assert writes == []


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_a_write_with_a_monitor_session_is_refused_anywhere(method):
    response = client.request(method, "/v1/projects", headers={"X-Monitor-Session": _mint()})
    assert response.status_code == 405
    assert response.json() == {"detail": "The monitor site is read-only."}


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH"])
def test_a_write_to_a_monitor_route_is_refused(method):
    response = client.request(method, f"{MONITOR_PREFIX}/session", headers={"X-Monitor-Session": _mint()})
    assert response.status_code == 405


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_a_write_with_a_monitor_cookie_is_refused_anywhere(method):
    for path in ("/v1/projects", "/v1/admin/users"):
        response = client.request(
            method, path, headers={"Cookie": f"other=1; monitor_session={_mint()}"}
        )
        assert response.status_code == 405
        assert response.json() == {"detail": "The monitor site is read-only."}


def test_a_read_with_a_monitor_cookie_and_sign_out_are_not_refused():
    cookie = {"Cookie": f"monitor_session={_mint()}"}
    assert client.get("/v1/projects", headers=cookie).status_code != 405
    assert client.delete(f"{MONITOR_PREFIX}/session", headers=cookie).status_code != 405


def test_carries_monitor_session_reads_the_header_and_the_cookie_by_name():
    assert _carries_monitor_session([(b"X-Monitor-Session", b"x")]) is True
    assert _carries_monitor_session([(b"cookie", b"a=1; monitor_session=x")]) is True
    assert _carries_monitor_session([(b"cookie", b"not_monitor_session=x; admin_session=y")]) is False
    assert _carries_monitor_session([(b"cookie", b"a=monitor_session")]) is False
    assert _carries_monitor_session([]) is False


def test_refuses_write_lets_reads_and_sign_out_through():
    assert refuses_write("GET", "/v1/projects", True) is False
    assert refuses_write("DELETE", f"{MONITOR_PREFIX}/session", True) is False
    assert refuses_write("DELETE", f"{MONITOR_PREFIX}/session/", False) is False
    assert refuses_write("POST", "/v1/projects", False) is False
    assert refuses_write("POST", "/v1/monitoring", False) is False
    assert refuses_write("POST", f"{MONITOR_PREFIX}/panels", False) is True
