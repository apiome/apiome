"""Lost push webhook deliveries are taken back, against a live Postgres (#7537; JOB-1.8 #7906).

Before the fix a delivery claimed as ``processing`` by a worker that then stopped stayed there
forever. What only the real schema proves (apiome-db V085, V286, V497):

* a row claimed longer ago than the lease goes back to ``retrying``, due at once, with the lost
  attempt counted and an attempt row saying why — and the claim then takes it again;
* a row whose lost attempt was its last becomes ``dead_letter``;
* a row claimed within the lease, and rows in any other state, are left alone;
* a late write by the stopped worker for the lost attempt fails instead of overwriting the row.

Runs inside one always-rolled-back transaction (the ``tx`` fixture of ``test_usage_index_db``).
Skipped when no database is reachable.
"""

from __future__ import annotations

from typing import Any, Dict, Tuple

import psycopg2
import pytest

from app import outcome_metrics
from app.database import Database
from app.push_webhook_delivery import LEASE_EXPIRED_ERROR, MAX_DELIVERY_ATTEMPTS, reclaim_lost_push_webhook_deliveries
from tests import test_usage_index_db as index_db

tx = index_db.tx

pytestmark = pytest.mark.requires_db

_LEASE = 600


def _event(cursor: Any, tenant: str, *, status: str, attempts: int = 0, claimed_seconds_ago: int = 0) -> str:
    """A direct-URL delivery in ``status``, last touched ``claimed_seconds_ago`` seconds ago."""
    cursor.execute(
        """
        INSERT INTO apiome.push_webhook_delivery_events
          (tenant_id, subscription_id, target_url, event_type, payload, status, attempt_count,
           next_retry_at, updated_at)
        VALUES (%s::uuid, NULL, 'https://hooks.example.com/in', 'test.event', '{}'::jsonb,
                %s::apiome.push_webhook_delivery_status, %s,
                CASE WHEN %s IN ('pending', 'retrying') THEN CURRENT_TIMESTAMP END,
                CURRENT_TIMESTAMP - make_interval(secs => %s))
        RETURNING id::text AS id
        """,
        (tenant, status, attempts, status, claimed_seconds_ago),
    )
    return cursor.fetchone()["id"]


def _row(cursor: Any, event_id: str) -> Dict[str, Any]:
    cursor.execute(
        "SELECT status::text AS status, attempt_count, next_retry_at, last_error "
        "FROM apiome.push_webhook_delivery_events WHERE id = %s::uuid",
        (event_id,),
    )
    return dict(cursor.fetchone())


def _attempts(cursor: Any, event_id: str) -> list:
    cursor.execute(
        "SELECT attempt_number, http_status, error_message FROM apiome.push_webhook_delivery_attempts "
        "WHERE delivery_event_id = %s::uuid ORDER BY attempt_number",
        (event_id,),
    )
    return [dict(r) for r in cursor.fetchall()]


@pytest.fixture
def seeded(tx: Tuple[Database, Any]) -> Dict[str, Any]:
    db, cursor = tx
    # Rows of other tests' tenants must not be counted.
    cursor.execute("UPDATE apiome.push_webhook_delivery_events SET status = 'delivered' WHERE status = 'processing'")
    return {"db": db, "cursor": cursor, "tenant": index_db._tenant(cursor)["tenant"]}


def test_a_delivery_lost_mid_attempt_is_queued_again_with_the_attempt_counted(seeded: Dict[str, Any]) -> None:
    cursor, tenant = seeded["cursor"], seeded["tenant"]
    lost = _event(cursor, tenant, status="processing", attempts=1, claimed_seconds_ago=_LEASE + 60)

    assert reclaim_lost_push_webhook_deliveries(seeded["db"], lease_seconds=_LEASE) == 1

    row = _row(cursor, lost)
    assert (row["status"], row["attempt_count"]) == ("retrying", 2)
    assert row["next_retry_at"] is not None and row["last_error"] == LEASE_EXPIRED_ERROR
    assert _attempts(cursor, lost) == [{"attempt_number": 2, "http_status": None, "error_message": LEASE_EXPIRED_ERROR}]
    # Due at once: the next claim takes it again, with the same event id.
    cursor.execute(
        "SELECT next_retry_at <= CURRENT_TIMESTAMP AS due FROM apiome.push_webhook_delivery_events WHERE id = %s::uuid",
        (lost,),
    )
    assert cursor.fetchone()["due"] is True


