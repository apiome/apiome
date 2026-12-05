"""Agreement data usage against a live Postgres — CAG-2.4 (#6984).

What only the real schema (apiome-db V489) and the real SQL prove:

* usage limits are saved with the data sharing, versioned and copied into a renewal's successor;
* only an agreement in effect takes reports, and only for classes it shares;
* a retried event (same ``external_id``) counts once;
* the daily totals, levels (80 % yellow, 100 % red), permitted types and the compliance read follow
  the log;
* reaching yellow claims a warning once; reaching red claims an alert, opens one breach of the
  data-sharing clause and makes the agreement ``violated``; a second red day keeps the one breach;
* the access log pages and filters by day, type, party and class;
* the alert and log rows are write-once;
* the retention purge keeps an agreement in effect, and deletes an ended one's log after its archive
  period.

Runs inside one always-rolled-back transaction. Skipped when no database is reachable or V489 is
not applied.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Tuple

import psycopg2
import pytest

from app.agreement_data_sharing_model import DataSharingBody
from app.agreement_data_sharing_store import read_data_sharing, read_data_sharing_spec, save_data_sharing
from app.agreement_lifecycle_store import CODE_NOT_IN_EFFECT, list_breaches
from app.agreement_model import AgreementContent
from app.agreement_negotiation_store import approve_agreement, participant_user_ids
from app.agreement_signing_model import AgreementSignBody
from app.agreement_signing_store import sign_agreement
from app.agreement_store import (
    AgreementConflictError,
    AgreementNotFoundError,
    create_agreement,
    read_agreement,
    read_version,
    transition_agreement,
)
from app.agreement_usage_model import AgreementUsageEventsBody, AgreementUsageSettingsBody, breach_term_id
from app.agreement_usage_store import (
    CODE_UNKNOWN_SHARED_CLASS,
    AgreementUsageError,
    list_usage_events,
    purge_expired_usage,
    read_usage_settings,
    report_usage,
    save_usage_settings,
    usage_compliance,
    usage_summary,
)
from app.consumer_contract_store import ConsumerActor
from tests import test_usage_index_db as index_db
from tests.test_agreement_data_sharing_store_db import CUSTOMER, ORDER, _class_schema, _query

tx = index_db.tx

pytestmark = pytest.mark.requires_db

ADA = ConsumerActor(user_id=None, label="ada@example.com")
GATEWAY = ConsumerActor(user_id=None, label="gateway key", kind="api_key")
NOW = datetime.now(timezone.utc)
TODAY = NOW.date()


@pytest.fixture
def env(tx: Tuple[Any, Any]) -> Iterator[Dict[str, Any]]:
    """Two tenants; tenant a has two captured classes."""
    db, cursor = tx
    cursor.execute("SELECT to_regclass('apiome.agreement_usage_event') AS t")
    if not cursor.fetchone()["t"]:
        pytest.skip("V489 not applied")
    a = index_db._tenant(cursor)["tenant"]
    b = index_db._tenant(cursor)["tenant"]
    slug = f"crm-{uuid.uuid4().hex[:8]}"
    yield {
        "db": db,
        "cursor": cursor,
        "q": _query(cursor),
        "a": a,
        "b": b,
        "customer": _class_schema(cursor, a, slug, "1.0.0", "Customer", CUSTOMER)["id"],
        "order": _class_schema(cursor, a, slug, "1.0.0", "Order", ORDER)["id"],
    }


def _draft(env: Dict[str, Any], **limits: Any) -> Dict[str, Any]:
    """A draft sharing Customer (read, 100 reads a day unless ``limits`` say otherwise) and Order (write, no_export)."""
    content = AgreementContent.model_validate(
        {
            "title": "Customer data sharing",
            "parties": [{"name": "Acme", "role": "provider"}, {"name": "Globex", "role": "consumer"}],
            "effective_start": (TODAY - timedelta(days=30)).isoformat(),
            "effective_end": (TODAY + timedelta(days=300)).isoformat(),
        }
    )
    agreement = create_agreement(env["db"], env["a"], content, actor=ADA)
    body = DataSharingBody.model_validate(
        {
            "elements": [
                {
                    "class_schema_id": env["customer"],
                    "included_properties": ["id"],
                    "access_level": "read",
                    "usage_limits": limits or {"reads_per_day": 100},
                },
                {
                    "class_schema_id": env["order"],
                    "included_properties": ["id"],
                    "access_level": "write",
                    "handling_requirements": {"no_export": True},
                },
            ]
        }
    )
    save_data_sharing(env["db"], env["a"], agreement["id"], body, actor=ADA, define=True)
    return read_agreement(env["q"], env["a"], agreement["id"])


def _active(env: Dict[str, Any], **limits: Any) -> Dict[str, Any]:
    """An agreement approved and signed by both parties, so it is active."""
    agreement = _draft(env, **limits)
    version = agreement["version"]
    transition_agreement(env["db"], env["a"], agreement["id"], "submit", actor=ADA)
    for party in ("Acme", "Globex"):
        approve_agreement(env["db"], env["a"], agreement["id"], party, actor=ADA)
    for party in ("Acme", "Globex"):
        block = AgreementSignBody.model_validate(
            {"party": party, "version": version, "signer_name": "Ada Lovelace", "acknowledged": True}
        )
        sign_agreement(env["db"], env["a"], agreement["id"], block, actor=ADA, ip_address=None)
    active = read_agreement(env["q"], env["a"], agreement["id"])
    assert active["status"] == "active"
    return active


def _report(env: Dict[str, Any], agreement: Dict[str, Any], *events: Dict[str, Any]) -> Dict[str, Any]:
    body = AgreementUsageEventsBody.model_validate({"events": list(events)})
    return report_usage(env["db"], env["a"], agreement["id"], body, actor=GATEWAY, now=NOW)


def _read(env: Dict[str, Any], cs: str, quantity: int, **extra: Any) -> Dict[str, Any]:
    return {"class_schema_id": cs, "access_type": "read", "party": "Globex", "quantity": quantity, **extra}


# --------------------------------------------------------------------------------- data sharing


def test_limits_are_saved_versioned_and_in_the_spec(env: Dict[str, Any]) -> None:
    agreement = _draft(env, reads_per_day=4000, exports_per_day=10)
    sharing = read_data_sharing(env["q"], env["a"], agreement["id"])
    customer = sharing["elements"][0]
    assert customer["usage_limits"] == {"reads_per_day": 4000, "writes_per_day": None, "exports_per_day": 10}
    assert sharing["elements"][1]["usage_limits"] == {
        "reads_per_day": None,
        "writes_per_day": None,
        "exports_per_day": None,
    }
    version = read_version(env["q"], env["a"], agreement["id"], agreement["version"])
    assert version["data_sharing"][0]["usage_limits"]["reads_per_day"] == 4000
    assert "usage_limits" not in version["data_sharing"][1]
    spec = read_data_sharing_spec(env["q"], env["a"], agreement["id"])
    assert spec["shares"][0]["usage_limits"]["exports_per_day"] == 10


# ------------------------------------------------------------------------------------- reports


def test_only_an_agreement_in_effect_takes_reports(env: Dict[str, Any]) -> None:
    draft = _draft(env)
    with pytest.raises(AgreementConflictError) as caught:
        _report(env, draft, _read(env, env["customer"], 1))
    assert caught.value.code == CODE_NOT_IN_EFFECT
    with pytest.raises(AgreementNotFoundError):
        body = AgreementUsageEventsBody.model_validate({"events": [_read(env, env["customer"], 1)]})
        report_usage(env["db"], env["b"], draft["id"], body, actor=GATEWAY)


def test_only_shared_classes_are_reported(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    other = str(uuid.uuid4())
    with pytest.raises(AgreementUsageError) as caught:
        _report(env, agreement, _read(env, env["customer"], 1), _read(env, other, 1))
    assert caught.value.code == CODE_UNKNOWN_SHARED_CLASS and caught.value.details["ids"] == [other]
    with pytest.raises(AgreementUsageError) as caught:
        _report(env, agreement, _read(env, env["customer"], 1, occurred_at=(NOW + timedelta(hours=1)).isoformat()))
    assert caught.value.code == "occurred_in_future"


def test_a_retried_event_counts_once(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    first = _report(env, agreement, _read(env, env["customer"].upper(), 10, external_id="req-1"))
    again = _report(
        env, agreement, _read(env, env["customer"], 10, external_id="req-1"), _read(env, env["customer"], 5)
    )
    assert (first["accepted"], first["duplicates"]) == (1, 0)
    assert (again["accepted"], again["duplicates"]) == (1, 1)
    summary = usage_summary(env["q"], env["a"], agreement["id"], since=TODAY, until=TODAY)
    assert summary["classes"][0]["totals"]["read"] == 15


def test_yellow_warns_once_and_red_opens_one_breach(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    warn = _report(env, agreement, _read(env, env["customer"], 80))
    assert [(a["level"], a["alert_level"], a["breach_id"]) for a in warn["alerts"]] == [("yellow", "warning", None)]
    assert warn["moved"] is None and warn["agreement"]["status"] == "active"
    assert _report(env, agreement, _read(env, env["customer"], 5))["alerts"] == []

    red = _report(env, agreement, _read(env, env["customer"], 15))
    assert [(a["level"], a["alert_level"], a["used"], a["limit"]) for a in red["alerts"]] == [
        ("red", "exceeded", 100, 100)
    ]
    assert red["breaches"] and red["moved"] == "violate" and red["agreement"]["status"] == "violated"
    assert red["alerts"][0]["title"] == "Customer data sharing" and red["alerts"][0]["tenant_id"] == env["a"]
    breaches = list_breaches(env["q"], env["a"], agreement["id"], limit=10)
    assert [b["term_id"] for b in breaches] == [breach_term_id(env["customer"])]
    assert breaches[0]["observed"] == 100 and "reached 100 of 100 a day" in breaches[0]["note"]
    assert breaches[0]["reported_by"] == "gateway key"

    yesterday = (NOW - timedelta(days=1)).isoformat()
    again = _report(env, agreement, _read(env, env["customer"], 150, occurred_at=yesterday))
    assert [a["alert_level"] for a in again["alerts"]] == ["exceeded"]
    assert again["alerts"][0]["breach_id"] is None and again["breaches"] == []
    assert len(list_breaches(env["q"], env["a"], agreement["id"], limit=10)) == 1


def test_a_type_the_class_does_not_permit_is_red(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    result = _report(
        env,
        agreement,
        {"class_schema_id": env["order"], "access_type": "export", "party": "Globex"},
        {"class_schema_id": env["order"], "access_type": "write", "party": "Globex", "quantity": 1000},
    )
    assert [(a["access_type"], a["level"], a["limit"]) for a in result["alerts"]] == [("export", "red", 0)]
    assert "are not permitted" in list_breaches(env["q"], env["a"], agreement["id"], limit=10)[0]["note"]


def test_summary_and_compliance_follow_the_log(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    two_days_ago = (NOW - timedelta(days=2)).isoformat()
    _report(env, agreement, _read(env, env["customer"], 85, occurred_at=two_days_ago))
    _report(
        env, agreement, _read(env, env["customer"], 30), {**_read(env, env["customer"], 2), "access_type": "export"}
    )

    summary = usage_summary(env["q"], env["a"], agreement["id"], since=TODAY - timedelta(days=6), until=TODAY)
    customer, order = summary["classes"]
    assert (
        len(customer["series"]) == 7 and customer["series"][-1]["read"] == 30 and customer["series"][-1]["export"] == 2
    )
    assert customer["limits"] == {"read": 100, "write": 0, "export": None}
    assert customer["permitted_types"] == ["read", "export"] and order["permitted_types"] == ["read", "write"]
    assert customer["peaks"]["read"] == 85 and customer["totals"]["read"] == 115
    assert customer["levels"] == {"read": "yellow", "write": "green", "export": "green"}
    assert summary["status"] == "yellow" and order["status"] == "green" and summary["parties"] == ["Globex"]
    only = usage_summary(env["q"], env["a"], agreement["id"], since=TODAY, until=TODAY, class_schema_id=env["order"])
    assert [item["class_name"] for item in only["classes"]] == ["Order"]

    compliance = usage_compliance(env["q"], env["a"], agreement["id"], since=TODAY - timedelta(days=6), until=TODAY)
    assert compliance["status"] == "yellow" and compliance["today_status"] == "green"
    assert [(d["used"], d["percent"], d["level"]) for d in compliance["deviations"]] == [(85, 85, "yellow")]
    assert compliance["counts"] == {"yellow": 1, "red": 0} and compliance["open_usage_breaches"] == 0
    narrow = usage_compliance(env["q"], env["a"], agreement["id"], since=TODAY, until=TODAY)
    assert narrow["status"] == "green" and narrow["deviations"] == []


def test_the_log_pages_and_filters(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    _report(
        env,
        agreement,
        _read(env, env["customer"], 1, detail="GET /customers", occurred_at=(NOW - timedelta(minutes=3)).isoformat()),
        {**_read(env, env["customer"], 1, occurred_at=(NOW - timedelta(minutes=2)).isoformat()), "party": "Initech"},
        {**_read(env, env["order"], 1, occurred_at=(NOW - timedelta(days=3)).isoformat()), "access_type": "write"},
    )
    rows = list_usage_events(env["q"], env["a"], agreement["id"], limit=10)
    assert [row["party"] for row in rows] == ["Initech", "Globex", "Globex"]
    assert rows[1]["detail"] == "GET /customers" and rows[1]["reported_by"] == "gateway key"
    page = list_usage_events(
        env["q"], env["a"], agreement["id"], limit=1, after=(rows[0]["occurred_at"], rows[0]["id"])
    )
    assert [row["id"] for row in page] == [rows[1]["id"]]
    assert len(list_usage_events(env["q"], env["a"], agreement["id"], party="globex", limit=10)) == 2
    assert len(list_usage_events(env["q"], env["a"], agreement["id"], access_type="write", limit=10)) == 1
    assert len(list_usage_events(env["q"], env["a"], agreement["id"], since=TODAY, limit=10)) == 2
    assert len(list_usage_events(env["q"], env["a"], agreement["id"], until=TODAY - timedelta(days=1), limit=10)) == 1
    assert len(list_usage_events(env["q"], env["a"], agreement["id"], class_schema_id=env["order"], limit=10)) == 1
    assert list_usage_events(env["q"], env["a"], agreement["id"], class_schema_id="nope", limit=10) == []
    with pytest.raises(AgreementNotFoundError):
        list_usage_events(env["q"], env["b"], agreement["id"], limit=10)


def test_the_log_and_alerts_are_write_once(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    _report(env, agreement, _read(env, env["customer"], 90))
    cursor = env["cursor"]
    for table, column in (("agreement_usage_event", "quantity"), ("agreement_usage_alert", "used")):
        cursor.execute("SAVEPOINT s")
        with pytest.raises(psycopg2.Error):
            cursor.execute(f"UPDATE apiome.{table} SET {column} = 1 WHERE agreement_id = %s::uuid", (agreement["id"],))
        cursor.execute("ROLLBACK TO SAVEPOINT s")


# ------------------------------------------------------------------------------------ retention


def test_settings_default_and_change(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    settings = read_usage_settings(env["q"], env["a"], agreement["id"])
    assert (settings["archive_days"], settings["is_default"], settings["retained_until"]) == (365, True, None)
    actor = ConsumerActor(user_id=None, label="ada@example.com")
    saved = save_usage_settings(
        env["db"], env["a"], agreement["id"], AgreementUsageSettingsBody(archive_days=30), actor=actor
    )
    assert (saved["archive_days"], saved["is_default"], saved["updated_by"]) == (30, False, "ada@example.com")
    with pytest.raises(AgreementNotFoundError):
        read_usage_settings(env["q"], env["b"], agreement["id"])


def test_the_purge_keeps_agreements_in_effect_and_ended_ones_for_their_archive(env: Dict[str, Any]) -> None:
    kept = _active(env)
    ended = _active(env)
    for agreement in (kept, ended):
        _report(env, agreement, _read(env, env["customer"], 90))
    transition_agreement(env["db"], env["a"], ended["id"], "terminate", actor=ADA, reason="Done.")
    settings = read_usage_settings(env["q"], env["a"], ended["id"])
    assert settings["ended_on"] == TODAY and settings["retained_until"] == TODAY + timedelta(days=365)

    def mine(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [row for row in rows if row["agreement_id"] in (kept["id"], ended["id"])]

    assert mine(purge_expired_usage(env["db"], today=TODAY + timedelta(days=365), limit=50)) == []
    save_usage_settings(env["db"], env["a"], ended["id"], AgreementUsageSettingsBody(archive_days=0), actor=ADA)
    purged = mine(purge_expired_usage(env["db"], today=TODAY + timedelta(days=1), limit=50))
    assert [(row["agreement_id"], row["events"], row["alerts"]) for row in purged] == [(ended["id"], 1, 1)]
    assert list_usage_events(env["q"], env["a"], ended["id"], limit=10) == []
    assert len(list_usage_events(env["q"], env["a"], kept["id"], limit=10)) == 1
    assert mine(purge_expired_usage(env["db"], today=date.max - timedelta(days=4000), limit=50)) == []


def test_whoever_set_the_retention_is_a_participant(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    cursor = env["cursor"]
    suffix = uuid.uuid4().hex[:10]
    cursor.execute(
        "INSERT INTO apiome.users (email, password, name) VALUES (%s, 'x', 'Ada') RETURNING id::text AS id",
        (f"{suffix}@example.com",),
    )
    user_id = cursor.fetchone()["id"]
    cursor.execute(
        "INSERT INTO apiome.tenant_users (tenant_id, user_id, status) VALUES (%s::uuid, %s::uuid, 'active')",
        (env["a"], user_id),
    )
    assert user_id not in participant_user_ids(env["q"], env["a"], agreement["id"])
    member = ConsumerActor(user_id=user_id, label=f"{suffix}@example.com")
    save_usage_settings(env["db"], env["a"], agreement["id"], AgreementUsageSettingsBody(archive_days=10), actor=member)
    assert user_id in participant_user_ids(env["q"], env["a"], agreement["id"])
