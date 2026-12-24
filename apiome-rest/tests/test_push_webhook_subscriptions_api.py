"""Push webhook subscription API (#2587)."""

import ipaddress
from unittest.mock import patch

import psycopg2.errors
import pytest
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.main import app

client = TestClient(app)

_MOCK_JWT = {
    "tenant_id": "550e8400-e29b-41d4-a716-446655440000",
    "user_id": "user-a",
    "auth_method": "jwt",
}


@pytest.fixture(autouse=True)
def _auth():
    app.dependency_overrides[validate_authentication] = lambda: _MOCK_JWT
    yield
    app.dependency_overrides.pop(validate_authentication, None)


#: Hosts the fake resolver answers with a private address; everything else is public.
_INTERNAL_HOSTS = {"internal-host.corp": ["10.0.0.5"], "metadata.corp": ["169.254.169.254"]}


def _fake_resolve(host):
    """Resolve without the network.

    An IP literal is itself, a host in :data:`_INTERNAL_HOSTS` private, a ``.invalid`` host does
    not resolve (as the real resolver reports it), anything else is public.
    """
    from app.ssrf_guard import SSRFError

    try:
        ipaddress.ip_address(host)
        return [host]
    except ValueError:
        pass
    if host.endswith(".invalid"):
        raise SSRFError(f"could not resolve host '{host}'")
    return _INTERNAL_HOSTS.get(host, ["93.184.216.34"])


@pytest.fixture(autouse=True)
def _dns(monkeypatch):
    """Subscription URLs are SSRF-checked at create and update (#7530): resolve them offline."""
    from app.config import settings

    monkeypatch.setattr("app.ssrf_guard._resolve_host_ips", _fake_resolve)
    monkeypatch.setattr(settings, "ssrf_allow_private", False)


def test_create_rejects_non_https_url():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        r = client.post(
            "/v1/push-webhook-subscriptions/tn",
            json={
                "url": "http://example.com/hook",
                "signingSecret": "x" * 16,
            },
        )
        assert r.status_code == 400
        mdb.create_push_webhook_subscription.assert_not_called()


def test_create_ok():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        mdb.create_push_webhook_subscription.return_value = {
            "id": "11111111-1111-1111-1111-111111111111",
            "url": "https://example.com/hook",
            "active": True,
            "signing_secret_ref": "22222222-2222-2222-2222-222222222222",
            "created_at": None,
            "updated_at": None,
        }
        r = client.post(
            "/v1/push-webhook-subscriptions/tn",
            json={
                "url": "https://example.com/hook/",
                "signingSecret": "supersecretvaluehere",
            },
        )
        assert r.status_code == 200
        body = r.json()
        assert "signingSecret" not in body
        assert body["signingSecretRef"] == "22222222-2222-2222-2222-222222222222"
        assert body["url"] == "https://example.com/hook"
        mdb.create_push_webhook_subscription.assert_called_once()
        ca = mdb.create_push_webhook_subscription.call_args
        assert ca[0][1] == "https://example.com/hook/"  # original url preserved
        assert ca[0][2] == "https://example.com/hook"   # normalized url for dedup
        assert ca[0][3] == "supersecretvaluehere"        # signing_secret


def test_create_duplicate_409():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        mdb.create_push_webhook_subscription.side_effect = psycopg2.errors.UniqueViolation(
            "duplicate key value violates unique constraint"
        )
        r = client.post(
            "/v1/push-webhook-subscriptions/tn",
            json={
                "url": "https://dup.example/webhook",
                "signingSecret": "x" * 16,
            },
        )
        assert r.status_code == 409
        assert r.json()["detail"]["code"] == "WEBHOOK_URL_DUPLICATE"


def test_list_empty():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        mdb.list_push_webhook_subscriptions.return_value = []
        r = client.get("/v1/push-webhook-subscriptions/tn")
        assert r.status_code == 200
        assert r.json() == []


def test_update_requires_field():
    r = client.patch(
        "/v1/push-webhook-subscriptions/tn/11111111-1111-1111-1111-111111111111",
        json={},
    )
    assert r.status_code == 400


def test_update_duplicate_409():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        mdb.update_push_webhook_subscription.side_effect = psycopg2.errors.UniqueViolation(
            "duplicate key value violates unique constraint"
        )
        r = client.patch(
            "/v1/push-webhook-subscriptions/tn/11111111-1111-1111-1111-111111111111",
            json={"url": "https://other.example/h"},
        )
        assert r.status_code == 409