def test_a_delivery_lost_on_its_last_attempt_is_dead_lettered(seeded: Dict[str, Any]) -> None:
    cursor, tenant = seeded["cursor"], seeded["tenant"]
    lost = _event(
        cursor, tenant, status="processing", attempts=MAX_DELIVERY_ATTEMPTS - 1, claimed_seconds_ago=_LEASE + 1
    )

    assert reclaim_lost_push_webhook_deliveries(seeded["db"], lease_seconds=_LEASE) == 1

    row = _row(cursor, lost)
    assert (row["status"], row["attempt_count"], row["next_retry_at"]) == ("dead_letter", MAX_DELIVERY_ATTEMPTS, None)


def test_deliveries_taken_back_are_counted_by_what_became_of_them(seeded: Dict[str, Any]) -> None:
    """The dashboard's webhook counter (OPS-1.12, #8185): two go back to the queue, one gives up."""
    cursor, tenant = seeded["cursor"], seeded["tenant"]
    for attempts in (0, 1, MAX_DELIVERY_ATTEMPTS - 1):
        _event(cursor, tenant, status="processing", attempts=attempts, claimed_seconds_ago=_LEASE + 60)
    before = outcome_metrics.webhook_deliveries.counts()

    assert reclaim_lost_push_webhook_deliveries(seeded["db"], lease_seconds=_LEASE) == 3

    after = outcome_metrics.webhook_deliveries.counts()
    assert {name: after[name] - before[name] for name in after if after[name] != before[name]} == {
        "retried": 2,
        "gave_up": 1,
    }


def test_deliveries_within_the_lease_and_in_other_states_are_left_alone(seeded: Dict[str, Any]) -> None:
    cursor, tenant = seeded["cursor"], seeded["tenant"]
    in_flight = _event(cursor, tenant, status="processing", claimed_seconds_ago=_LEASE - 60)
    others = {
        status: _event(cursor, tenant, status=status, claimed_seconds_ago=_LEASE * 10)
        for status in ("pending", "retrying", "delivered", "dead_letter")
    }

    assert reclaim_lost_push_webhook_deliveries(seeded["db"], lease_seconds=_LEASE) == 0

    assert _row(cursor, in_flight)["status"] == "processing"
    for status, event_id in others.items():
        assert _row(cursor, event_id)["status"] == status
        assert _attempts(cursor, event_id) == []


def test_a_late_write_from_the_stopped_worker_cannot_overwrite_the_new_state(seeded: Dict[str, Any]) -> None:
    db, cursor, tenant = seeded["db"], seeded["cursor"], seeded["tenant"]
    lost = _event(cursor, tenant, status="processing", attempts=0, claimed_seconds_ago=_LEASE + 5)
    reclaim_lost_push_webhook_deliveries(db, lease_seconds=_LEASE)
    cursor.execute("SAVEPOINT late_write")

    with pytest.raises(psycopg2.IntegrityError):
        db.finalize_push_webhook_delivery_attempt(
            lost, attempt_number=1, http_status=200, response_body_preview="ok", error_message=None,
            latency_ms=5, new_status="delivered", new_attempt_count=1, next_retry_at=None, last_error=None,
        )
    cursor.execute("ROLLBACK TO SAVEPOINT late_write")
    assert _row(cursor, lost)["status"] == "retrying"


def test_the_reclaim_scan_reads_the_lease_index(seeded: Dict[str, Any]) -> None:
    cursor = seeded["cursor"]
    cursor.execute("SELECT to_regclass('apiome.idx_push_webhook_delivery_events_processing') AS i")
    if not cursor.fetchone()["i"]:
        pytest.skip("V497 not applied")
    cursor.execute("SET LOCAL enable_seqscan = off")
    cursor.execute(
        "EXPLAIN SELECT id FROM apiome.push_webhook_delivery_events WHERE status = 'processing' "
        "AND updated_at < CURRENT_TIMESTAMP - make_interval(secs => 600) ORDER BY updated_at ASC LIMIT 500"
    )
    plan = "\n".join(next(iter(r.values())) for r in cursor.fetchall())
    assert "idx_push_webhook_delivery_events_processing" in plan


def test_a_delivery_never_started_is_handed_back_without_an_attempt(seeded: Dict[str, Any]) -> None:
    db, cursor, tenant = seeded["db"], seeded["cursor"], seeded["tenant"]
    fresh = _event(cursor, tenant, status="processing", attempts=0)
    retried = _event(cursor, tenant, status="processing", attempts=2)
    settled = _event(cursor, tenant, status="delivered", attempts=1)

    assert db.release_unstarted_push_webhook_deliveries([fresh, retried, settled, "not-a-uuid"]) == 2

    assert (_row(cursor, fresh)["status"], _row(cursor, fresh)["attempt_count"]) == ("pending", 0)
    assert (_row(cursor, retried)["status"], _row(cursor, retried)["attempt_count"]) == ("retrying", 2)
    assert _row(cursor, settled)["status"] == "delivered"
    assert _attempts(cursor, fresh) == [] and _attempts(cursor, retried) == []
