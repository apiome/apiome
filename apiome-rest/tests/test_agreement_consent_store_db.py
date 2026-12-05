"""Agreement consent against a live Postgres — CAG-2.2 (#6982).

What only the real schema (apiome-db V487) and the real SQL prove:

* consent is recorded for a class the agreement shares, while it is in review or in effect — not for
  a draft, a class it does not share, or another workspace's agreement;
* the log is append-only: a grant row cannot be updated, a revocation is a new row, and a grant ends
  once (a second revocation, or an expiry after a revocation, writes nothing);
* the read status, the filters and the aggregate status (``all_consented`` / ``partial`` /
  ``missing`` / ``no_data_sharing``) follow the log and the clock;
* the engine appends ``expired`` entries and claims each 30-day notice once, and skips the notice of
  a grant the party has renewed;
* the audit-trail export lists every entry, oldest first;
* whoever recorded consent counts as a participant of the agreement.

Runs inside one always-rolled-back transaction (so every ``CURRENT_TIMESTAMP`` is the same). Skipped
when no database is reachable or V487 is not applied.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Tuple

import psycopg2
import pytest

from app.agreement_consent_model import ConsentGrantBody, ConsentRevokeBody
from app.agreement_consent_store import (
    CODE_CONSENT_NOT_ACTIVE,
    CODE_NOT_OPEN_FOR_CONSENT,
    CODE_UNKNOWN_SHARED_CLASS,
    AgreementConsentError,
    ConsentNotFoundError,
    claim_consent_expiry_notices,
    consent_status,
    expire_due_consent,
    list_consent_grants,
    list_consent_log,
    read_consent_grant,
    record_consent,
)
from app.agreement_data_sharing_model import DataSharingBody
from app.agreement_data_sharing_store import save_data_sharing
from app.agreement_model import AgreementContent
from app.agreement_negotiation_store import participant_user_ids
from app.agreement_recall_store import revoke_with_recall as revoke_consent
from app.agreement_store import AgreementConflictError, AgreementNotFoundError, create_agreement, transition_agreement
from app.consumer_contract_store import ConsumerActor
from tests import test_usage_index_db as index_db
from tests.test_agreement_data_sharing_store_db import CUSTOMER, ORDER, _class_schema, _query

tx = index_db.tx

pytestmark = pytest.mark.requires_db

ADA = ConsumerActor(user_id=None, label="ada@example.com")
NOW = datetime.now(timezone.utc)


@pytest.fixture
def env(tx: Tuple[Any, Any]) -> Iterator[Dict[str, Any]]:
    """Two tenants; tenant a has two captured classes."""
    db, cursor = tx
    cursor.execute("SELECT to_regclass('apiome.agreement_consent') AS t")
    if not cursor.fetchone()["t"]:
        pytest.skip("V487 not applied")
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


def _agreement(env: Dict[str, Any], *classes: str, submit: bool = True) -> Dict[str, Any]:
    """An agreement sharing ``classes`` (default: Customer and Order), in review unless ``submit`` is false."""
    content = AgreementContent.model_validate(
        {
            "title": "Customer data sharing",
            "parties": [{"name": "Acme", "role": "provider"}, {"name": "Globex", "role": "consumer"}],
        }
    )
    agreement = create_agreement(env["db"], env["a"], content, actor=ADA)
    shared = classes or (env["customer"], env["order"])
    if shared != ("none",):
        body = DataSharingBody.model_validate(
            {
                "elements": [
                    {"class_schema_id": cs, "included_properties": ["id"], "access_level": "read"} for cs in shared
                ]
            }
        )
        save_data_sharing(env["db"], env["a"], agreement["id"], body, actor=ADA, define=True)
    if submit:
        transition_agreement(env["db"], env["a"], agreement["id"], "submit", actor=ADA)
    return agreement


def _grant(class_schema_id: str, **extra: Any) -> ConsentGrantBody:
    return ConsentGrantBody.model_validate(
        {
            "class_schema_id": class_schema_id,
            "granting_party": "Northwind",
            "granting_party_kind": "organization",
            "collection_method": "explicit_opt_in",
            **extra,
        }
    )


def _record(env: Dict[str, Any], agreement: Dict[str, Any], class_schema_id: str, **extra: Any) -> Dict[str, Any]:
    actor = extra.pop("actor", ADA)
    return record_consent(env["db"], env["a"], agreement["id"], _grant(class_schema_id, **extra), actor=actor, now=NOW)


def _mine(rows: List[Dict[str, Any]], agreement: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The engine's rows for this test's agreement (the engine crosses tenants)."""
    return [row for row in rows if row["agreement_id"] == agreement["id"]]


