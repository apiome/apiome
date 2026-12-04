"""Agreements against a live Postgres — CAG-1.1 (#6975).

What only the real schema (apiome-db V480) and the real SQL prove:

* creating writes the row, version 1 and a ``create`` event; every edit writes the next version and
  keeps the earlier ones readable;
* the lifecycle is draft → in_review → active → terminated and nothing else; each move is an event;
* only a draft is edited or deleted — the store refuses, and so does the database trigger;
* versions and events are write-once;
* the list filters by status, party and date range and pages by cursor;
* nothing crosses a tenant.

Runs inside one always-rolled-back transaction (so every ``CURRENT_TIMESTAMP`` is the same). Skipped
when no database is reachable or V480 is not applied.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, Iterator, Tuple

import psycopg2
import pytest

from app.agreement_model import AgreementContent
from app.agreement_negotiation_store import approve_agreement
from app.agreement_signing_model import AgreementSignBody
from app.agreement_signing_store import sign_agreement
from app.agreement_store import (
    CODE_INVALID_TRANSITION,
    CODE_NOT_A_DRAFT,
    AgreementConflictError,
    AgreementNotFoundError,
    AgreementPreconditionError,
    create_agreement,
    delete_agreement,
    list_agreements,
    list_events,
    list_versions,
    read_agreement,
    read_version,
    transition_agreement,
    update_agreement,
)
from app.consumer_contract_store import ConsumerActor
from tests import test_usage_index_db as index_db

tx = index_db.tx

pytestmark = pytest.mark.requires_db

ACTOR = ConsumerActor(user_id=None, label="ada@example.com")

#: A term as the editor writes it (CAG-1.2).
UPTIME = {
    "type": "uptime",
    "metric": "uptime_percent",
    "target": 99.9,
    "window": "monthly",
    "breach_consequence": {"type": "credit", "credit_percent": 10},
}


def _content(title: str = "Orders API SLA", **overrides: Any) -> AgreementContent:
    body: Dict[str, Any] = {
        "title": title,
        "parties": [
            {"name": "Acme", "role": "provider"},
            {"name": "Globex", "role": "consumer"},
            {"name": "Auditor", "role": "observer"},
        ],
        "terms": [
            UPTIME,
            {
                "type": "rate_limit",
                "metric": "requests_per_second",
                "target": 100,
                "window": "rolling_24h",
                "breach_consequence": {"type": "notification"},
            },
        ],
        "effective_start": "2027-01-01",
        "effective_end": "2027-12-31",
    }
    body.update(overrides)
    return AgreementContent.model_validate(body)


@pytest.fixture
def env(tx: Tuple[Any, Any]) -> Iterator[Dict[str, Any]]:
    """Two tenants on one rolled-back transaction."""
    db, cursor = tx
    cursor.execute("SELECT to_regclass('apiome.agreement_event') AS t")
    if not cursor.fetchone()["t"]:
        pytest.skip("V480 not applied")
    yield {
        "db": db,
        "cursor": cursor,
        "q": _query(cursor),
        "a": index_db._tenant(cursor)["tenant"],
        "b": index_db._tenant(cursor)["tenant"],
    }


def _query(cursor: Any) -> Any:
    def run(sql: str, params: Tuple[Any, ...]) -> Any:
        cursor.execute(sql, params)
        return [dict(row) for row in cursor.fetchall()]

    return run


def _create(env: Dict[str, Any], tenant: str = "a", **overrides: Any) -> Dict[str, Any]:
    return create_agreement(env["db"], env[tenant], _content(**overrides), actor=ACTOR)


def test_create_writes_version_one_and_a_create_event(env: Dict[str, Any]) -> None:
    agreement = _create(env)
    assert agreement["status"] == "draft" and agreement["version"] == 1
    assert agreement["effective_start"] == date(2027, 1, 1)
    assert [party["role"] for party in agreement["parties"]] == ["provider", "consumer", "observer"]
    assert agreement["terms"][0] == {**UPTIME, "id": "term-1"}
    assert agreement["created_by"] == "ada@example.com"

    versions = list_versions(env["q"], env["a"], agreement["id"], limit=10)
    assert [v["number"] for v in versions] == [1]
    assert len(versions[0]["content_hash"]) == 64
    events = list_events(env["q"], env["a"], agreement["id"], limit=10)
    assert [(e["action"], e["from_status"], e["to_status"], e["version"]) for e in events] == [
        ("create", None, "draft", 1)
    ]


def test_every_edit_is_a_new_version_and_old_ones_stay_readable(env: Dict[str, Any]) -> None:
    agreement = _create(env)
    edited = update_agreement(env["db"], env["a"], agreement["id"], _content("Orders API SLA v2"), actor=ACTOR)
    assert edited["version"] == 2 and edited["title"] == "Orders API SLA v2"
    again = update_agreement(
        env["db"], env["a"], agreement["id"], _content("Orders API SLA v3"), actor=ACTOR, expected_version=2
    )
    assert again["version"] == 3
    assert [v["number"] for v in list_versions(env["q"], env["a"], agreement["id"], limit=10)] == [3, 2, 1]
    assert read_version(env["q"], env["a"], agreement["id"], 1)["title"] == "Orders API SLA"
    assert [v["number"] for v in list_versions(env["q"], env["a"], agreement["id"], limit=10, before=3)] == [2, 1]
    with pytest.raises(AgreementNotFoundError):
        read_version(env["q"], env["a"], agreement["id"], 9)


def test_a_stale_edit_is_refused(env: Dict[str, Any]) -> None:
    agreement = _create(env)
    update_agreement(env["db"], env["a"], agreement["id"], _content("B"), actor=ACTOR)
    with pytest.raises(AgreementPreconditionError) as caught:
        update_agreement(env["db"], env["a"], agreement["id"], _content("C"), actor=ACTOR, expected_version=1)
    assert caught.value.current_version == 2


def test_the_lifecycle_moves_in_order_and_logs_each_move(env: Dict[str, Any]) -> None:
    agreement = _create(env)
    with pytest.raises(AgreementConflictError) as caught:
        transition_agreement(env["db"], env["a"], agreement["id"], "activate", actor=ACTOR)
    assert caught.value.code == CODE_INVALID_TRANSITION and caught.value.status == "draft"

    assert transition_agreement(env["db"], env["a"], agreement["id"], "submit", actor=ACTOR)["status"] == "in_review"
    # CAG-1.4: every provider and consumer approves the current version before it is activated.
    for party in ("Acme", "Globex"):
        approve_agreement(env["db"], env["a"], agreement["id"], party, actor=ACTOR)
    # CAG-1.5: each of them then signs it, and the last signature activates it.
    for party in ("Acme", "Globex"):
        body = AgreementSignBody(party=party, version=1, signer_name="Ada Lovelace", acknowledged=True)
        signed = sign_agreement(env["db"], env["a"], agreement["id"], body, actor=ACTOR)
    assert signed["status"] == "active"
    done = transition_agreement(env["db"], env["a"], agreement["id"], "terminate", actor=ACTOR, reason=" breach ")
    assert done["status"] == "terminated"
    for action in ("submit", "activate", "terminate"):
        with pytest.raises(AgreementConflictError):
            transition_agreement(env["db"], env["a"], agreement["id"], action, actor=ACTOR)

    events = list_events(env["q"], env["a"], agreement["id"], limit=10)
    moves = sorted(
        (e["action"], e["from_status"], e["to_status"], e["reason"])
        for e in events
        if e["action"] not in ("approve", "sign")
    )
    assert moves == [
        ("activate", "in_review", "active", "Every required party signed version 1."),
        ("create", None, "draft", None),
        ("submit", "draft", "in_review", None),
        ("terminate", "active", "terminated", "breach"),
    ]


def test_only_a_draft_is_edited_or_deleted(env: Dict[str, Any]) -> None:
    agreement = _create(env)
    transition_agreement(env["db"], env["a"], agreement["id"], "submit", actor=ACTOR)
    with pytest.raises(AgreementConflictError) as caught:
        update_agreement(env["db"], env["a"], agreement["id"], _content("X"), actor=ACTOR)
    assert caught.value.code == CODE_NOT_A_DRAFT
    with pytest.raises(AgreementConflictError):
        delete_agreement(env["db"], env["a"], agreement["id"])

    # The database refuses it too.
    cursor = env["cursor"]
    cursor.execute("SAVEPOINT raw_delete")
    with pytest.raises(psycopg2.Error) as raw:
        cursor.execute("DELETE FROM apiome.agreement WHERE id = %s::uuid", (agreement["id"],))
    assert raw.value.pgcode == "23001"  # restrict_violation
    cursor.execute("ROLLBACK TO SAVEPOINT raw_delete")

    draft = _create(env, title="Draft")
    assert delete_agreement(env["db"], env["a"], draft["id"]) == {"id": draft["id"], "version": 1}
    with pytest.raises(AgreementNotFoundError):
        read_agreement(env["q"], env["a"], draft["id"])
    cursor.execute("SELECT count(*) AS n FROM apiome.agreement_version WHERE agreement_id = %s::uuid", (draft["id"],))
    assert cursor.fetchone()["n"] == 0


def test_versions_and_events_are_write_once(env: Dict[str, Any]) -> None:
    agreement = _create(env)
    cursor = env["cursor"]
    for sql in (
        "UPDATE apiome.agreement_version SET title = 'changed' WHERE agreement_id = %s::uuid",
        "UPDATE apiome.agreement_event SET reason = 'changed' WHERE agreement_id = %s::uuid",
    ):
        cursor.execute("SAVEPOINT write_once")
        with pytest.raises(psycopg2.Error) as raised:
            cursor.execute(sql, (agreement["id"],))
        assert raised.value.pgcode == "23001"
        cursor.execute("ROLLBACK TO SAVEPOINT write_once")


def test_a_tenant_delete_removes_its_agreements_whatever_their_status(env: Dict[str, Any]) -> None:
    agreement = _create(env)
    transition_agreement(env["db"], env["a"], agreement["id"], "submit", actor=ACTOR)
    cursor = env["cursor"]
    cursor.execute("DELETE FROM apiome.tenants WHERE id = %s::uuid", (env["a"],))
    cursor.execute("SELECT count(*) AS n FROM apiome.agreement WHERE id = %s::uuid", (agreement["id"],))
    assert cursor.fetchone()["n"] == 0


def test_the_list_filters_and_pages(env: Dict[str, Any]) -> None:
    first = _create(env, title="First")
    second = _create(
        env,
        title="Second",
        parties=[{"name": "Initech", "role": "provider"}, {"name": "Globex", "role": "consumer"}],
        effective_start="2028-01-01",
        effective_end=None,
    )
    third = _create(env, title="Third", effective_start=None, effective_end="2026-06-30")
    transition_agreement(env["db"], env["a"], second["id"], "submit", actor=ACTOR)

    def ids(**filters: Any) -> set:
        return {row["id"] for row in list_agreements(env["q"], env["a"], limit=50, **filters)}

    assert ids() == {first["id"], second["id"], third["id"]}
    assert ids(statuses=["in_review"]) == {second["id"]}
    assert ids(statuses=["draft", "in_review"]) == {first["id"], second["id"], third["id"]}
    assert ids(party="Initech") == {second["id"]}
    assert ids(party="Globex") == {first["id"], second["id"], third["id"]}
    assert ids(party="globex") == set()
    # In effect at some point between the two days; a missing date is open-ended.
    assert ids(effective_from=date(2027, 6, 1), effective_to=date(2027, 6, 30)) == {first["id"]}
    assert ids(effective_from=date(2029, 1, 1)) == {second["id"]}
    assert ids(effective_to=date(2026, 1, 1)) == {third["id"]}

    page_one = list_agreements(env["q"], env["a"], limit=2)
    last = page_one[-1]
    page_two = list_agreements(env["q"], env["a"], limit=2, after=(last["created_at"], last["id"]))
    assert len(page_one) == 2 and len(page_two) == 1
    assert {row["id"] for row in page_one + page_two} == {first["id"], second["id"], third["id"]}


def test_nothing_crosses_a_tenant(env: Dict[str, Any]) -> None:
    agreement = _create(env, tenant="a")
    with pytest.raises(AgreementNotFoundError):
        read_agreement(env["q"], env["b"], agreement["id"])
    with pytest.raises(AgreementNotFoundError):
        update_agreement(env["db"], env["b"], agreement["id"], _content("Hijack"), actor=ACTOR)
    with pytest.raises(AgreementNotFoundError):
        transition_agreement(env["db"], env["b"], agreement["id"], "submit", actor=ACTOR)
    with pytest.raises(AgreementNotFoundError):
        delete_agreement(env["db"], env["b"], agreement["id"])
    with pytest.raises(AgreementNotFoundError):
        list_events(env["q"], env["b"], agreement["id"], limit=10)
    assert list_agreements(env["q"], env["b"], limit=10) == []

    # The composite key refuses a version filed under another tenant's agreement.
    cursor = env["cursor"]
    cursor.execute("SAVEPOINT cross_tenant")
    with pytest.raises(psycopg2.Error):
        cursor.execute(
            """INSERT INTO apiome.agreement_event (tenant_id, agreement_id, action, to_status, version)
               VALUES (%s::uuid, %s::uuid, 'update', 'draft', 1)""",
            (env["b"], agreement["id"]),
        )
    cursor.execute("ROLLBACK TO SAVEPOINT cross_tenant")


def test_a_malformed_id_is_not_found(env: Dict[str, Any]) -> None:
    with pytest.raises(AgreementNotFoundError):
        read_agreement(env["q"], env["a"], "not-a-uuid")
    with pytest.raises(AgreementNotFoundError):
        transition_agreement(env["db"], env["a"], "not-a-uuid", "submit", actor=ACTOR)