def test_normalize_rejects_userinfo():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        r = client.post(
            "/v1/push-webhook-subscriptions/tn",
            json={
                "url": "https://user:pass@example.com/hook",
                "signingSecret": "x" * 16,
            },
        )
        assert r.status_code == 400
        mdb.create_push_webhook_subscription.assert_not_called()


# ---------------------------------------------------------------------------------------------
# RCH-7 (#7530): an internal destination is refused up front
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url, address",
    [
        ("https://internal-host.corp/hook", "10.0.0.5"),
        ("https://metadata.corp/latest", "169.254.169.254"),
        ("https://127.0.0.1:8443/hook", "127.0.0.1"),
        ("https://[::ffff:10.1.2.3]/hook", "::ffff:10.1.2.3"),
    ],
)
def test_create_refuses_an_internal_destination(url, address):
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        r = client.post(
            "/v1/push-webhook-subscriptions/tn",
            json={"url": url, "signingSecret": "x" * 16},
        )
    assert r.status_code == 400
    assert f"non-public address {address}" in r.json()["detail"]
    mdb.create_push_webhook_subscription.assert_not_called()


def test_create_refuses_a_host_that_does_not_resolve():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        r = client.post(
            "/v1/push-webhook-subscriptions/tn",
            json={"url": "https://nowhere.invalid/hook", "signingSecret": "x" * 16},
        )
    assert r.status_code == 400
    assert "could not resolve host" in r.json()["detail"]
    mdb.create_push_webhook_subscription.assert_not_called()


def test_update_refuses_an_internal_destination():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        r = client.patch(
            "/v1/push-webhook-subscriptions/tn/11111111-1111-1111-1111-111111111111",
            json={"url": "https://internal-host.corp/hook"},
        )
    assert r.status_code == 400
    assert "non-public address 10.0.0.5" in r.json()["detail"]
    mdb.update_push_webhook_subscription.assert_not_called()


def test_update_without_a_url_does_not_resolve_anything(monkeypatch):
    def _must_not_resolve(_host):
        raise AssertionError("no URL was sent, so nothing should be resolved")

    monkeypatch.setattr("app.ssrf_guard._resolve_host_ips", _must_not_resolve)
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        mdb.update_push_webhook_subscription.return_value = {
            "id": "11111111-1111-1111-1111-111111111111",
            "url": "https://example.com/hook",
            "active": False,
            "signing_secret_ref": "ref",
        }
        r = client.patch(
            "/v1/push-webhook-subscriptions/tn/11111111-1111-1111-1111-111111111111",
            json={"active": False},
        )
    assert r.status_code == 200


def test_ssrf_allow_private_lets_a_development_receiver_on_localhost(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "ssrf_allow_private", True)
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        mdb.create_push_webhook_subscription.return_value = {
            "id": "11111111-1111-1111-1111-111111111111",
            "url": "https://127.0.0.1:8443/hook",
            "active": True,
            "signing_secret_ref": "ref",
        }
        r = client.post(
            "/v1/push-webhook-subscriptions/tn",
            json={"url": "https://127.0.0.1:8443/hook", "signingSecret": "x" * 16},
        )
    assert r.status_code == 200
    mdb.create_push_webhook_subscription.assert_called_once()


def test_get_single_ok():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        mdb.get_push_webhook_subscription.return_value = {
            "id": "11111111-1111-1111-1111-111111111111",
            "url": "https://example.com/hook",
            "active": True,
            "signing_secret_ref": "22222222-2222-2222-2222-222222222222",
            "created_at": None,
            "updated_at": None,
        }
        r = client.get(
            "/v1/push-webhook-subscriptions/tn/11111111-1111-1111-1111-111111111111"
        )
        assert r.status_code == 200
        body = r.json()
        assert body["id"] == "11111111-1111-1111-1111-111111111111"
        assert body["signingSecretRef"] == "22222222-2222-2222-2222-222222222222"
        assert "signingSecret" not in body


def test_get_single_not_found():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        mdb.get_push_webhook_subscription.return_value = None
        r = client.get(
            "/v1/push-webhook-subscriptions/tn/00000000-0000-0000-0000-000000000000"
        )
        assert r.status_code == 404


def test_update_not_found():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        mdb.update_push_webhook_subscription.return_value = None
        r = client.patch(
            "/v1/push-webhook-subscriptions/tn/00000000-0000-0000-0000-000000000000",
            json={"active": False},
        )
        assert r.status_code == 404


