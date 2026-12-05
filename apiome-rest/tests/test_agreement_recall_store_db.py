"""Consent revocation and data recall against a live Postgres — CAG-2.5 (#6985).

What only the real schema (apiome-db V490) and the real SQL prove:

* revoking records who, when and why, and sends one recall notice with the deadline (default 30 days,
  or the number the revocation names) to the agreement's consumer parties;
* a class whose last active grant is revoked is suspended — in the consent status, the data-sharing
  definition and the spec — and the agreement becomes ``partially_active`` (a ``suspend`` event);
  a class with another active grant is not suspended;
* recording consent again lifts the suspension and the agreement is ``active`` again (``reinstate``);
* nothing valid left (every shared class suspended, no clause) terminates the agreement, while an
  agreement with a clause stays partially active;
* a consumer party acknowledges and confirms the deletion once each; another name is refused;
  confirming acknowledges too;
* an overdue notice is escalated once: a breach ``consent-recall/<id>`` is opened and the agreement
  becomes ``violated``; resolving it brings back ``partially_active``; a completed notice is not
  escalated;
* the engine's compliance step settles an agreement whose status disagrees with its suspensions;
* a sent notice and a filled step are not rewritten; nothing crosses a tenant.

Runs inside one always-rolled-back transaction. Skipped when no database is reachable or V490 is
not applied.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Tuple

import psycopg2
import pytest

from app.agreement_consent_model import ConsentGrantBody, ConsentRevokeBody
from app.agreement_consent_store import consent_status, record_consent
from app.agreement_data_sharing_model import DataSharingBody
from app.agreement_data_sharing_store import read_data_sharing, read_data_sharing_spec, save_data_sharing
from app.agreement_lifecycle_store import list_breaches, reconcile_due, resolve_breach
from app.agreement_model import AgreementContent
from app.agreement_negotiation_store import approve_agreement, participant_user_ids
from app.agreement_recall_model import RecallAcknowledgeBody, RecallDeletionBody, recall_term_id
from app.agreement_recall_store import (
    CODE_RECALL_ALREADY_ACKNOWLEDGED,
    CODE_RECALL_ALREADY_COMPLETED,
    CODE_UNKNOWN_CONSUMER_PARTY,
    AgreementRecallError,
    RecallNotFoundError,
    acknowledge_recall,
    confirm_recall_deletion,
    escalate_overdue_recalls,
    list_recall_notices,
    read_recall_notice,
    revoke_with_recall,
)
from app.agreement_signing_model import AgreementSignBody
from app.agreement_signing_store import sign_agreement
from app.agreement_store import (
    AgreementConflictError,
    AgreementNotFoundError,
    create_agreement,
    list_events,
    read_agreement,
    transition_agreement,
)
from app.consumer_contract_store import ConsumerActor
from tests import test_usage_index_db as index_db
from tests.test_agreement_data_sharing_store_db import CUSTOMER, ORDER, _class_schema, _query

tx = index_db.tx

pytestmark = pytest.mark.requires_db

ADA = ConsumerActor(user_id=None, label="ada@example.com")
NOW = datetime.now(timezone.utc)
TODAY = NOW.date()
UPTIME = {
    "type": "uptime",
    "metric": "uptime_percent",
    "target": 99.9,
    "window": "monthly",
    "breach_consequence": {"type": "notification"},
}


@pytest.fixture
def env(tx: Tuple[Any, Any]) -> Iterator[Dict[str, Any]]:
    """Two tenants; tenant a has two captured classes."""
    db, cursor = tx
    cursor.execute("SELECT to_regclass('apiome.agreement_recall_notice') AS t")
    if not cursor.fetchone()["t"]:
        pytest.skip("V490 not applied")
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


def _active(env: Dict[str, Any], *, terms: List[Dict[str, Any]] = ()) -> Dict[str, Any]:
    """An active agreement sharing Customer and Order, approved and signed by Acme and Globex."""
    content = AgreementContent.model_validate(
        {
            "title": "Customer data sharing",
            "parties": [
                {"name": "Acme", "role": "provider"},
                {"name": "Globex", "role": "consumer"},
                {"name": "Initech", "role": "consumer"},
            ],
            "terms": list(terms),
            "effective_start": (TODAY - timedelta(days=30)).isoformat(),
            "effective_end": (TODAY + timedelta(days=300)).isoformat(),
        }
    )
    agreement = create_agreement(env["db"], env["a"], content, actor=ADA)
    body = DataSharingBody.model_validate(
        {
            "elements": [
                {"class_schema_id": env["customer"], "included_properties": ["id"], "access_level": "read"},
                {"class_schema_id": env["order"], "included_properties": ["id"], "access_level": "read"},
            ]
        }
    )
    save_data_sharing(env["db"], env["a"], agreement["id"], body, actor=ADA, define=True)
    version = read_agreement(env["q"], env["a"], agreement["id"])["version"]
    transition_agreement(env["db"], env["a"], agreement["id"], "submit", actor=ADA)
    parties = ("Acme", "Globex", "Initech")
    for party in parties:
        approve_agreement(env["db"], env["a"], agreement["id"], party, actor=ADA)
    for party in parties:
        block = AgreementSignBody.model_validate(
            {"party": party, "version": version, "signer_name": "Ada Lovelace", "acknowledged": True}
        )
        sign_agreement(env["db"], env["a"], agreement["id"], block, actor=ADA, ip_address=None)
    active = read_agreement(env["q"], env["a"], agreement["id"])
    assert active["status"] == "active"
    return active


def _grant(env: Dict[str, Any], agreement: Dict[str, Any], cs: str, party: str = "Northwind") -> Dict[str, Any]:
    body = ConsentGrantBody.model_validate(
        {
            "class_schema_id": cs,
            "granting_party": party,
            "granting_party_kind": "organization",
            "collection_method": "explicit_opt_in",
        }
    )
    return record_consent(env["db"], env["a"], agreement["id"], body, actor=ADA, now=NOW)


def _revoke(env: Dict[str, Any], agreement: Dict[str, Any], grant: Dict[str, Any], **extra: Any) -> Dict[str, Any]:
    body = ConsentRevokeBody.model_validate({"reason": "The subject withdrew consent.", **extra})
    return revoke_with_recall(env["db"], env["a"], agreement["id"], grant["id"], body, actor=ADA, now=NOW)


def _status(env: Dict[str, Any], agreement: Dict[str, Any]) -> str:
    return read_agreement(env["q"], env["a"], agreement["id"])["status"]


def _actions(env: Dict[str, Any], agreement: Dict[str, Any]) -> List[str]:
    events = list_events(env["q"], env["a"], agreement["id"], limit=100)
    return [event["action"] for event in events]


# --------------------------------------------------------------------------------- the cascade


def test_revoking_records_why_and_sends_a_recall_notice(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    grant = _grant(env, agreement, env["customer"])
    _grant(env, agreement, env["order"])
    revoked = _revoke(env, agreement, grant)
    assert revoked["status"] == "revoked"
    assert (revoked["ended_by"], revoked["ended_reason"]) == ("ada@example.com", "The subject withdrew consent.")
    assert revoked["ended_at"] is not None
    notice = revoked["recall_notice"]
    assert notice["grant_id"] == grant["id"] and notice["revocation_id"] == revoked["entries"][1]["entry_id"]
    assert notice["consumer_parties"] == ["Globex", "Initech"]
    assert notice["granting_party"] == "Northwind" and notice["class_name"] == "Customer"
    assert notice["deadline_days"] == 30 and notice["status"] == "pending" and notice["late"] is False
    assert notice["deadline_at"] - notice["sent_at"] == timedelta(days=30)
    assert [row["id"] for row in list_recall_notices(env["q"], env["a"], agreement["id"], limit=10)] == [notice["id"]]


def test_the_deadline_is_configurable(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    grant = _grant(env, agreement, env["customer"])
    notice = _revoke(env, agreement, grant, recall_deadline_days=7)["recall_notice"]
    assert notice["deadline_days"] == 7 and notice["deadline_at"] - notice["sent_at"] == timedelta(days=7)


def test_losing_the_last_consent_suspends_the_class_and_partially_activates(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    grant = _grant(env, agreement, env["customer"])
    _grant(env, agreement, env["order"])
    revoked = _revoke(env, agreement, grant)
    assert (revoked["moved"], revoked["from_status"], revoked["agreement_status"]) == (
        "suspend",
        "active",
        "partially_active",
    )
    assert _status(env, agreement) == "partially_active"
    assert "suspend" in _actions(env, agreement)

    status = consent_status(env["q"], env["a"], agreement["id"])
    assert status["classes_suspended"] == 1
    assert [(row["class_name"], row["suspended"]) for row in status["classes"]] == [
        ("Customer", True),
        ("Order", False),
    ]
    sharing = read_data_sharing(env["q"], env["a"], agreement["id"])
    assert sharing["enabled"] is True
    assert [element["suspended"] for element in sharing["elements"]] == [True, False]
    spec = read_data_sharing_spec(env["q"], env["a"], agreement["id"])
    assert [share["suspended"] for share in spec["shares"]] == [True, False]

    # New consent for the class lifts the suspension.
    regranted = _grant(env, agreement, env["customer"], party="Northwind Traders")
    assert regranted["moved"] == "reinstate" and regranted["to_status"] == "active"
    assert _status(env, agreement) == "active"
    assert consent_status(env["q"], env["a"], agreement["id"])["classes_suspended"] == 0


def test_another_active_grant_keeps_the_class_shared(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    first = _grant(env, agreement, env["customer"], party="Ada Byron")
    _grant(env, agreement, env["customer"], party="Charles Babbage")
    revoked = _revoke(env, agreement, first)
    assert revoked["moved"] is None and _status(env, agreement) == "active"
    assert revoked["recall_notice"]["status"] == "pending"


def test_nothing_valid_left_terminates_but_a_clause_keeps_it_in_effect(env: Dict[str, Any]) -> None:
    bare = _active(env)
    customer = _grant(env, bare, env["customer"])
    order = _grant(env, bare, env["order"])
    assert _revoke(env, bare, customer)["moved"] == "suspend"
    last = _revoke(env, bare, order)
    assert (last["moved"], last["agreement_status"]) == ("terminate", "terminated")
    assert "terminate" in _actions(env, bare)
    # A terminated agreement's data sharing is off; the recall still runs.
    assert read_data_sharing(env["q"], env["a"], bare["id"])["enabled"] is False
    assert len(list_recall_notices(env["q"], env["a"], bare["id"], limit=10)) == 2

    with_terms = _active(env, terms=[UPTIME])
    customer = _grant(env, with_terms, env["customer"])
    order = _grant(env, with_terms, env["order"])
    _revoke(env, with_terms, customer)
    assert _revoke(env, with_terms, order)["moved"] is None
    assert _status(env, with_terms) == "partially_active"


def test_a_partially_active_agreement_can_be_terminated_by_hand(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    _revoke(env, agreement, _grant(env, agreement, env["customer"]))
    ended = transition_agreement(env["db"], env["a"], agreement["id"], "terminate", actor=ADA)
    assert ended["status"] == "terminated" and ended["from_status"] == "partially_active"


# --------------------------------------------------------------------------------- the consumer


def test_a_consumer_party_acknowledges_once(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    notice = _revoke(env, agreement, _grant(env, agreement, env["customer"]))["recall_notice"]
    with pytest.raises(AgreementRecallError) as caught:
        acknowledge_recall(
            env["db"], env["a"], agreement["id"], notice["id"], RecallAcknowledgeBody(party="Acme"), actor=ADA
        )
    assert caught.value.code == CODE_UNKNOWN_CONSUMER_PARTY
    assert caught.value.details["consumer_parties"] == ["Globex", "Initech"]

    body = RecallAcknowledgeBody(party=" globex ", note="Forwarded to the DPO.")
    acknowledged = acknowledge_recall(env["db"], env["a"], agreement["id"], notice["id"], body, actor=ADA, now=NOW)
    assert (acknowledged["status"], acknowledged["acknowledged_party"]) == ("acknowledged", "Globex")
    assert acknowledged["acknowledged_by"] == "ada@example.com"
    assert acknowledged["acknowledged_note"] == "Forwarded to the DPO."
    with pytest.raises(AgreementConflictError) as caught:
        acknowledge_recall(env["db"], env["a"], agreement["id"], notice["id"], body, actor=ADA)
    assert caught.value.code == CODE_RECALL_ALREADY_ACKNOWLEDGED


def test_confirming_the_deletion_completes_and_acknowledges(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    grant = _grant(env, agreement, env["customer"])
    _revoke(env, agreement, grant)
    body = RecallDeletionBody(party="Initech", evidence_url="https://tickets.example.com/DPO-311")
    done = confirm_recall_deletion(env["db"], env["a"], agreement["id"], grant["id"], body, actor=ADA, now=NOW)
    assert (done["status"], done["late"]) == ("completed", False)
    assert (done["acknowledged_party"], done["deletion_party"]) == ("Initech", "Initech")
    assert done["deletion_evidence_url"] == "https://tickets.example.com/DPO-311"
    with pytest.raises(AgreementConflictError) as caught:
        confirm_recall_deletion(env["db"], env["a"], agreement["id"], grant["id"], body, actor=ADA)
    assert caught.value.code == CODE_RECALL_ALREADY_COMPLETED
    assert list_recall_notices(env["q"], env["a"], agreement["id"], limit=10) == []
    assert len(list_recall_notices(env["q"], env["a"], agreement["id"], state="completed", limit=10)) == 1

    # A grant that was never revoked has no notice.
    other = _grant(env, agreement, env["order"])
    with pytest.raises(RecallNotFoundError):
        confirm_recall_deletion(env["db"], env["a"], agreement["id"], other["id"], body, actor=ADA)


# --------------------------------------------------------------------------------- escalation


def test_an_overdue_recall_is_escalated_once_and_violates(env: Dict[str, Any]) -> None:
    agreement = _active(env, terms=[UPTIME])  # a clause, so revoking both classes leaves it in effect
    overdue = _revoke(env, agreement, _grant(env, agreement, env["customer"]))["recall_notice"]
    completed_grant = _grant(env, agreement, env["order"])
    _revoke(env, agreement, completed_grant)
    confirm_recall_deletion(
        env["db"], env["a"], agreement["id"], completed_grant["id"], RecallDeletionBody(party="Globex"), actor=ADA
    )
    assert _status(env, agreement) == "partially_active"

    later = NOW + timedelta(days=31)
    assert read_recall_notice(env["q"], env["a"], agreement["id"], overdue["id"], now=later)["status"] == "overdue"
    escalated = [
        row
        for row in escalate_overdue_recalls(env["db"], now=later, limit=500)
        if row["agreement_id"] == agreement["id"]
    ]
    assert [row["notice_id"] for row in escalated] == [overdue["id"]]
    assert escalated[0]["moved"] == "violate" and escalated[0]["acknowledged"] is False
    assert _status(env, agreement) == "violated"

    notice = read_recall_notice(env["q"], env["a"], agreement["id"], overdue["id"], now=later)
    assert notice["escalated_at"] is not None and notice["breach_id"] == escalated[0]["breach_id"]
    breaches = list_breaches(env["q"], env["a"], agreement["id"], limit=10)
    assert [breach["term_id"] for breach in breaches] == [recall_term_id(overdue["id"])]
    assert not [
        row
        for row in escalate_overdue_recalls(env["db"], now=later, limit=500)
        if row["agreement_id"] == agreement["id"]
    ]

    # A late confirmation is kept as late; resolving the breach brings back partially active.
    late = confirm_recall_deletion(
        env["db"],
        env["a"],
        agreement["id"],
        overdue["grant_id"],
        RecallDeletionBody(party="Globex"),
        actor=ADA,
        now=later,
    )
    assert late["status"] == "completed"
    resolved = resolve_breach(env["db"], env["a"], agreement["id"], breaches[0]["id"], actor=ADA)
    assert (resolved["moved"], resolved["agreement"]["status"]) == ("restore", "partially_active")


def test_the_compliance_step_settles_a_stale_status(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    _revoke(env, agreement, _grant(env, agreement, env["customer"]))
    env["cursor"].execute("UPDATE apiome.agreement SET status = 'active' WHERE id = %s::uuid", (agreement["id"],))
    moved = [row for row in reconcile_due(env["db"], limit=500) if row["id"] == agreement["id"]]
    assert [row["moved"] for row in moved] == ["suspend"]
    assert _status(env, agreement) == "partially_active"


# --------------------------------------------------------------------------------- the rows


def test_a_sent_notice_and_a_filled_step_are_not_rewritten(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    notice = _revoke(env, agreement, _grant(env, agreement, env["customer"]))["recall_notice"]
    acknowledge_recall(
        env["db"], env["a"], agreement["id"], notice["id"], RecallAcknowledgeBody(party="Globex"), actor=ADA
    )
    cursor = env["cursor"]
    for sql in (
        "UPDATE apiome.agreement_recall_notice SET reason = 'x' WHERE id = %s::uuid",
        "UPDATE apiome.agreement_recall_notice SET deadline_at = deadline_at + interval '1 day' WHERE id = %s::uuid",
        "UPDATE apiome.agreement_recall_notice SET acknowledged_party = 'Initech' WHERE id = %s::uuid",
    ):
        cursor.execute("SAVEPOINT kept")
        with pytest.raises(psycopg2.Error):
            cursor.execute(sql, (notice["id"],))
        cursor.execute("ROLLBACK TO SAVEPOINT kept")


def test_nothing_crosses_a_tenant(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    grant = _grant(env, agreement, env["customer"])
    notice = _revoke(env, agreement, grant)["recall_notice"]
    with pytest.raises(AgreementNotFoundError):
        list_recall_notices(env["q"], env["b"], agreement["id"], limit=10)
    with pytest.raises(AgreementNotFoundError):
        read_recall_notice(env["q"], env["b"], agreement["id"], notice["id"])
    with pytest.raises(AgreementNotFoundError):
        acknowledge_recall(
            env["db"], env["b"], agreement["id"], notice["id"], RecallAcknowledgeBody(party="Globex"), actor=ADA
        )
    with pytest.raises(RecallNotFoundError):
        read_recall_notice(env["q"], env["a"], agreement["id"], str(uuid.uuid4()))
    with pytest.raises(RecallNotFoundError):
        read_recall_notice(env["q"], env["a"], agreement["id"], "not-a-uuid")


def test_recall_steps_count_their_people_as_participants(env: Dict[str, Any]) -> None:
    cursor = env["cursor"]
    cursor.execute(
        "INSERT INTO apiome.users (email, password, name) VALUES (%s, 'x', 'Grace') RETURNING id::text AS id",
        (f"grace-{uuid.uuid4().hex[:6]}@example.com",),
    )
    user_id = cursor.fetchone()["id"]
    cursor.execute(
        "INSERT INTO apiome.tenant_users (tenant_id, user_id, status) VALUES (%s::uuid, %s::uuid, 'active')",
        (env["a"], user_id),
    )
    agreement = _active(env)
    notice = _revoke(env, agreement, _grant(env, agreement, env["customer"]))["recall_notice"]
    assert user_id not in participant_user_ids(env["q"], env["a"], agreement["id"])
    grace = ConsumerActor(user_id=user_id, label="grace@example.com")
    acknowledge_recall(
        env["db"], env["a"], agreement["id"], notice["id"], RecallAcknowledgeBody(party="Globex"), actor=grace
    )
    assert user_id in participant_user_ids(env["q"], env["a"], agreement["id"])