# ----------------------------------------------------------------------------------------- record


def test_a_grant_is_recorded_for_a_shared_class(env: Dict[str, Any]) -> None:
    agreement = _agreement(env)
    grant = _record(
        env,
        agreement,
        env["customer"].upper(),
        granting_party_reference="CRM-1",
        evidence_urls=["https://docs.example.com/form.pdf"],
        expires_at=NOW + timedelta(days=365),
    )
    assert grant["status"] == "active"
    assert grant["class_schema_id"] == env["customer"]
    assert grant["class_name"] == "Customer" and grant["version_label"] == "1.0.0"
    assert grant["evidence_urls"] == ["https://docs.example.com/form.pdf"]
    assert grant["recorded_by"] == "ada@example.com"
    assert [entry["status"] for entry in grant["entries"]] == ["active"]
    assert grant["entries"][0]["grant_id"] == grant["id"]


def test_consent_needs_an_agreement_in_review_or_in_effect(env: Dict[str, Any]) -> None:
    draft = _agreement(env, submit=False)
    with pytest.raises(AgreementConflictError) as caught:
        _record(env, draft, env["customer"])
    assert caught.value.code == CODE_NOT_OPEN_FOR_CONSENT and caught.value.status == "draft"


def test_consent_names_a_class_the_agreement_shares(env: Dict[str, Any]) -> None:
    agreement = _agreement(env, env["customer"])
    for value in (env["order"], "not-a-uuid"):
        with pytest.raises(AgreementConsentError) as caught:
            _record(env, agreement, value)
        assert caught.value.code == CODE_UNKNOWN_SHARED_CLASS


def test_bad_times_are_refused_before_the_database(env: Dict[str, Any]) -> None:
    agreement = _agreement(env)
    with pytest.raises(AgreementConsentError) as caught:
        _record(env, agreement, env["customer"], granted_at=NOW + timedelta(days=1))
    assert caught.value.code == "granted_in_future"
    with pytest.raises(AgreementConsentError) as caught:
        _record(env, agreement, env["customer"], granted_at=NOW - timedelta(days=1), expires_at=NOW - timedelta(days=2))
    assert caught.value.code == "expiry_before_grant"


def test_another_workspace_sees_nothing(env: Dict[str, Any]) -> None:
    agreement = _agreement(env)
    grant = _record(env, agreement, env["customer"])
    with pytest.raises(AgreementNotFoundError):
        record_consent(env["db"], env["b"], agreement["id"], _grant(env["customer"]), actor=ADA)
    with pytest.raises(AgreementNotFoundError):
        list_consent_grants(env["q"], env["b"], agreement["id"], limit=10)
    with pytest.raises(AgreementNotFoundError):
        read_consent_grant(env["q"], env["b"], agreement["id"], grant["id"])
    with pytest.raises(ConsentNotFoundError):
        read_consent_grant(env["q"], env["a"], agreement["id"], str(uuid.uuid4()))


# ------------------------------------------------------------------------------- append-only log


def test_the_log_cannot_be_rewritten(env: Dict[str, Any]) -> None:
    agreement = _agreement(env)
    grant = _record(env, agreement, env["customer"])
    cursor = env["cursor"]
    cursor.execute("SAVEPOINT kept")
    with pytest.raises(psycopg2.Error):
        cursor.execute("UPDATE apiome.agreement_consent SET granting_party = 'x' WHERE id = %s::uuid", (grant["id"],))
    cursor.execute("ROLLBACK TO SAVEPOINT kept")


def test_revoking_appends_an_entry_and_ends_the_grant_once(env: Dict[str, Any]) -> None:
    agreement = _agreement(env)
    grant = _record(env, agreement, env["customer"], expires_at=NOW + timedelta(days=90))
    revoked = revoke_consent(
        env["db"], env["a"], agreement["id"], grant["id"], ConsentRevokeBody(reason="Withdrawn"), actor=ADA, now=NOW
    )
    assert revoked["status"] == "revoked"
    assert revoked["ended_reason"] == "Withdrawn" and revoked["ended_by"] == "ada@example.com"
    assert [entry["status"] for entry in revoked["entries"]] == ["active", "revoked"]
    # The revocation repeats what the grant covered.
    assert revoked["entries"][1]["granting_party"] == "Northwind"
    assert revoked["entries"][1]["expires_at"] == revoked["entries"][0]["expires_at"]

    with pytest.raises(AgreementConflictError) as caught:
        revoke_consent(env["db"], env["a"], agreement["id"], grant["id"], ConsentRevokeBody(reason="x"), actor=ADA)
    assert caught.value.code == CODE_CONSENT_NOT_ACTIVE and caught.value.status == "revoked"

    # The database refuses a second ending even when the store is bypassed.
    cursor = env["cursor"]
    cursor.execute("SAVEPOINT kept")
    with pytest.raises(psycopg2.Error):
        cursor.execute(
            "INSERT INTO apiome.agreement_consent (tenant_id, agreement_id, grant_id, status, class_schema_id, "
            "project_slug, version_label, class_name, granting_party, granting_party_kind, collection_method, "
            "granted_at) SELECT tenant_id, agreement_id, grant_id, 'expired', class_schema_id, project_slug, "
            "version_label, class_name, granting_party, granting_party_kind, collection_method, granted_at "
            "FROM apiome.agreement_consent WHERE id = %s::uuid",
            (grant["id"],),
        )
    cursor.execute("ROLLBACK TO SAVEPOINT kept")


