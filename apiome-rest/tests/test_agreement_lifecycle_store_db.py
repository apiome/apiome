"""The agreement lifecycle against a live Postgres — CAG-1.6 (#6980).

What only the real schema (apiome-db V485) and the real SQL prove:

* a breach is reported against a clause of an agreement in effect, makes it violated at once, and
  resolving the last open breach makes it active again — each move logged as an event;
* the engine expires agreements whose end date has passed, flags and clears violations nothing else
  did, and claims each 90 / 60 / 30 / 7 day renewal notice once per end date;
* the list's views, the dashboard counts, the compliance score and the health badge;
* a resolved breach and a sent notice never change, and nothing crosses a tenant.

Runs inside one always-rolled-back transaction. Skipped when no database is reachable or V485 is not
applied.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Optional, Tuple

import psycopg2
import pytest

from app.agreement_lifecycle_model import AgreementBreachBody
from app.agreement_lifecycle_store import (
    CODE_BREACH_ALREADY_RESOLVED,
    CODE_BREACH_NOT_FOUND,
    CODE_NOT_IN_EFFECT,
    CODE_OCCURRED_IN_FUTURE,
    ENGINE_ACTOR,
    claim_renewal_notices,
    dashboard_summary,
    expire_due,
    list_breaches,
    reconcile_due,
    report_breach,
    resolve_breach,
)
from app.agreement_model import AgreementContent
from app.agreement_negotiation_store import CODE_UNKNOWN_TERM, AgreementNegotiationError, approve_agreement
from app.agreement_signing_model import AgreementSignBody
from app.agreement_signing_store import sign_agreement
from app.agreement_store import (
    AgreementConflictError,
    AgreementNotFoundError,
    create_agreement,
    list_agreements,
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
TODAY = date(2026, 12, 4)


def _term(kind: str, metric: str, target: Any, title: str) -> Dict[str, Any]:
    return {
        "type": kind,
        "metric": metric,
        "target": target,
        "window": "monthly",
        "title": title,
        "breach_consequence": {"type": "notification"},
    }


TERMS = [
    _term("uptime", "uptime_percent", 99.9, "Uptime Guarantee"),
    _term("latency", "p95", 200, "Response Latency"),
    _term("error_rate", "error_percent", 0.1, ""),
]


def _content(**overrides: Any) -> AgreementContent:
    body: Dict[str, Any] = {
        "title": "Orders API SLA",
        "parties": [{"name": "Acme", "role": "provider"}, {"name": "Globex", "role": "consumer"}],
        "terms": [dict(term) for term in TERMS],
        "effective_start": "2026-01-01",
        "effective_end": "2027-12-31",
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
    cursor.execute("SELECT to_regclass('apiome.agreement_breach') AS t")
    if not cursor.fetchone()["t"]:
        pytest.skip("V485 not applied")
    yield {
        "db": db,
        "cursor": cursor,
        "q": _query(cursor),
        "a": index_db._tenant(cursor)["tenant"],
        "b": index_db._tenant(cursor)["tenant"],
    }


def _draft(env: Dict[str, Any], tenant: str = "a", **overrides: Any) -> Dict[str, Any]:
    return create_agreement(env["db"], env[tenant], _content(**overrides), actor=ADA)


def _active(env: Dict[str, Any], tenant: str = "a", **overrides: Any) -> Dict[str, Any]:
    """An agreement approved and signed by both parties, so it is active."""
    agreement = _draft(env, tenant, **overrides)
    transition_agreement(env["db"], env[tenant], agreement["id"], "submit", actor=ADA)
    for party in ("Acme", "Globex"):
        approve_agreement(env["db"], env[tenant], agreement["id"], party, actor=ADA)
    for party in ("Acme", "Globex"):
        block = AgreementSignBody.model_validate(
            {"party": party, "version": 1, "signer_name": "Ada Lovelace", "acknowledged": True}
        )
        sign_agreement(env["db"], env[tenant], agreement["id"], block, actor=ADA, ip_address=None)
    active = read_agreement(env["q"], env[tenant], agreement["id"])
    assert active["status"] == "active"
    return active


def _breach(term_id: str = "term-1", **fields: Any) -> AgreementBreachBody:
    return AgreementBreachBody.model_validate({"term_id": term_id, **fields})


def _report(env: Dict[str, Any], agreement_id: str, term_id: str = "term-1", **fields: Any) -> Dict[str, Any]:
    actor = fields.pop("actor", ADA)
    return report_breach(env["db"], env["a"], agreement_id, _breach(term_id, **fields), actor=actor)


def _events(env: Dict[str, Any], agreement_id: str, action: str) -> List[Dict[str, Any]]:
    """The agreement's events of one action."""
    return [e for e in list_events(env["q"], env["a"], agreement_id, limit=50) if e["action"] == action]


