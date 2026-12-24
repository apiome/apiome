"""Push webhook delivery retry, attempts, and dead-letter (#2588)."""

from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import httpx

from app.push_webhook_delivery import (
    BACKOFF_AFTER_FAILURE_SEC,
    MAX_DELIVERY_ATTEMPTS,
    deliver_one_due_event,
    process_due_push_webhook_deliveries,
)


class _Client:
    """A stand-in for ``httpx.Client`` / the guarded client: answers every ``stream`` with ``response``.

    Records each request; raises ``response`` instead when it is an exception.
    """

    def __init__(self, response):
        self.response = response
        self.requests = []

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None

    @contextmanager
    def stream(self, method, url, *, content, headers):
        self.requests.append({"method": method, "url": url, "content": content, "headers": dict(headers)})
        if isinstance(self.response, Exception):
            raise self.response
        yield self.response


def _answer(status, text="", headers=None):
    return httpx.Response(status, text=text, headers=headers or {})


def _row(**kwargs):
    base = {
        "event_id": "11111111-1111-1111-1111-111111111111",
        "tenant_id": "550e8400-e29b-41d4-a716-446655440000",
        "subscription_id": "22222222-2222-2222-2222-222222222222",
        "event_type": "test.event",
        "payload": {"k": "v"},
        "event_status": "pending",
        "attempt_count": 0,
        "next_retry_at": None,
        "subscription_url": "https://hooks.example.com/r",
        "subscription_active": True,
        "signing_secret_encrypted": b"x",
    }
    base.update(kwargs)
    return base


def test_constants_bounded_backoff():
    assert MAX_DELIVERY_ATTEMPTS == 4
    assert BACKOFF_AFTER_FAILURE_SEC == (10, 60, 300)


def test_deliver_success_records_delivered():
    db = MagicMock()
    row = _row(attempt_count=0)
    client = _Client(_answer(200, "ok"))
    with (
        patch("app.push_webhook_delivery.decrypt_signing_secret", return_value="secret"),
        patch("app.push_webhook_delivery.build_guarded_client", return_value=client),
    ):
        deliver_one_due_event(db, row)
    db.finalize_push_webhook_delivery_attempt.assert_called_once()
    kw = db.finalize_push_webhook_delivery_attempt.call_args[1]
    assert kw["new_status"] == "delivered"
    assert kw["attempt_number"] == 1
    assert kw["next_retry_at"] is None


def test_inactive_subscription_dead_letter():
    db = MagicMock()
    row = _row(subscription_active=False)
    deliver_one_due_event(db, row)
    db.finalize_push_webhook_delivery_attempt.assert_called_once()
    kw = db.finalize_push_webhook_delivery_attempt.call_args[1]
    assert kw["new_status"] == "dead_letter"


def test_http_failure_schedules_retry():
    db = MagicMock()
    row = _row(attempt_count=0)
    client = _Client(_answer(500, "err"))
    with (
        patch("app.push_webhook_delivery.decrypt_signing_secret", return_value="secret"),
        patch("app.push_webhook_delivery.build_guarded_client", return_value=client),
    ):
        deliver_one_due_event(db, row)
    kw = db.finalize_push_webhook_delivery_attempt.call_args[1]
    assert kw["new_status"] == "retrying"
    assert kw["attempt_number"] == 1
    assert kw["next_retry_at"] is not None


def test_four_failures_dead_letter():
    db = MagicMock()
    row = _row(attempt_count=3)
    client = _Client(_answer(503, "no"))
    with (
        patch("app.push_webhook_delivery.decrypt_signing_secret", return_value="secret"),
        patch("app.push_webhook_delivery.build_guarded_client", return_value=client),
    ):
        deliver_one_due_event(db, row)
    kw = db.finalize_push_webhook_delivery_attempt.call_args[1]
    assert kw["new_status"] == "dead_letter"
    assert kw["attempt_number"] == 4


def test_process_due_calls_until_empty():
    db = MagicMock()
    db.claim_due_push_webhook_deliveries.side_effect = [[_row()], []]
    with (
        patch("app.push_webhook_delivery.deliver_one_due_event") as d,
        patch("app.push_webhook_delivery.build_guarded_client"),
    ):
        n = process_due_push_webhook_deliveries(db, max_events=10)
    assert n == 1
    d.assert_called_once()
    # Each worker hands its thread's connection back after the event (DBP-1.18).
    db.release_connections.assert_called_with(this_thread_only=True)



# ---------------------------------------------------------------------------------------------
# CDG-2.3 (#5962): direct-URL deliveries (team chat) and Retry-After
# ---------------------------------------------------------------------------------------------