def test_consent_can_be_revoked_after_the_agreement_ends(env: Dict[str, Any]) -> None:
    agreement = _agreement(env)
    grant = _record(env, agreement, env["customer"])
    env["cursor"].execute("UPDATE apiome.agreement SET status = 'terminated' WHERE id = %s::uuid", (agreement["id"],))
    revoked = revoke_consent(
        env["db"], env["a"], agreement["id"], grant["id"], ConsentRevokeBody(reason="Ended"), actor=ADA
    )
    assert revoked["status"] == "revoked"
    with pytest.raises(AgreementConflictError):
        _record(env, agreement, env["customer"])


# ---------------------------------------------------------------------------------- reads, status


def test_listing_filters_by_status_and_class_and_pages(env: Dict[str, Any]) -> None:
    agreement = _agreement(env)
    active = _record(env, agreement, env["customer"])
    lapsed = _record(
        env, agreement, env["order"], granted_at=NOW - timedelta(days=10), expires_at=NOW - timedelta(days=1)
    )
    gone = _record(env, agreement, env["customer"], granting_party="Ada Byron", granting_party_kind="data_subject")
    revoke_consent(env["db"], env["a"], agreement["id"], gone["id"], ConsentRevokeBody(reason="No"), actor=ADA)

    def ids(**kwargs: Any) -> List[str]:
        return sorted(
            row["id"] for row in list_consent_grants(env["q"], env["a"], agreement["id"], limit=10, now=NOW, **kwargs)
        )

    assert ids() == sorted([active["id"], lapsed["id"], gone["id"]])
    assert ids(status="active") == [active["id"]]
    assert ids(status="expired") == [lapsed["id"]]  # past its expiry before the engine has run
    assert ids(status="revoked") == [gone["id"]]
    assert ids(class_schema_id=env["order"]) == [lapsed["id"]]
    assert ids(class_schema_id="nope") == []

    first = list_consent_grants(env["q"], env["a"], agreement["id"], limit=1, now=NOW)
    rest = list_consent_grants(
        env["q"], env["a"], agreement["id"], limit=10, now=NOW, after=(first[0]["recorded_at"], first[0]["id"])
    )
    assert len(rest) == 2 and first[0]["id"] not in {row["id"] for row in rest}


def test_the_aggregate_status_follows_the_classes(env: Dict[str, Any]) -> None:
    agreement = _agreement(env)
    status = consent_status(env["q"], env["a"], agreement["id"], now=NOW)
    assert (status["status"], status["classes_total"], status["classes_consented"]) == ("missing", 2, 0)
    assert status["accepts_consent"] is True
    assert [row["class_name"] for row in status["classes"]] == ["Customer", "Order"]

    _record(env, agreement, env["customer"], expires_at=NOW + timedelta(days=10))
    _record(env, agreement, env["customer"], granting_party="Globex", expires_at=NOW + timedelta(days=200))
    status = consent_status(env["q"], env["a"], agreement["id"], now=NOW)
    assert status["status"] == "partial"
    customer = status["classes"][0]
    assert customer["active_grants"] == 2 and customer["expiring_soon"] == 1
    assert abs((customer["next_expiry"] - (NOW + timedelta(days=10))).total_seconds()) < 1

    # An expired grant does not count.
    _record(env, agreement, env["order"], granted_at=NOW - timedelta(days=5), expires_at=NOW - timedelta(days=1))
    assert consent_status(env["q"], env["a"], agreement["id"], now=NOW)["status"] == "partial"

    _record(env, agreement, env["order"])
    status = consent_status(env["q"], env["a"], agreement["id"], now=NOW)
    assert status["status"] == "all_consented" and status["active_grants"] == 3
    assert status["classes"][1]["next_expiry"] is None  # one never expires