def test_dead_letter_deliveries_list():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        mdb.list_push_webhook_dead_letter_events.return_value = []
        r = client.get("/v1/push-webhook-subscriptions/tn/deliveries/dead-letter")
        assert r.status_code == 200
        assert r.json() == []


def test_delivery_detail_not_found():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        mdb.get_push_webhook_delivery_event.return_value = None
        r = client.get(
            "/v1/push-webhook-subscriptions/tn/deliveries/11111111-1111-1111-1111-111111111111"
        )
        assert r.status_code == 404


# --- min_severity filter (CTG-3.3, #4477) ---------------------------------


def _sub_row(**overrides):
    row = {
        "id": "11111111-1111-1111-1111-111111111111",
        "url": "https://example.com/hook",
        "active": True,
        "signing_secret_ref": "22222222-2222-2222-2222-222222222222",
        "min_severity": None,
        "created_at": None,
        "updated_at": None,
    }
    row.update(overrides)
    return row


def test_create_with_min_severity():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        mdb.create_push_webhook_subscription.return_value = _sub_row(
            min_severity="breaking"
        )
        r = client.post(
            "/v1/push-webhook-subscriptions/tn",
            json={
                "url": "https://example.com/hook",
                "signingSecret": "supersecretvaluehere",
                "minSeverity": "breaking",
            },
        )
        assert r.status_code == 200
        assert r.json()["minSeverity"] == "breaking"
        ca = mdb.create_push_webhook_subscription.call_args
        assert ca.kwargs["min_severity"] == "breaking"


def test_create_defaults_min_severity_to_none():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        mdb.create_push_webhook_subscription.return_value = _sub_row()
        r = client.post(
            "/v1/push-webhook-subscriptions/tn",
            json={
                "url": "https://example.com/hook",
                "signingSecret": "supersecretvaluehere",
            },
        )
        assert r.status_code == 200
        assert r.json()["minSeverity"] is None
        ca = mdb.create_push_webhook_subscription.call_args
        assert ca.kwargs["min_severity"] is None


def test_create_rejects_unknown_min_severity():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        r = client.post(
            "/v1/push-webhook-subscriptions/tn",
            json={
                "url": "https://example.com/hook",
                "signingSecret": "supersecretvaluehere",
                "minSeverity": "catastrophic",
            },
        )
        assert r.status_code == 422
        mdb.create_push_webhook_subscription.assert_not_called()


def test_update_min_severity_only():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        mdb.update_push_webhook_subscription.return_value = _sub_row(
            min_severity="non-breaking"
        )
        r = client.patch(
            "/v1/push-webhook-subscriptions/tn/11111111-1111-1111-1111-111111111111",
            json={"minSeverity": "non-breaking"},
        )
        assert r.status_code == 200
        assert r.json()["minSeverity"] == "non-breaking"
        ca = mdb.update_push_webhook_subscription.call_args
        assert ca.kwargs["min_severity"] == "non-breaking"
        assert ca.kwargs["update_min_severity"] is True


def test_update_clears_min_severity_with_explicit_null():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        mdb.update_push_webhook_subscription.return_value = _sub_row()
        r = client.patch(
            "/v1/push-webhook-subscriptions/tn/11111111-1111-1111-1111-111111111111",
            json={"minSeverity": None},
        )
        assert r.status_code == 200
        assert r.json()["minSeverity"] is None
        ca = mdb.update_push_webhook_subscription.call_args
        assert ca.kwargs["min_severity"] is None
        assert ca.kwargs["update_min_severity"] is True


def test_update_omitting_min_severity_leaves_it_unchanged():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        mdb.update_push_webhook_subscription.return_value = _sub_row(active=False)
        r = client.patch(
            "/v1/push-webhook-subscriptions/tn/11111111-1111-1111-1111-111111111111",
            json={"active": False},
        )
        assert r.status_code == 200
        ca = mdb.update_push_webhook_subscription.call_args
        assert ca.kwargs["update_min_severity"] is False


def test_get_single_includes_min_severity():
    with patch("app.push_webhook_subscriptions_routes.db") as mdb:
        mdb.get_push_webhook_subscription.return_value = _sub_row(
            min_severity="docs-only"
        )
        r = client.get(
            "/v1/push-webhook-subscriptions/tn/11111111-1111-1111-1111-111111111111"
        )
        assert r.status_code == 200
        assert r.json()["minSeverity"] == "docs-only"