def _direct_row(**kwargs):
    return _row(
        subscription_id=None,
        target_url="https://hooks.slack.com/services/T/B/X",
        subscription_url="https://hooks.slack.com/services/T/B/X",
        signing_secret_encrypted=None,
        **kwargs,
    )


def test_a_direct_delivery_is_sent_unsigned_through_the_ssrf_guard():
    db = MagicMock()
    client = _Client(_answer(200, "ok"))
    with (
        patch("app.push_webhook_delivery.decrypt_signing_secret") as decrypt,
        patch("app.push_webhook_delivery.build_guarded_client", return_value=client),
        patch("app.push_webhook_delivery.httpx.Client") as plain,
    ):
        deliver_one_due_event(db, _direct_row())
    decrypt.assert_not_called()
    plain.assert_not_called()
    sent = client.requests[0]
    assert (sent["method"], sent["url"]) == ("POST", "https://hooks.slack.com/services/T/B/X")
    assert "X-Apiome-Signature" not in sent["headers"]
    assert db.finalize_push_webhook_delivery_attempt.call_args[1]["new_status"] == "delivered"


def test_a_refused_destination_is_a_failed_attempt_not_a_crash():
    from app.ssrf_guard import SSRFError

    db = MagicMock()
    with patch("app.push_webhook_delivery.build_guarded_client", return_value=_Client(SSRFError("private address"))):
        deliver_one_due_event(db, _direct_row())
    kw = db.finalize_push_webhook_delivery_attempt.call_args[1]
    assert kw["new_status"] == "retrying" and "private address" in kw["error_message"]


# ---------------------------------------------------------------------------------------------
# RCH-7 (#7530): subscription deliveries go through the SSRF guard too
# ---------------------------------------------------------------------------------------------


def test_a_subscription_delivery_is_sent_through_the_ssrf_guard_without_redirects():
    db = MagicMock()
    client = _Client(_answer(200, "ok"))
    with (
        patch("app.push_webhook_delivery.decrypt_signing_secret", return_value="secret"),
        patch("app.push_webhook_delivery.build_guarded_client", return_value=client) as guarded,
        patch("app.push_webhook_delivery.httpx.Client") as plain,
    ):
        deliver_one_due_event(db, _row())
    plain.assert_not_called()
    guarded.assert_called_once()
    assert guarded.call_args.kwargs["follow_redirects"] is False
    sent = client.requests[0]
    assert sent["url"] == "https://hooks.example.com/r"
    assert sent["headers"]["X-Apiome-Signature"].startswith("sha256=")


def test_a_subscription_to_an_internal_host_is_never_sent_and_keeps_no_preview():
    """The real guard: a subscription URL resolving to a private address is refused before connect."""
    db = MagicMock()
    with (
        patch("app.push_webhook_delivery.decrypt_signing_secret", return_value="secret"),
        patch("app.ssrf_guard._resolve_host_ips", return_value=["10.0.0.5"]),
        patch("app.ssrf_guard.settings.ssrf_allow_private", False),
        patch("httpx.HTTPTransport.handle_request") as transport,
    ):
        deliver_one_due_event(db, _row(subscription_url="https://internal-host.corp/hook"))
    transport.assert_not_called()
    kw = db.finalize_push_webhook_delivery_attempt.call_args[1]
    assert kw["http_status"] is None
    assert kw["response_body_preview"] is None
    assert "non-public address 10.0.0.5" in kw["error_message"]
    assert kw["new_status"] == "retrying"


def test_retry_after_seconds_parses_both_forms():
    from app.push_webhook_delivery import RETRY_AFTER_MAX_SEC, retry_after_seconds

    now = datetime(2026, 10, 18, 12, 0, tzinfo=timezone.utc)
    assert retry_after_seconds("120") == 120
    assert retry_after_seconds("999999") == RETRY_AFTER_MAX_SEC
    assert retry_after_seconds("Sun, 18 Oct 2026 12:05:00 GMT", now=now) == 300
    assert retry_after_seconds("Sun, 18 Oct 2026 11:00:00 GMT", now=now) == 0
    for bad in (None, "", "soon", 30, MagicMock()):
        assert retry_after_seconds(bad) is None


