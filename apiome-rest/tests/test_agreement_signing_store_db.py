"""Agreement signing against a live Postgres — CAG-1.5 (#6979).

What only the real schema (apiome-db V484) and the real SQL prove:

* a party signs the current version only while the agreement is in review and approved, once, and
  an observer never;
* a signature keeps the signer, the time, the address and the acknowledgment text;
* the last required signature activates the agreement and stores the signed PDF in one transaction;
* a proposal leaves the new version unsigned, and the earlier signatures in place;
* signatures and the signed document are immutable, and nothing crosses a tenant.

Runs inside one always-rolled-back transaction. Skipped when no database is reachable or V484 is not
applied.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, Iterator, Tuple

import psycopg2
import pytest

from app.agreement_model import AgreementContent
from app.agreement_negotiation_store import (
    CODE_NOT_IN_REVIEW,
    CODE_UNKNOWN_PARTY,
    AgreementNegotiationError,
    approve_agreement,
    participant_user_ids,
    propose_revision,
)
from app.agreement_signed_pdf import signed_pdf_sha256
from app.agreement_signing_model import ACKNOWLEDGMENT_TEXT, AgreementSignBody
from app.agreement_signing_store import (
    CODE_ALREADY_SIGNED,
    CODE_PARTY_DOES_NOT_SIGN,
    CODE_SIGNED_DOCUMENT_NOT_FOUND,
    normalize_ip,
    read_signatures,
    read_signed_document,
    sign_agreement,
)
from app.agreement_store import (
    CODE_APPROVALS_INCOMPLETE,
    AgreementConflictError,
    AgreementNotFoundError,
    AgreementPreconditionError,
    create_agreement,
    list_events,
    read_agreement,
    transition_agreement,
)
from app.consumer_contract_store import ConsumerActor
from tests import test_usage_index_db as index_db

tx = index_db.tx

pytestmark = pytest.mark.requires_db

ADA = ConsumerActor(user_id=None, label="ada@example.com")
BO = ConsumerActor(user_id=None, label="bo@example.com")

UPTIME = {
    "type": "uptime",
    "metric": "uptime_percent",
    "target": 99.9,
    "window": "monthly",
    "breach_consequence": {"type": "credit", "credit_percent": 10},
}


def _content(**overrides: Any) -> AgreementContent:
    body: Dict[str, Any] = {
        "title": "Orders API SLA",
        "parties": [
            {"name": "Acme", "role": "provider"},
            {"name": "Globex", "role": "consumer"},
            {"name": "Auditor", "role": "observer"},
        ],
        "terms": [UPTIME],
        "legal_text": "The parties agree to the service levels above.",
    }
    body.update(overrides)
    return AgreementContent.model_validate(body)


def _query(cursor: Any) -> Any:
    def run(sql: str, params: Tuple[Any, ...]) -> Any:
        cursor.execute(sql, params)
        return [dict(row) for row in cursor.fetchall()]

    return run


@pytest.fixture
def env(tx: Tuple[Any, Any]) -> Iterator[Dict[str, Any]]:
    """Two tenants on one rolled-back transaction."""
    db, cursor = tx
    cursor.execute("SELECT to_regclass('apiome.agreement_signature') AS t")
    if not cursor.fetchone()["t"]:
        pytest.skip("V484 not applied")
    yield {
        "db": db,
        "cursor": cursor,
        "q": _query(cursor),
        "a": index_db._tenant(cursor)["tenant"],
        "b": index_db._tenant(cursor)["tenant"],
    }


def _in_review(env: Dict[str, Any], **overrides: Any) -> Dict[str, Any]:
    """An agreement submitted for review."""
    agreement = create_agreement(env["db"], env["a"], _content(**overrides), actor=ADA)
    return transition_agreement(env["db"], env["a"], agreement["id"], "submit", actor=ADA)


def _approved(env: Dict[str, Any], **overrides: Any) -> Dict[str, Any]:
    """An agreement in review whose current version every required party approved."""
    agreement = _in_review(env, **overrides)
    for party in ("Acme", "Globex"):
        approve_agreement(env["db"], env["a"], agreement["id"], party, actor=ADA)
    return agreement


def _block(party: str, version: int = 1, **fields: Any) -> AgreementSignBody:
    body = {"party": party, "version": version, "signer_name": "Ada Lovelace", "acknowledged": True, **fields}
    return AgreementSignBody.model_validate(body)


def _sign(env: Dict[str, Any], agreement_id: str, party: str, version: int = 1, **kwargs: Any) -> Dict[str, Any]:
    actor = kwargs.pop("actor", ADA)
    ip_address = kwargs.pop("ip_address", "203.0.113.7")
    return sign_agreement(
        env["db"], env["a"], agreement_id, _block(party, version, **kwargs), actor=actor, ip_address=ip_address
    )


# ------------------------------------------------------------------------------------- signing


def test_signing_waits_for_the_approvals(env: Dict[str, Any]) -> None:
    agreement = _in_review(env)
    state = read_signatures(env["q"], env["a"], agreement["id"])
    assert state["can_sign"] is False and state["approvals_missing"] == ["Acme", "Globex"]
    assert state["missing"] == ["Acme", "Globex"] and state["signatures"] == [] and state["signed_document"] is None
    assert state["acknowledgment_text"] == ACKNOWLEDGMENT_TEXT

    approve_agreement(env["db"], env["a"], agreement["id"], "Acme", actor=ADA)
    with pytest.raises(AgreementConflictError) as early:
        _sign(env, agreement["id"], "Acme")
    assert early.value.code == CODE_APPROVALS_INCOMPLETE and early.value.status == "in_review"
    assert early.value.details == {"missing": ["Globex"], "version": 1}

    approve_agreement(env["db"], env["a"], agreement["id"], "Globex", actor=ADA)
    ready = read_signatures(env["q"], env["a"], agreement["id"])
    assert ready["can_sign"] is True and ready["approvals_missing"] == []


def test_a_signature_keeps_the_signer_the_time_the_address_and_the_acknowledgment(env: Dict[str, Any]) -> None:
    agreement = _approved(env)
    state = _sign(
        env,
        agreement["id"],
        " acme ",
        signer_name="  Ada Lovelace ",
        signer_title=" VP Engineering ",
        ip_address="::ffff:203.0.113.7",
    )
    assert state["status"] == "in_review" and state["missing"] == ["Globex"] and state["complete"] is False
    assert state["signed_document"] is None
    acme = state["parties"][0]
    assert acme["signed"] is True and (acme["signer_name"], acme["signer_title"]) == ("Ada Lovelace", "VP Engineering")
    (signature,) = state["signatures"]
    assert signature["party"] == "Acme" and signature["version"] == 1
    assert signature["signer"] == "ada@example.com" and signature["signed_at"] is not None
    assert signature["ip_address"] == "203.0.113.7"
    assert signature["acknowledgment_text"] == ACKNOWLEDGMENT_TEXT

    events = list_events(env["q"], env["a"], agreement["id"], limit=10)
    signed = [event for event in events if event["action"] == "sign"]
    assert [(e["party"], e["from_status"], e["to_status"], e["version"]) for e in signed] == [
        ("Acme", "in_review", "in_review", 1)
    ]


def test_an_unknown_address_is_recorded_as_none(env: Dict[str, Any]) -> None:
    agreement = _approved(env)
    state = _sign(env, agreement["id"], "Acme", ip_address="not-an-address")
    assert state["signatures"][0]["ip_address"] is None
    assert normalize_ip(None) is None and normalize_ip("") is None
    assert normalize_ip(" 2001:DB8::1 ") == "2001:db8::1" and normalize_ip("10.0.0.1") == "10.0.0.1"


def test_a_party_signs_a_version_once_and_an_observer_never(env: Dict[str, Any]) -> None:
    agreement = _approved(env)
    _sign(env, agreement["id"], "Acme")
    with pytest.raises(AgreementConflictError) as twice:
        _sign(env, agreement["id"], "ACME", actor=BO)
    assert twice.value.code == CODE_ALREADY_SIGNED
    with pytest.raises(AgreementNegotiationError) as observer:
        _sign(env, agreement["id"], "Auditor")
    assert observer.value.code == CODE_PARTY_DOES_NOT_SIGN
    with pytest.raises(AgreementNegotiationError) as unknown:
        _sign(env, agreement["id"], "Initech")
    assert unknown.value.code == CODE_UNKNOWN_PARTY
    with pytest.raises(AgreementPreconditionError) as stale:
        _sign(env, agreement["id"], "Globex", version=2)
    assert stale.value.current_version == 1
    assert len(read_signatures(env["q"], env["a"], agreement["id"])["signatures"]) == 1


def test_the_last_signature_activates_the_agreement_and_stores_the_signed_pdf(env: Dict[str, Any]) -> None:
    agreement = _approved(env)
    _sign(env, agreement["id"], "Globex", signer_name="Bo Chen", actor=BO, ip_address="198.51.100.9")
    assert read_agreement(env["q"], env["a"], agreement["id"])["status"] == "in_review"
    with pytest.raises(AgreementNotFoundError) as none_yet:
        read_signed_document(env["q"], env["a"], agreement["id"])
    assert none_yet.value.code == CODE_SIGNED_DOCUMENT_NOT_FOUND

    # One member may sign for more than one party; the observer is not waited for.
    state = _sign(env, agreement["id"], "Acme", actor=BO)
    assert state["status"] == "active" and state["complete"] is True and state["missing"] == []
    assert state["can_sign"] is False and state["approvals_missing"] == []
    assert read_agreement(env["q"], env["a"], agreement["id"])["status"] == "active"

    document = read_signed_document(env["q"], env["a"], agreement["id"])
    assert document["content"].startswith(b"%PDF-") and document["version"] == 1
    assert document["title"] == "Orders API SLA"
    assert document["sha256"] == signed_pdf_sha256(document["content"])
    assert state["signed_document"]["sha256"] == document["sha256"]
    assert state["signed_document"]["bytes"] == len(document["content"])
    assert state["signed_document"]["version"] == 1

    events = list_events(env["q"], env["a"], agreement["id"], limit=10)
    activation = [event for event in events if event["action"] == "activate"]
    assert [(e["from_status"], e["to_status"], e["reason"]) for e in activation] == [
        ("in_review", "active", "Every required party signed version 1.")
    ]
    assert sorted(event["party"] for event in events if event["action"] == "sign") == ["Acme", "Globex"]

    with pytest.raises(AgreementConflictError) as closed:
        _sign(env, agreement["id"], "Acme")
    assert closed.value.code == CODE_NOT_IN_REVIEW and closed.value.status == "active"


def test_a_proposal_leaves_the_new_version_unsigned(env: Dict[str, Any]) -> None:
    agreement = _approved(env)
    _sign(env, agreement["id"], "Acme")
    propose_revision(env["db"], env["a"], agreement["id"], _content(title="Orders API SLA v2"), actor=BO)

    state = read_signatures(env["q"], env["a"], agreement["id"])
    assert state["version"] == 2 and state["can_sign"] is False
    assert state["missing"] == ["Acme", "Globex"] and state["parties"][0]["signed"] is False
    # The version 1 signature is still on record.
    assert [(s["party"], s["version"]) for s in state["signatures"]] == [("Acme", 1)]

    for party in ("Acme", "Globex"):
        approve_agreement(env["db"], env["a"], agreement["id"], party, actor=ADA)
    with pytest.raises(AgreementPreconditionError):
        _sign(env, agreement["id"], "Acme", version=1)
    _sign(env, agreement["id"], "Acme", version=2)
    done = _sign(env, agreement["id"], "Globex", version=2)
    assert done["status"] == "active" and done["signed_document"]["version"] == 2
    assert [(s["party"], s["version"]) for s in done["signatures"]].count(("Acme", 1)) == 1


def test_only_an_agreement_in_review_is_signed(env: Dict[str, Any]) -> None:
    draft = create_agreement(env["db"], env["a"], _content(), actor=ADA)
    with pytest.raises(AgreementConflictError) as refused:
        _sign(env, draft["id"], "Acme")
    assert refused.value.code == CODE_NOT_IN_REVIEW and refused.value.status == "draft"
    state = read_signatures(env["q"], env["a"], draft["id"])
    assert state["status"] == "draft" and state["can_sign"] is False and state["approvals_missing"] == []


# ------------------------------------------------------------------------------ schema guarantees


def test_signatures_and_the_signed_document_are_immutable(env: Dict[str, Any]) -> None:
    agreement = _approved(env)
    _sign(env, agreement["id"], "Acme")
    _sign(env, agreement["id"], "Globex")
    cursor = env["cursor"]
    for sql in (
        "UPDATE apiome.agreement_signature SET signer_name = 'Mallory' WHERE agreement_id = %s::uuid",
        "UPDATE apiome.agreement_signature SET ip_address = '10.0.0.1' WHERE agreement_id = %s::uuid",
        "UPDATE apiome.agreement_signature SET signed_at = now() - interval '1 day' WHERE agreement_id = %s::uuid",
        "UPDATE apiome.agreement_signature SET acknowledgment_text = 'x' WHERE agreement_id = %s::uuid",
        "UPDATE apiome.agreement_signed_document SET content = '\\x00' WHERE agreement_id = %s::uuid",
        "UPDATE apiome.agreement_signed_document SET sha256 = repeat('0', 64) WHERE agreement_id = %s::uuid",
    ):
        cursor.execute("SAVEPOINT immutable")
        with pytest.raises(psycopg2.Error) as raised:
            cursor.execute(sql, (agreement["id"],))
        assert raised.value.pgcode == "23001", sql  # restrict_violation
        cursor.execute("ROLLBACK TO SAVEPOINT immutable")

    # An activated agreement is never deleted (V480), so its signatures are not either.
    cursor.execute("SAVEPOINT kept")
    with pytest.raises(psycopg2.Error):
        cursor.execute("DELETE FROM apiome.agreement WHERE id = %s::uuid", (agreement["id"],))
    cursor.execute("ROLLBACK TO SAVEPOINT kept")


def test_a_deleted_signer_leaves_the_signature_with_the_name(env: Dict[str, Any]) -> None:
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
    member = ConsumerActor(user_id=user_id, label=f"{suffix}@example.com")
    agreement = _approved(env)
    _sign(env, agreement["id"], "Acme", actor=member)
    assert user_id in participant_user_ids(env["q"], env["a"], agreement["id"])

    cursor.execute("DELETE FROM apiome.users WHERE id = %s::uuid", (user_id,))
    (signature,) = read_signatures(env["q"], env["a"], agreement["id"])["signatures"]
    assert signature["signer_name"] == "Ada Lovelace" and signature["signer"] == f"{suffix}@example.com"
    cursor.execute(
        "SELECT signer_user_id FROM apiome.agreement_signature WHERE agreement_id = %s::uuid", (agreement["id"],)
    )
    assert cursor.fetchone()["signer_user_id"] is None


def test_nothing_crosses_a_tenant(env: Dict[str, Any]) -> None:
    agreement = _approved(env)
    _sign(env, agreement["id"], "Acme")
    _sign(env, agreement["id"], "Globex")
    with pytest.raises(AgreementNotFoundError):
        read_signatures(env["q"], env["b"], agreement["id"])
    with pytest.raises(AgreementNotFoundError):
        read_signed_document(env["q"], env["b"], agreement["id"])
    with pytest.raises(AgreementNotFoundError):
        sign_agreement(env["db"], env["b"], agreement["id"], _block("Acme"), actor=ADA)
    with pytest.raises(AgreementNotFoundError):
        read_signatures(env["q"], env["a"], "not-an-id")


def test_a_tenant_delete_removes_the_signatures(env: Dict[str, Any]) -> None:
    agreement = _approved(env)
    _sign(env, agreement["id"], "Acme")
    _sign(env, agreement["id"], "Globex")
    cursor = env["cursor"]
    cursor.execute("DELETE FROM apiome.tenants WHERE id = %s::uuid", (env["a"],))
    for table in ("agreement_signature", "agreement_signed_document"):
        cursor.execute(f"SELECT count(*) AS n FROM apiome.{table} WHERE agreement_id = %s::uuid", (agreement["id"],))
        assert cursor.fetchone()["n"] == 0