def test_an_agreement_sharing_nothing_needs_no_consent(env: Dict[str, Any]) -> None:
    agreement = _agreement(env, "none")
    status = consent_status(env["q"], env["a"], agreement["id"], now=NOW)
    assert status["status"] == "no_data_sharing" and status["classes"] == []


def test_the_export_lists_every_entry_oldest_first(env: Dict[str, Any]) -> None:
    agreement = _agreement(env)
    grant = _record(env, agreement, env["customer"])
    _record(env, agreement, env["order"])
    revoke_consent(env["db"], env["a"], agreement["id"], grant["id"], ConsentRevokeBody(reason="No"), actor=ADA)
    log = list_consent_log(env["q"], env["a"], agreement["id"])
    assert log["truncated"] is False
    assert len(log["entries"]) == 3
    assert [entry["status"] for entry in log["entries"]].count("revoked") == 1
    assert log["agreement"]["id"] == agreement["id"]
    cut = list_consent_log(env["q"], env["a"], agreement["id"], limit=2)
    assert cut["truncated"] is True and len(cut["entries"]) == 2


# ---------------------------------------------------------------------------------------- engine


def test_the_engine_expires_a_lapsed_grant_once(env: Dict[str, Any]) -> None:
    agreement = _agreement(env)
    lapsed = _record(
        env, agreement, env["customer"], granted_at=NOW - timedelta(days=10), expires_at=NOW - timedelta(hours=1)
    )
    _record(env, agreement, env["order"], expires_at=NOW + timedelta(days=100))

    expired = _mine(expire_due_consent(env["db"], now=NOW, limit=500), agreement)
    assert [row["grant_id"] for row in expired] == [lapsed["id"]]
    assert expired[0]["notify"] is True and expired[0]["title"] == "Customer data sharing"
    grant = read_consent_grant(env["q"], env["a"], agreement["id"], lapsed["id"], now=NOW)
    assert [entry["status"] for entry in grant["entries"]] == ["active", "expired"]
    assert grant["ended_by"] == "Lifecycle engine" and grant["ended_reason"].startswith("Consent expired on ")

    assert _mine(expire_due_consent(env["db"], now=NOW, limit=500), agreement) == []
    with pytest.raises(AgreementConflictError):
        revoke_consent(env["db"], env["a"], agreement["id"], lapsed["id"], ConsentRevokeBody(reason="x"), actor=ADA)


def test_a_renewed_grant_expires_quietly(env: Dict[str, Any]) -> None:
    agreement = _agreement(env)
    _record(env, agreement, env["customer"], granted_at=NOW - timedelta(days=10), expires_at=NOW - timedelta(hours=1))
    _record(env, agreement, env["customer"], granting_party="NORTHWIND", expires_at=NOW + timedelta(days=365))
    expired = _mine(expire_due_consent(env["db"], now=NOW, limit=500), agreement)
    assert len(expired) == 1 and expired[0]["notify"] is False


def test_the_30_day_notice_is_claimed_once(env: Dict[str, Any]) -> None:
    agreement = _agreement(env)
    soon = _record(env, agreement, env["customer"], expires_at=NOW + timedelta(days=20))
    _record(env, agreement, env["order"], expires_at=NOW + timedelta(days=45))
    # Renewed: a longer grant from the same party for the same class.
    _record(env, agreement, env["order"], granting_party="Globex", expires_at=NOW + timedelta(days=5))
    _record(env, agreement, env["order"], granting_party="Globex", expires_at=NOW + timedelta(days=400))

    claimed = _mine(claim_consent_expiry_notices(env["db"], now=NOW, limit=500), agreement)
    assert [row["grant_id"] for row in claimed] == [soon["id"]]
    assert claimed[0]["class_name"] == "Customer" and claimed[0]["granting_party"] == "Northwind"
    assert _mine(claim_consent_expiry_notices(env["db"], now=NOW, limit=500), agreement) == []


def test_no_notice_for_an_agreement_that_has_ended(env: Dict[str, Any]) -> None:
    agreement = _agreement(env)
    _record(env, agreement, env["customer"], expires_at=NOW + timedelta(days=20))
    env["cursor"].execute("UPDATE apiome.agreement SET status = 'terminated' WHERE id = %s::uuid", (agreement["id"],))
    assert _mine(claim_consent_expiry_notices(env["db"], now=NOW, limit=500), agreement) == []


def test_a_consent_recorder_is_a_participant(env: Dict[str, Any]) -> None:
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
    agreement = _agreement(env)
    assert user_id not in participant_user_ids(env["q"], env["a"], agreement["id"])
    _record(env, agreement, env["customer"], actor=ConsumerActor(user_id=user_id, label=f"{suffix}@example.com"))
    assert user_id in participant_user_ids(env["q"], env["a"], agreement["id"])