def _moves(env: Dict[str, Any], agreement_id: str) -> List[Tuple[Any, ...]]:
    """The agreement's lifecycle moves as (action, from, to, actor), sorted.

    Every event of a test shares the transaction's timestamp, so their order is not the order they
    happened in; the tests compare them as a sorted list.
    """
    return sorted(
        (event["action"], event["from_status"], event["to_status"], event["actor"])
        for event in list_events(env["q"], env["a"], agreement_id, limit=50)
        if event["action"] in ("expire", "violate", "restore")
    )


def _ids(rows: List[Dict[str, Any]]) -> set:
    return {row["id"] for row in rows}


# ------------------------------------------------------------------------------------- breaches


def test_a_new_active_agreement_is_compliant(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    assert (agreement["open_breaches"], agreement["compliance_score"]) == (0, 100)
    assert list_breaches(env["q"], env["a"], agreement["id"], limit=10) == []
    draft = _draft(env)
    assert (draft["open_breaches"], draft["compliance_score"], draft["health"]) == (0, None, None)


def test_a_reported_breach_violates_the_agreement_at_once(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    happened = datetime(2026, 12, 3, 8, 30, tzinfo=timezone.utc)
    result = _report(env, agreement["id"], observed=97.5, note="Outage of 5h 40m.", occurred_at=happened)

    breach = result["breach"]
    assert (breach["term_id"], breach["observed"], breach["note"]) == ("term-1", 97.5, "Outage of 5h 40m.")
    assert breach["occurred_at"] == happened and breach["reported_by"] == "ada@example.com"
    assert breach["open"] is True and breach["resolved_at"] is None and breach["resolution"] is None

    assert result["moved"] == "violate"
    after = result["agreement"]
    assert (after["status"], after["open_breaches"], after["compliance_score"], after["health"]) == (
        "violated",
        1,
        66,
        "violated",
    )
    assert _moves(env, agreement["id"]) == [("violate", "active", "violated", "ada@example.com")]
    (event,) = _events(env, agreement["id"], "violate")
    assert event["reason"] == "Breach of Uptime Guarantee reported." and event["version"] == 1


def test_more_breaches_lower_the_score_and_move_nothing_again(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    _report(env, agreement["id"], "term-1")
    again = _report(env, agreement["id"], "term-1")
    assert again["moved"] is None and again["agreement"]["compliance_score"] == 66
    assert again["agreement"]["open_breaches"] == 2  # two breaches of one clause: one clause out of three
    third = _report(env, agreement["id"], "term-3", actor=BO)
    assert third["agreement"]["compliance_score"] == 33 and third["agreement"]["open_breaches"] == 3
    assert len(_moves(env, agreement["id"])) == 1


def test_a_breach_needs_a_clause_of_an_agreement_in_effect(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    with pytest.raises(AgreementNegotiationError) as unknown:
        _report(env, agreement["id"], "term-9")
    assert unknown.value.code == CODE_UNKNOWN_TERM
    with pytest.raises(AgreementNegotiationError) as future:
        _report(env, agreement["id"], occurred_at=datetime.now(timezone.utc) + timedelta(days=1))
    assert future.value.code == CODE_OCCURRED_IN_FUTURE

    draft = _draft(env)
    with pytest.raises(AgreementConflictError) as not_yet:
        _report(env, draft["id"])
    assert not_yet.value.code == CODE_NOT_IN_EFFECT and not_yet.value.status == "draft"
    with pytest.raises(AgreementNotFoundError):
        _report(env, "00000000-0000-4000-8000-00000000dead")
    with pytest.raises(AgreementNotFoundError):
        _report(env, "not-an-id")
    assert list_breaches(env["q"], env["a"], agreement["id"], limit=10) == []


def test_resolving_the_last_open_breach_restores_the_agreement(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    first = _report(env, agreement["id"], "term-1")["breach"]
    second = _report(env, agreement["id"], "term-2")["breach"]

    one = resolve_breach(env["db"], env["a"], agreement["id"], first["id"], actor=BO, note="Credit issued.")
    assert one["moved"] is None and one["agreement"]["status"] == "violated"
    assert one["breach"]["open"] is False and one["breach"]["resolved_at"] is not None
    assert (one["breach"]["resolved_by"], one["breach"]["resolution"]) == ("bo@example.com", "Credit issued.")

    two = resolve_breach(env["db"], env["a"], agreement["id"], second["id"], actor=BO)
    assert two["moved"] == "restore" and two["breach"]["resolution"] is None
    after = two["agreement"]
    assert (after["status"], after["open_breaches"], after["compliance_score"], after["health"]) == (
        "active",
        0,
        100,
        "compliant",
    )
    assert _moves(env, agreement["id"]) == [
        ("restore", "violated", "active", "bo@example.com"),
        ("violate", "active", "violated", "ada@example.com"),
    ]


def test_a_breach_is_resolved_once_and_found_only_under_its_agreement(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    other = _active(env)
    breach = _report(env, agreement["id"])["breach"]
    resolve_breach(env["db"], env["a"], agreement["id"], breach["id"], actor=ADA)
    with pytest.raises(AgreementConflictError) as twice:
        resolve_breach(env["db"], env["a"], agreement["id"], breach["id"], actor=ADA)
    assert twice.value.code == CODE_BREACH_ALREADY_RESOLVED

    for agreement_id, breach_id in [
        (other["id"], breach["id"]),
        (agreement["id"], "00000000-0000-4000-8000-00000000dead"),
        (agreement["id"], "nope"),
    ]:
        with pytest.raises(AgreementNotFoundError) as missing:
            resolve_breach(env["db"], env["a"], agreement_id, breach_id, actor=ADA)
        assert missing.value.code == CODE_BREACH_NOT_FOUND


def test_breaches_are_listed_newest_first_by_state_and_in_pages(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    stamps = [datetime(2026, 12, day, tzinfo=timezone.utc) for day in (1, 2, 3)]
    ids = []
    for stamp in stamps:
        breach = _report(env, agreement["id"])["breach"]
        # Reports of one transaction share CURRENT_TIMESTAMP; spread them out for the order.
        env["cursor"].execute("ALTER TABLE apiome.agreement_breach DISABLE TRIGGER trg_agreement_breach_resolve_once")
        env["cursor"].execute(
            "UPDATE apiome.agreement_breach SET reported_at = %s WHERE id = %s::uuid", (stamp, breach["id"])
        )
        env["cursor"].execute("ALTER TABLE apiome.agreement_breach ENABLE TRIGGER trg_agreement_breach_resolve_once")
        ids.append(breach["id"])
    resolve_breach(env["db"], env["a"], agreement["id"], ids[1], actor=ADA)

    everything = list_breaches(env["q"], env["a"], agreement["id"], limit=10)
    assert [row["id"] for row in everything] == ids[::-1]
    assert [row["id"] for row in list_breaches(env["q"], env["a"], agreement["id"], state="open", limit=10)] == [
        ids[2],
        ids[0],
    ]
    assert [row["id"] for row in list_breaches(env["q"], env["a"], agreement["id"], state="resolved", limit=10)] == [
        ids[1]
    ]
    page = list_breaches(env["q"], env["a"], agreement["id"], limit=2)
    rest = list_breaches(env["q"], env["a"], agreement["id"], limit=2, after=(page[-1]["reported_at"], page[-1]["id"]))
    assert [row["id"] for row in page + rest] == ids[::-1]


def test_a_breach_changes_only_by_being_resolved(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    breach = _report(env, agreement["id"], note="Outage.")["breach"]
    cursor = env["cursor"]
    for sql in (
        "UPDATE apiome.agreement_breach SET note = 'Nothing happened.' WHERE id = %s::uuid",
        "UPDATE apiome.agreement_breach SET term_id = 'term-2' WHERE id = %s::uuid",
        "UPDATE apiome.agreement_breach SET resolved_at = CURRENT_TIMESTAMP, note = 'Edited.' WHERE id = %s::uuid",
    ):
        cursor.execute("SAVEPOINT breach_edit")
        with pytest.raises(psycopg2.Error):
            cursor.execute(sql, (breach["id"],))
        cursor.execute("ROLLBACK TO SAVEPOINT breach_edit")

    resolve_breach(env["db"], env["a"], agreement["id"], breach["id"], actor=ADA, note="Fixed.")
    for sql in (
        "UPDATE apiome.agreement_breach SET resolved_at = NULL, resolved_by_label = NULL, resolution = NULL "
        "WHERE id = %s::uuid",
        "UPDATE apiome.agreement_breach SET resolution = 'Rewritten.' WHERE id = %s::uuid",
    ):
        cursor.execute("SAVEPOINT breach_reopen")
        with pytest.raises(psycopg2.Error):
            cursor.execute(sql, (breach["id"],))
        cursor.execute("ROLLBACK TO SAVEPOINT breach_reopen")
    (kept,) = list_breaches(env["q"], env["a"], agreement["id"], limit=10)
    assert (kept["note"], kept["resolution"], kept["open"]) == ("Outage.", "Fixed.", False)


def test_another_tenant_sees_and_touches_nothing(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    breach = _report(env, agreement["id"])["breach"]
    with pytest.raises(AgreementNotFoundError):
        list_breaches(env["q"], env["b"], agreement["id"], limit=10)
    with pytest.raises(AgreementNotFoundError):
        report_breach(env["db"], env["b"], agreement["id"], _breach(), actor=BO)
    with pytest.raises(AgreementNotFoundError):
        resolve_breach(env["db"], env["b"], agreement["id"], breach["id"], actor=BO)
    assert dashboard_summary(env["q"], env["b"], today=TODAY)["total"] == 0
    assert list_agreements(env["q"], env["b"], view="violations", limit=10) == []


# ----------------------------------------------------------------------------------- the engine


def test_the_engine_expires_an_agreement_the_day_after_its_end(env: Dict[str, Any]) -> None:
    ending = _active(env, effective_end="2026-12-04")
    violated = _active(env, effective_end="2026-11-30")
    _report(env, violated["id"])
    open_ended = _active(env, effective_end=None)
    draft = _draft(env, effective_end="2026-06-30")

    # On its last day an agreement is still in effect.
    assert _ids(expire_due(env["db"], today=TODAY, limit=50)) & {ending["id"], open_ended["id"], draft["id"]} == set()
    assert read_agreement(env["q"], env["a"], violated["id"])["status"] == "expired"
    assert ("expire", "violated", "expired", ENGINE_ACTOR.label) in _moves(env, violated["id"])

    expired = expire_due(env["db"], today=TODAY + timedelta(days=1), limit=50)
    assert [(row["id"], row["from_status"]) for row in expired if row["id"] == ending["id"]] == [
        (ending["id"], "active")
    ]
    after = read_agreement(env["q"], env["a"], ending["id"])
    assert (after["status"], after["health"], after["compliance_score"], after["updated_by"]) == (
        "expired",
        None,
        None,
        ENGINE_ACTOR.label,
    )
    (event,) = _events(env, ending["id"], "expire")
    assert event["reason"] == "The agreement ended on 2026-12-04." and event["actor"] == ENGINE_ACTOR.label
    assert read_agreement(env["q"], env["a"], open_ended["id"])["status"] == "active"
    assert read_agreement(env["q"], env["a"], draft["id"])["status"] == "draft"

    # Nothing is expired twice.
    assert ending["id"] not in _ids(expire_due(env["db"], today=TODAY + timedelta(days=9), limit=50))
    assert len(_events(env, ending["id"], "expire")) == 1


def test_expiring_takes_a_bounded_batch_oldest_end_first(env: Dict[str, Any]) -> None:
    late = _active(env, effective_end="2026-11-20")
    early = _active(env, effective_end="2026-11-10")
    first = expire_due(env["db"], today=TODAY, limit=1)
    ours = [row["id"] for row in first if row["id"] in (late["id"], early["id"])]
    # Other rows of the scratch database may come first; ours never come out of order.
    assert ours in ([], [early["id"]])
    assert _ids(expire_due(env["db"], today=TODAY, limit=500)) >= {late["id"]} - _ids(first)
    assert read_agreement(env["q"], env["a"], early["id"])["status"] == "expired"
    assert read_agreement(env["q"], env["a"], late["id"])["status"] == "expired"


def test_the_engine_flags_and_clears_what_nothing_else_did(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    healthy = _active(env)
    # A breach written straight to the table, as later work (strikes, metering) will.
    env["cursor"].execute(
        "INSERT INTO apiome.agreement_breach (tenant_id, agreement_id, term_id) VALUES (%s::uuid, %s::uuid, 'term-2') "
        "RETURNING id::text AS id",
        (env["a"], agreement["id"]),
    )
    breach_id = env["cursor"].fetchone()["id"]
    assert read_agreement(env["q"], env["a"], agreement["id"])["status"] == "active"
    assert read_agreement(env["q"], env["a"], agreement["id"])["health"] == "violated"

    moved = [row for row in reconcile_due(env["db"], limit=50) if row["id"] in (agreement["id"], healthy["id"])]
    assert [(row["id"], row["moved"]) for row in moved] == [(agreement["id"], "violate")]
    assert read_agreement(env["q"], env["a"], agreement["id"])["status"] == "violated"
    assert _moves(env, agreement["id"]) == [("violate", "active", "violated", ENGINE_ACTOR.label)]
    assert _events(env, agreement["id"], "violate")[0]["reason"] == "1 open breach."
    assert agreement["id"] not in _ids(reconcile_due(env["db"], limit=50))

    env["cursor"].execute(
        "UPDATE apiome.agreement_breach SET resolved_at = CURRENT_TIMESTAMP WHERE id = %s::uuid", (breach_id,)
    )
    moved = [row for row in reconcile_due(env["db"], limit=50) if row["id"] == agreement["id"]]
    assert [row["moved"] for row in moved] == ["restore"]
    assert read_agreement(env["q"], env["a"], agreement["id"])["status"] == "active"
    assert _moves(env, agreement["id"]) == [
        ("restore", "violated", "active", ENGINE_ACTOR.label),
        ("violate", "active", "violated", ENGINE_ACTOR.label),
    ]
    assert _events(env, agreement["id"], "restore")[0]["reason"] == "Every breach is resolved."
    assert _moves(env, healthy["id"]) == []


def _claimed(env: Dict[str, Any], today: date, agreement_id: str) -> List[Tuple[int, int]]:
    notices = claim_renewal_notices(env["db"], today=today, limit=500)
    return [(row["days_before"], row["days_left"]) for row in notices if row["id"] == agreement_id]


def test_renewal_notices_go_out_at_90_60_30_and_7_days_once_each(env: Dict[str, Any]) -> None:
    end = date(2027, 6, 30)
    agreement = _active(env, effective_end=end.isoformat())

    assert _claimed(env, end - timedelta(days=91), agreement["id"]) == []
    assert _claimed(env, end - timedelta(days=90), agreement["id"]) == [(90, 90)]
    assert _claimed(env, end - timedelta(days=90), agreement["id"]) == []  # the next hourly pass
    assert _claimed(env, end - timedelta(days=75), agreement["id"]) == []
    assert _claimed(env, end - timedelta(days=60), agreement["id"]) == [(60, 60)]
    assert _claimed(env, end - timedelta(days=45), agreement["id"]) == []
    assert _claimed(env, end - timedelta(days=30), agreement["id"]) == [(30, 30)]
    assert _claimed(env, end - timedelta(days=8), agreement["id"]) == []
    # CAG-2.3 (#6983) added the 7-day notice to the defaults.
    assert _claimed(env, end - timedelta(days=7), agreement["id"]) == [(7, 7)]
    assert _claimed(env, end - timedelta(days=1), agreement["id"]) == []
    assert _claimed(env, end, agreement["id"]) == []
    assert _claimed(env, end + timedelta(days=1), agreement["id"]) == []

    env["cursor"].execute(
        "SELECT days_before FROM apiome.agreement_renewal_notice WHERE agreement_id = %s::uuid ORDER BY 1",
        (agreement["id"],),
    )
    assert [row["days_before"] for row in env["cursor"].fetchall()] == [7, 30, 60, 90]


def test_a_missed_threshold_is_not_sent_late_and_a_claim_names_the_agreement(env: Dict[str, Any]) -> None:
    end = date(2027, 6, 30)
    agreement = _active(env, effective_end=end.isoformat(), title="Billing API SLA")
    # The engine first sees it with 20 days left: only the 30-day notice, counting the days really left.
    notices = claim_renewal_notices(env["db"], today=end - timedelta(days=20), limit=500)
    (mine,) = [row for row in notices if row["id"] == agreement["id"]]
    assert mine == {
        "id": agreement["id"],
        "tenant_id": env["a"],
        "title": "Billing API SLA",
        "effective_end": end,
        "days_before": 30,
        "days_left": 20,
        "mode": "manual",
    }
    assert _claimed(env, end - timedelta(days=19), agreement["id"]) == []


def test_only_agreements_in_effect_with_an_end_date_are_notified(env: Dict[str, Any]) -> None:
    end = date(2027, 6, 30)
    today = end - timedelta(days=30)
    draft = _draft(env, effective_end=end.isoformat())
    open_ended = _active(env, effective_end=None)
    violated = _active(env, effective_end=end.isoformat())
    _report(env, violated["id"])
    expired = _active(env, effective_end="2026-11-30")
    expire_due(env["db"], today=TODAY, limit=500)

    claimed = _ids(claim_renewal_notices(env["db"], today=today, limit=500))
    assert violated["id"] in claimed
    assert claimed & {draft["id"], open_ended["id"], expired["id"]} == set()


def test_a_sent_notice_never_changes(env: Dict[str, Any]) -> None:
    end = date(2027, 6, 30)
    agreement = _active(env, effective_end=end.isoformat())
    assert _claimed(env, end - timedelta(days=90), agreement["id"]) == [(90, 90)]
    env["cursor"].execute("SAVEPOINT notice_edit")
    with pytest.raises(psycopg2.Error):
        env["cursor"].execute(
            "UPDATE apiome.agreement_renewal_notice SET days_before = 30 WHERE agreement_id = %s::uuid",
            (agreement["id"],),
        )
    env["cursor"].execute("ROLLBACK TO SAVEPOINT notice_edit")


# --------------------------------------------------------------------------- views and the counts


def _view(env: Dict[str, Any], view: str, today: Optional[date] = TODAY, **filters: Any) -> set:
    return _ids(list_agreements(env["q"], env["a"], view=view, today=today, limit=50, **filters))


def test_the_views_and_counts_of_the_dashboard(env: Dict[str, Any]) -> None:
    far = _active(env, effective_end="2027-12-31")
    this_month = _active(env, effective_end="2026-12-20")
    last_day = _active(env, effective_end="2026-12-04")
    in_window = _active(env, effective_end="2027-03-04")  # exactly 90 days
    outside = _active(env, effective_end="2027-03-05")  # 91 days
    ended = _active(env, effective_end="2026-12-03")  # yesterday; the engine has not run
    open_ended = _active(env, effective_end=None)
    breached = _active(env, effective_end="2026-12-28")
    _report(env, breached["id"])
    draft = _draft(env, effective_end="2026-12-15")

    everything = {
        row["id"] for row in (far, this_month, last_day, in_window, outside, ended, open_ended, breached, draft)
    }
    assert _view(env, "all") == everything
    assert _view(env, "expiring") == {this_month["id"], last_day["id"], in_window["id"], breached["id"]}
    assert _view(env, "violations") == {breached["id"]}
    # A view combines with the other filters.
    assert _view(env, "expiring", statuses=("active",)) == {this_month["id"], last_day["id"], in_window["id"]}
    assert _view(env, "violations", party="Nobody") == set()

    assert dashboard_summary(env["q"], env["a"], today=TODAY) == {
        "total": 9,
        "active": 7,
        "expiring_this_month": 3,
        "expiring_soon": 4,
        "violations": 1,
        "as_of": TODAY,
    }

    health = {row["id"]: row["health"] for row in list_agreements(env["q"], env["a"], today=TODAY, limit=50)}
    assert health == {
        far["id"]: "compliant",
        outside["id"]: "compliant",
        open_ended["id"]: "compliant",
        this_month["id"]: "warning",
        last_day["id"]: "warning",
        in_window["id"]: "warning",
        ended["id"]: "warning",
        breached["id"]: "violated",
        draft["id"]: None,
    }


def test_an_empty_workspace_counts_zero(env: Dict[str, Any]) -> None:
    summary = dashboard_summary(env["q"], env["a"], today=TODAY)
    assert summary == {
        "total": 0,
        "active": 0,
        "expiring_this_month": 0,
        "expiring_soon": 0,
        "violations": 0,
        "as_of": TODAY,
    }
    assert dashboard_summary(env["q"], env["a"])["as_of"] == datetime.now(timezone.utc).date()


def test_an_agreement_without_clauses_has_no_score(env: Dict[str, Any]) -> None:
    agreement = _active(env, terms=[])
    assert (agreement["compliance_score"], agreement["health"]) == (None, "compliant")