def test_a_rate_limited_delivery_waits_as_long_as_the_receiver_asked():
    db = MagicMock()
    client = _Client(_answer(429, "slow down", headers={"Retry-After": "900"}))
    with (
        patch("app.push_webhook_delivery.decrypt_signing_secret", return_value="secret"),
        patch("app.push_webhook_delivery.build_guarded_client", return_value=client),
    ):
        before = datetime.now(timezone.utc)
        deliver_one_due_event(db, _row(attempt_count=0))
    kw = db.finalize_push_webhook_delivery_attempt.call_args[1]
    assert kw["new_status"] == "retrying"
    waited = (kw["next_retry_at"] - before).total_seconds()
    assert 899 <= waited <= 905, waited


def test_retry_after_on_a_server_error_is_ignored():
    db = MagicMock()
    client = _Client(_answer(500, "err", headers={"Retry-After": "900"}))
    with (
        patch("app.push_webhook_delivery.decrypt_signing_secret", return_value="secret"),
        patch("app.push_webhook_delivery.build_guarded_client", return_value=client),
    ):
        before = datetime.now(timezone.utc)
        deliver_one_due_event(db, _row(attempt_count=0))
    waited = (db.finalize_push_webhook_delivery_attempt.call_args[1]["next_retry_at"] - before).total_seconds()
    assert waited <= BACKOFF_AFTER_FAILURE_SEC[0] + 5


# ---------------------------------------------------------------------------------------------
# JOB-1.8 (#7906): lost deliveries are taken back (#7537); a stuck receiver is bounded (#7544)
# ---------------------------------------------------------------------------------------------


def test_each_tick_takes_back_lost_deliveries_before_it_claims():
    from app.push_webhook_delivery import LEASE_EXPIRED_ERROR, RECLAIM_BATCH

    db = MagicMock()
    order = []
    db.reclaim_stale_push_webhook_deliveries.side_effect = lambda **kw: order.append(("reclaim", kw)) or 2
    db.claim_due_push_webhook_deliveries.side_effect = lambda **kw: order.append(("claim", kw)) or []
    with patch("app.push_webhook_delivery.delivery_lease_seconds", return_value=900):
        process_due_push_webhook_deliveries(db, max_events=10)
    assert [step for step, _ in order] == ["reclaim", "claim"]
    assert order[0][1] == {
        "lease_seconds": 900,
        "max_attempts": MAX_DELIVERY_ATTEMPTS,
        "limit": RECLAIM_BATCH,
        "error": LEASE_EXPIRED_ERROR,
    }


def test_a_failing_reclaim_never_stops_the_tick():
    from app.push_webhook_delivery import reclaim_lost_push_webhook_deliveries

    db = MagicMock()
    db.reclaim_stale_push_webhook_deliveries.side_effect = RuntimeError("database gone")
    assert reclaim_lost_push_webhook_deliveries(db, lease_seconds=600) == 0
    db.claim_due_push_webhook_deliveries.side_effect = [[_row()], []]
    with patch("app.push_webhook_delivery.deliver_one_due_event") as deliver:
        assert process_due_push_webhook_deliveries(db, max_events=10) == 1
    deliver.assert_called_once()


def test_the_tick_gives_its_pool_a_join_timeout():
    db = MagicMock()
    db.reclaim_stale_push_webhook_deliveries.return_value = 0
    with (
        patch("app.sweep_worker_pool.drain_keyed") as drain,
        patch("app.push_webhook_delivery.delivery_join_timeout_seconds", return_value=75.0),
    ):
        drain.return_value.processed = 0
        process_due_push_webhook_deliveries(db)
    assert drain.call_args.kwargs["join_timeout_seconds"] == 75.0


def test_the_tick_hands_back_events_its_pool_never_started():
    db = MagicMock()
    db.reclaim_stale_push_webhook_deliveries.return_value = 0
    with patch("app.sweep_worker_pool.drain_keyed") as drain:
        drain.return_value.processed = 0
        process_due_push_webhook_deliveries(db)
    on_abandon = drain.call_args.kwargs["on_abandon"]
    on_abandon([{"event_id": "e1"}, {"event_id": "e2"}])
    db.release_unstarted_push_webhook_deliveries.assert_called_once_with(["e1", "e2"])


def test_only_the_start_of_a_long_answer_is_read_and_kept():
    db = MagicMock()
    client = _Client(_answer(500, "x" * 100_000))
    with (
        patch("app.push_webhook_delivery.decrypt_signing_secret", return_value="secret"),
        patch("app.push_webhook_delivery.build_guarded_client", return_value=client),
    ):
        deliver_one_due_event(db, _row(attempt_count=0))
    kw = db.finalize_push_webhook_delivery_attempt.call_args[1]
    assert kw["new_status"] == "retrying" and kw["http_status"] == 500
    assert kw["response_body_preview"] == "x" * 1024
