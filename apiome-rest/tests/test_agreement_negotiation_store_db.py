"""Agreement negotiation against a live Postgres — CAG-1.4 (#6978).

What only the real schema (apiome-db V483) and the real SQL prove:

* comments are on a clause of the current version or on the agreement, replies are one level deep,
  and the list reads oldest first, by clause and by cursor;
* a proposal is the next version, changes nothing when it is the current content, and leaves every
  earlier approval in place while the new version has none;
* a party approves a version once, an observer never, and the checklist remembers the last version
  each party approved;
* the agreement is activated only when every provider and consumer approved the same version;
* only an agreement in review is negotiated; the history stays readable afterwards;
* comments and approvals are write-once, and nothing crosses a tenant;
* the people emailed are the active members who took part.

Runs inside one always-rolled-back transaction (so every ``CURRENT_TIMESTAMP`` is the same). Skipped
when no database is reachable or V483 is not applied.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, Iterator, List, Tuple

import psycopg2
import pytest

from app.agreement_model import AgreementContent
from app.agreement_negotiation_model import AgreementCommentBody
from app.agreement_negotiation_store import (
    CODE_ALREADY_APPROVED,
    CODE_COMMENT_NOT_FOUND,
    CODE_NO_CHANGES,
    CODE_NOT_IN_REVIEW,
    CODE_PARTY_DOES_NOT_APPROVE,
    CODE_REPLY_TO_REPLY,
    CODE_UNKNOWN_PARTY,
    CODE_UNKNOWN_TERM,
    AgreementNegotiationError,
    add_comment,
    approve_agreement,
    list_comments,
    participant_user_ids,
    propose_revision,
    read_approvals,
)
from app.agreement_signing_model import AgreementSignBody
from app.agreement_signing_store import sign_agreement
from app.agreement_store import (
    CODE_APPROVALS_INCOMPLETE,
    CODE_SIGNATURES_INCOMPLETE,
    AgreementConflictError,
    AgreementNotFoundError,
    AgreementPreconditionError,
    create_agreement,
    list_events,
    list_versions,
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
LATENCY = {
    "type": "latency",
    "metric": "p95",
    "target": 300,
    "window": "rolling_24h",
    "breach_consequence": {"type": "notification"},
}


def _content(**overrides: Any) -> AgreementContent:
    body: Dict[str, Any] = {
        "title": "Orders API SLA",
        "parties": [
            {"name": "Acme", "role": "provider"},
            {"name": "Globex", "role": "consumer"},
            {"name": "Auditor", "role": "observer"},
        ],
        "terms": [UPTIME, LATENCY],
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
    cursor.execute("SELECT to_regclass('apiome.agreement_approval') AS t")
    if not cursor.fetchone()["t"]:
        pytest.skip("V483 not applied")
    yield {
        "db": db,
        "cursor": cursor,
        "q": _query(cursor),
        "a": index_db._tenant(cursor)["tenant"],
        "b": index_db._tenant(cursor)["tenant"],
    }


def _in_review(env: Dict[str, Any], tenant: str = "a", actor: ConsumerActor = ADA, **overrides: Any) -> Dict[str, Any]:
    """An agreement submitted for review."""
    agreement = create_agreement(env["db"], env[tenant], _content(**overrides), actor=actor)
    return transition_agreement(env["db"], env[tenant], agreement["id"], "submit", actor=actor)


def _sign(env: Dict[str, Any], agreement_id: str, party: str, version: int) -> Dict[str, Any]:
    """Sign ``version`` for ``party`` (CAG-1.5): the last required signature activates the agreement."""
    body = AgreementSignBody(party=party, version=version, signer_name="Ada Lovelace", acknowledged=True)
    return sign_agreement(env["db"], env["a"], agreement_id, body, actor=ADA)


def _say(env: Dict[str, Any], agreement: Dict[str, Any], body: str, **fields: Any) -> Dict[str, Any]:
    comment = AgreementCommentBody(body=body, **fields)
    return add_comment(env["db"], env["a"], agreement["id"], comment, actor=BO)


# ------------------------------------------------------------------------------------- comments


def test_comments_are_on_a_clause_or_the_agreement_and_replies_join_their_thread(env: Dict[str, Any]) -> None:
    agreement = _in_review(env)
    assert [term["id"] for term in agreement["terms"]] == ["term-1", "term-2"]

    on_clause = _say(env, agreement, "  Can we raise it to 99.95?  ", term_id="term-1")
    assert on_clause["term_id"] == "term-1" and on_clause["parent_id"] is None
    assert on_clause["body"] == "Can we raise it to 99.95?" and on_clause["version"] == 1
    assert on_clause["author"] == "bo@example.com"

    general = _say(env, agreement, "Dates look fine.")
    assert general["term_id"] is None

    reply = _say(env, agreement, "Yes, for a higher credit.", parent_id=on_clause["id"])
    assert reply["parent_id"] == on_clause["id"] and reply["term_id"] == "term-1"

    everything = list_comments(env["q"], env["a"], agreement["id"], limit=10)
    assert {c["id"] for c in everything} == {on_clause["id"], general["id"], reply["id"]}
    on_term = list_comments(env["q"], env["a"], agreement["id"], limit=10, term_id="term-1")
    assert {c["id"] for c in on_term} == {on_clause["id"], reply["id"]}
    assert list_comments(env["q"], env["a"], agreement["id"], limit=10, term_id="term-2") == []


def test_a_comment_names_a_real_clause_and_a_real_opening_comment(env: Dict[str, Any]) -> None:
    agreement = _in_review(env)
    other = _in_review(env, title="Other")
    with pytest.raises(AgreementNegotiationError) as unknown:
        _say(env, agreement, "?", term_id="term-9")
    assert unknown.value.code == CODE_UNKNOWN_TERM

    opening = _say(env, agreement, "Opening")
    reply = _say(env, agreement, "Reply", parent_id=opening["id"])
    with pytest.raises(AgreementNegotiationError) as nested:
        _say(env, agreement, "Reply to a reply", parent_id=reply["id"])
    assert nested.value.code == CODE_REPLY_TO_REPLY

    for parent in (str(uuid.uuid4()), _say(env, other, "Elsewhere")["id"]):
        with pytest.raises(AgreementNotFoundError) as missing:
            _say(env, agreement, "Reply", parent_id=parent)
        assert missing.value.code == CODE_COMMENT_NOT_FOUND


def test_the_comment_list_pages_by_cursor_without_repeats(env: Dict[str, Any]) -> None:
    agreement = _in_review(env)
    written = {_say(env, agreement, f"Comment {n}")["id"] for n in range(5)}
    seen: List[str] = []
    after = None
    while True:
        page = list_comments(env["q"], env["a"], agreement["id"], limit=2, after=after)
        if not page:
            break
        seen.extend(comment["id"] for comment in page)
        after = (page[-1]["created_at"], page[-1]["id"])
    assert len(seen) == 5 and set(seen) == written


# ------------------------------------------------------------------------------------- proposals


def test_a_proposal_is_the_next_version_and_resets_the_approvals(env: Dict[str, Any]) -> None:
    agreement = _in_review(env)
    for party in ("Acme", "Globex"):
        approve_agreement(env["db"], env["a"], agreement["id"], party, actor=ADA, expected_version=1)
    assert read_approvals(env["q"], env["a"], agreement["id"])["complete"] is True

    raised = dict(agreement["terms"][0], target=99.95)
    proposed = propose_revision(
        env["db"],
        env["a"],
        agreement["id"],
        _content(terms=[raised, agreement["terms"][1]]),
        actor=BO,
        expected_version=1,
        summary=" Raise uptime ",
    )
    assert proposed["version"] == 2 and proposed["status"] == "in_review"
    assert proposed["terms"][0]["target"] == 99.95 and proposed["terms"][0]["id"] == "term-1"
    assert proposed["updated_by"] == "bo@example.com"

    # Both versions are kept: the evolution of the terms.
    versions = list_versions(env["q"], env["a"], agreement["id"], limit=10)
    assert [(v["number"], v["terms"][0]["target"]) for v in versions] == [(2, 99.95), (1, 99.9)]

    state = read_approvals(env["q"], env["a"], agreement["id"])
    assert state["version"] == 2 and state["complete"] is False and state["missing"] == ["Acme", "Globex"]
    by_party = {row["party"]: row for row in state["parties"]}
    assert by_party["Acme"]["approved"] is False and by_party["Acme"]["last_approved_version"] == 1
    # The approvals of version 1 are history, not deleted.
    assert sorted((a["party"], a["version"]) for a in state["history"]) == [("Acme", 1), ("Globex", 1)]

    events = list_events(env["q"], env["a"], agreement["id"], limit=10)
    propose = next(e for e in events if e["action"] == "propose")
    assert (propose["from_status"], propose["to_status"], propose["version"]) == ("in_review", "in_review", 2)
    assert propose["reason"] == "Raise uptime" and propose["actor"] == "bo@example.com"


def test_a_proposal_must_change_something_and_be_based_on_the_current_version(env: Dict[str, Any]) -> None:
    agreement = _in_review(env)
    with pytest.raises(AgreementNegotiationError) as same:
        propose_revision(env["db"], env["a"], agreement["id"], _content(terms=agreement["terms"]), actor=BO)
    assert same.value.code == CODE_NO_CHANGES
    # The same terms sent without their ids are still the same content.
    with pytest.raises(AgreementNegotiationError):
        propose_revision(env["db"], env["a"], agreement["id"], _content(), actor=BO)

    propose_revision(env["db"], env["a"], agreement["id"], _content(title="Orders API SLA v2"), actor=BO)
    with pytest.raises(AgreementPreconditionError) as stale:
        propose_revision(
            env["db"], env["a"], agreement["id"], _content(title="Orders API SLA v3"), actor=BO, expected_version=1
        )
    assert stale.value.current_version == 2


# ------------------------------------------------------------------------------------- approvals


def test_a_party_approves_a_version_once_and_an_observer_never(env: Dict[str, Any]) -> None:
    agreement = _in_review(env)
    state = approve_agreement(env["db"], env["a"], agreement["id"], "  globex ", actor=BO, note=" Legal ok ")
    row = next(p for p in state["parties"] if p["party"] == "Globex")
    assert row["approved"] and row["approved_by"] == "bo@example.com" and row["note"] == "Legal ok"
    assert state["missing"] == ["Acme"] and state["complete"] is False
    assert [(p["party"], p["required"]) for p in state["parties"]] == [
        ("Acme", True),
        ("Globex", True),
        ("Auditor", False),
    ]

    with pytest.raises(AgreementConflictError) as again:
        approve_agreement(env["db"], env["a"], agreement["id"], "Globex", actor=ADA)
    assert again.value.code == CODE_ALREADY_APPROVED
    with pytest.raises(AgreementNegotiationError) as observer:
        approve_agreement(env["db"], env["a"], agreement["id"], "Auditor", actor=ADA)
    assert observer.value.code == CODE_PARTY_DOES_NOT_APPROVE
    with pytest.raises(AgreementNegotiationError) as nobody:
        approve_agreement(env["db"], env["a"], agreement["id"], "Initech", actor=ADA)
    assert nobody.value.code == CODE_UNKNOWN_PARTY
    with pytest.raises(AgreementPreconditionError) as stale:
        approve_agreement(env["db"], env["a"], agreement["id"], "Acme", actor=ADA, expected_version=7)
    assert stale.value.current_version == 1

    approve = [e for e in list_events(env["q"], env["a"], agreement["id"], limit=10) if e["action"] == "approve"]
    assert [(e["party"], e["version"], e["reason"]) for e in approve] == [("Globex", 1, "Legal ok")]


def test_activation_waits_for_every_required_party_on_the_same_version(env: Dict[str, Any]) -> None:
    agreement = _in_review(env)
    key = (env["db"], env["a"], agreement["id"])

    with pytest.raises(AgreementConflictError) as none:
        transition_agreement(*key, "activate", actor=ADA)
    assert none.value.code == CODE_APPROVALS_INCOMPLETE and none.value.status == "in_review"
    assert none.value.details == {"missing": ["Acme", "Globex"], "version": 1}

    approve_agreement(*key, "Acme", actor=ADA)
    with pytest.raises(AgreementConflictError) as one:
        transition_agreement(*key, "activate", actor=ADA)
    assert one.value.details["missing"] == ["Globex"]

    # Globex proposes instead of approving: Acme's approval was for version 1.
    propose_revision(*key, _content(title="Orders API SLA v2"), actor=BO)
    approve_agreement(*key, "Globex", actor=BO)
    with pytest.raises(AgreementConflictError) as mixed:
        transition_agreement(*key, "activate", actor=ADA)
    assert mixed.value.details == {"missing": ["Acme"], "version": 2}

    approve_agreement(*key, "Acme", actor=ADA)
    assert read_approvals(env["q"], env["a"], agreement["id"])["complete"] is True
    # The observer never approved, and is not waited for. CAG-1.5: the approved version is then signed,
    # and the last signature — not this call — activates it.
    with pytest.raises(AgreementConflictError) as unsigned:
        transition_agreement(*key, "activate", actor=ADA)
    assert unsigned.value.code == CODE_SIGNATURES_INCOMPLETE
    assert unsigned.value.details == {"missing": ["Acme", "Globex"], "version": 2}
    assert _sign(env, agreement["id"], "Acme", 2)["status"] == "in_review"
    assert _sign(env, agreement["id"], "Globex", 2)["status"] == "active"


def test_only_an_agreement_in_review_is_negotiated_and_its_history_stays_readable(env: Dict[str, Any]) -> None:
    draft = create_agreement(env["db"], env["a"], _content(), actor=ADA)
    active = _in_review(env, title="Active")
    comment = _say(env, active, "Before activation", term_id="term-1")
    for party in ("Acme", "Globex"):
        approve_agreement(env["db"], env["a"], active["id"], party, actor=ADA)
    for party in ("Acme", "Globex"):
        _sign(env, active["id"], party, 1)

    for agreement, status in ((draft, "draft"), (active, "active")):
        for attempt in (
            lambda: add_comment(env["db"], env["a"], agreement["id"], AgreementCommentBody(body="Hi"), actor=BO),
            lambda: propose_revision(env["db"], env["a"], agreement["id"], _content(title="X"), actor=BO),
            lambda: approve_agreement(env["db"], env["a"], agreement["id"], "Acme", actor=BO),
        ):
            with pytest.raises(AgreementConflictError) as refused:
                attempt()
            assert refused.value.code == CODE_NOT_IN_REVIEW and refused.value.status == status

    assert [c["id"] for c in list_comments(env["q"], env["a"], active["id"], limit=10)] == [comment["id"]]
    state = read_approvals(env["q"], env["a"], active["id"])
    assert state["status"] == "active" and state["complete"] is True and len(state["history"]) == 2
    assert read_approvals(env["q"], env["a"], draft["id"])["missing"] == ["Acme", "Globex"]


# ------------------------------------------------------------------------------ schema guarantees


def test_comments_and_approvals_are_write_once(env: Dict[str, Any]) -> None:
    agreement = _in_review(env)
    _say(env, agreement, "Kept as written")
    approve_agreement(env["db"], env["a"], agreement["id"], "Acme", actor=ADA)
    cursor = env["cursor"]
    for sql in (
        "UPDATE apiome.agreement_comment SET body = 'changed' WHERE agreement_id = %s::uuid",
        "UPDATE apiome.agreement_approval SET party = 'Globex' WHERE agreement_id = %s::uuid",
        "UPDATE apiome.agreement_approval SET version = 9 WHERE agreement_id = %s::uuid",
    ):
        cursor.execute("SAVEPOINT write_once")
        with pytest.raises(psycopg2.Error) as raised:
            cursor.execute(sql, (agreement["id"],))
        assert raised.value.pgcode == "23001"  # restrict_violation
        cursor.execute("ROLLBACK TO SAVEPOINT write_once")


def test_nothing_crosses_a_tenant(env: Dict[str, Any]) -> None:
    agreement = _in_review(env)
    comment = _say(env, agreement, "Ours")
    with pytest.raises(AgreementNotFoundError):
        list_comments(env["q"], env["b"], agreement["id"], limit=10)
    with pytest.raises(AgreementNotFoundError):
        read_approvals(env["q"], env["b"], agreement["id"])
    with pytest.raises(AgreementNotFoundError):
        approve_agreement(env["db"], env["b"], agreement["id"], "Acme", actor=ADA)
    with pytest.raises(AgreementNotFoundError):
        add_comment(
            env["db"], env["b"], agreement["id"], AgreementCommentBody(body="x", parent_id=comment["id"]), actor=BO
        )
    with pytest.raises(AgreementNotFoundError):
        propose_revision(env["db"], env["b"], agreement["id"], _content(title="Theirs"), actor=BO)
    with pytest.raises(AgreementNotFoundError):
        list_comments(env["q"], env["a"], "not-an-id", limit=10)


def test_a_tenant_delete_removes_the_negotiation(env: Dict[str, Any]) -> None:
    agreement = _in_review(env)
    opening = _say(env, agreement, "Opening")
    _say(env, agreement, "Reply", parent_id=opening["id"])
    approve_agreement(env["db"], env["a"], agreement["id"], "Acme", actor=ADA)
    cursor = env["cursor"]
    cursor.execute("DELETE FROM apiome.tenants WHERE id = %s::uuid", (env["a"],))
    for table in ("agreement_comment", "agreement_approval"):
        cursor.execute(f"SELECT count(*) AS n FROM apiome.{table} WHERE agreement_id = %s::uuid", (agreement["id"],))
        assert cursor.fetchone()["n"] == 0


# ---------------------------------------------------------------------------------- participants


def _member(cursor: Any, tenant: str, status: str = "active") -> ConsumerActor:
    """A user who is a member of ``tenant`` with ``status``."""
    suffix = uuid.uuid4().hex[:10]
    cursor.execute(
        "INSERT INTO apiome.users (email, password, name) VALUES (%s, 'x', %s) RETURNING id::text AS id",
        (f"{suffix}@example.com", f"User {suffix}"),
    )
    user_id = cursor.fetchone()["id"]
    cursor.execute(
        "INSERT INTO apiome.tenant_users (tenant_id, user_id, status) VALUES (%s::uuid, %s::uuid, %s)",
        (tenant, user_id, status),
    )
    return ConsumerActor(user_id=user_id, label=f"{suffix}@example.com")


def test_the_participants_are_the_active_members_who_took_part(env: Dict[str, Any]) -> None:
    cursor = env["cursor"]
    author = _member(cursor, env["a"])
    commenter = _member(cursor, env["a"])
    approver = _member(cursor, env["a"])
    suspended = _member(cursor, env["a"], status="suspended")
    bystander = _member(cursor, env["a"])
    outsider = _member(cursor, env["b"])

    agreement = _in_review(env, actor=author)
    key = (env["db"], env["a"], agreement["id"])
    add_comment(*key, AgreementCommentBody(body="One"), actor=commenter)
    add_comment(*key, AgreementCommentBody(body="Two"), actor=suspended)
    add_comment(*key, AgreementCommentBody(body="Three"), actor=outsider)
    add_comment(*key, AgreementCommentBody(body="From CI"), actor=BO)  # an API key: no user
    approve_agreement(*key, "Acme", actor=approver)

    found = participant_user_ids(env["q"], env["a"], agreement["id"])
    assert set(found) == {author.user_id, commenter.user_id, approver.user_id}
    assert found == sorted(found) and bystander.user_id not in found
    assert participant_user_ids(env["q"], env["b"], agreement["id"]) == []
    assert participant_user_ids(env["q"], env["a"], "not-an-id") == []
