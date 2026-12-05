"""Agreement expiration and renewal against a live Postgres — CAG-2.3 (#6983).

What only the real schema (apiome-db V488) and the real SQL prove:

* settings default to manual / 90-60-30-7 / 30 days, and ``auto`` needs dates and room for the window;
* the engine schedules an auto-renewal at the decision deadline, once, with a 14-day opt-out window,
  then applies it — the next version, identical terms, the next period — or a party opts out and the
  agreement expires on its end date;
* expiry disables the data sharing and ends the active consent grants;
* a manual renewal creates a successor draft with the data sharing copied, and the successor's
  activation completes the renewal; deleting the draft deletes the pending renewal;
* notices follow each agreement's lead times and stop once a renewal is scheduled;
* nothing crosses a tenant.

Runs inside one always-rolled-back transaction. Skipped when no database is reachable or V488 is not
applied.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any, Dict, Iterator, List, Tuple

import pytest

from app.agreement_consent_model import ConsentGrantBody
from app.agreement_consent_store import list_consent_grants, record_consent
from app.agreement_data_sharing_model import DataSharingBody
from app.agreement_data_sharing_store import read_data_sharing, read_data_sharing_spec, save_data_sharing
from app.agreement_lifecycle_store import claim_renewal_notices, expire_due
from app.agreement_model import AgreementContent
from app.agreement_negotiation_store import approve_agreement
from app.agreement_renewal_model import RenewalConfigBody, RenewalOptOutBody, RenewalRequestBody
from app.agreement_renewal_store import (
    CODE_AGREEMENT_ENDED,
    CODE_ALREADY_OPTED_OUT,
    CODE_NOT_AUTO_RENEWING,
    CODE_NOT_RENEWABLE,
    CODE_PARTY_CANNOT_OPT_OUT,
    CODE_RENEWAL_IN_PROGRESS,
    CODE_RENEWAL_NEEDS_DATES,
    CODE_WINDOW_TOO_SHORT,
    AgreementRenewalError,
    apply_due_renewals,
    list_renewals,
    opt_out_renewal,
    read_renewal,
    request_renewal,
    schedule_auto_renewals,
    set_renewal_config,
)
from app.agreement_signing_model import AgreementSignBody
from app.agreement_signing_store import read_signatures, sign_agreement
from app.agreement_store import (
    AgreementConflictError,
    AgreementNotFoundError,
    create_agreement,
    delete_agreement,
    list_events,
    read_agreement,
    transition_agreement,
)
from app.consumer_contract_store import ConsumerActor
from tests import test_usage_index_db as index_db
from tests.test_agreement_data_sharing_store_db import CUSTOMER, _class_schema, _query

tx = index_db.tx

pytestmark = pytest.mark.requires_db

ADA = ConsumerActor(user_id=None, label="ada@example.com")
START = date(2026, 7, 1)
END = date(2027, 6, 30)
DEADLINE = END - timedelta(days=30)


@pytest.fixture
def env(tx: Tuple[Any, Any]) -> Iterator[Dict[str, Any]]:
    """Two tenants on one rolled-back transaction; tenant a has a captured class."""
    db, cursor = tx
    cursor.execute("SELECT to_regclass('apiome.agreement_renewal') AS t")
    if not cursor.fetchone()["t"]:
        pytest.skip("V488 not applied")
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
    }


def _content(**overrides: Any) -> AgreementContent:
    body: Dict[str, Any] = {
        "title": "Orders API SLA",
        "parties": [
            {"name": "Acme", "role": "provider"},
            {"name": "Globex", "role": "consumer"},
            {"name": "Auditor", "role": "observer"},
        ],
        "terms": [
            {
                "type": "uptime",
                "metric": "uptime_percent",
                "target": 99.9,
                "window": "monthly",
                "breach_consequence": {"type": "notification"},
            }
        ],
        "effective_start": START.isoformat(),
        "effective_end": END.isoformat(),
        "legal_text": "Both parties agree.",
    }
    body.update(overrides)
    return AgreementContent.model_validate(body)


def _sign_all(env: Dict[str, Any], agreement_id: str, tenant: str = "a") -> None:
    """Submit, approve and sign an agreement as both parties, which activates it."""
    version = read_agreement(env["q"], env[tenant], agreement_id)["version"]
    transition_agreement(env["db"], env[tenant], agreement_id, "submit", actor=ADA)
    for party in ("Acme", "Globex"):
        approve_agreement(env["db"], env[tenant], agreement_id, party, actor=ADA)
    for party in ("Acme", "Globex"):
        block = AgreementSignBody.model_validate(
            {"party": party, "version": version, "signer_name": "Ada Lovelace", "acknowledged": True}
        )
        sign_agreement(env["db"], env[tenant], agreement_id, block, actor=ADA, ip_address=None)


def _active(env: Dict[str, Any], tenant: str = "a", share: bool = False, **overrides: Any) -> Dict[str, Any]:
    """An active agreement (optionally sharing the Customer class)."""
    agreement = create_agreement(env["db"], env[tenant], _content(**overrides), actor=ADA)
    if share:
        body = DataSharingBody.model_validate(
            {"elements": [{"class_schema_id": env["customer"], "included_properties": ["id"], "access_level": "read"}]}
        )
        save_data_sharing(env["db"], env[tenant], agreement["id"], body, actor=ADA, define=True)
    _sign_all(env, agreement["id"], tenant)
    active = read_agreement(env["q"], env[tenant], agreement["id"])
    assert active["status"] == "active"
    return active


def _auto(env: Dict[str, Any], agreement: Dict[str, Any], today: date = START, **fields: Any) -> Dict[str, Any]:
    body = RenewalConfigBody.model_validate({"mode": "auto", **fields})
    return set_renewal_config(env["db"], env["a"], agreement["id"], body, actor=ADA, today=today)


def _mine(rows: List[Dict[str, Any]], agreement: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The engine's rows for this test's agreement (the engine crosses tenants)."""
    return [row for row in rows if row["id"] == agreement["id"]]


def _events(env: Dict[str, Any], agreement: Dict[str, Any], action: str) -> List[Dict[str, Any]]:
    """An agreement's events of one action (one transaction ties their times, so order is not kept)."""
    return [row for row in list_events(env["q"], env["a"], agreement["id"], limit=50) if row["action"] == action]


def _opt_out(env: Dict[str, Any], agreement: Dict[str, Any], party: str = "Globex", today: date = START) -> Any:
    body = RenewalOptOutBody(party=party, reason="Moving to v2.")
    return opt_out_renewal(env["db"], env["a"], agreement["id"], body, actor=ADA, today=today)


# ------------------------------------------------------------------------------------ settings


def test_settings_default_until_saved(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    state = read_renewal(env["q"], env["a"], agreement["id"], today=START)
    assert (state["mode"], state["notice_days"], state["decision_days"], state["custom"]) == (
        "manual",
        [90, 60, 30, 7],
        30,
        False,
    )
    assert state["decision_deadline"] == DEADLINE
    assert state["next_period"] == {"start": date(2027, 7, 1), "end": date(2028, 6, 30)}
    assert state["opt_out_parties"] == ["Acme", "Globex"]
    assert state["can_renew"] and not state["can_opt_out"] and state["can_configure"]

    saved = _auto(env, agreement, notice_days=[45, 10], decision_days=21)
    assert (saved["mode"], saved["notice_days"], saved["decision_days"], saved["custom"]) == (
        "auto",
        [45, 10],
        21,
        True,
    )
    assert saved["updated_by"] == "ada@example.com" and saved["can_opt_out"]
    with pytest.raises(AgreementNotFoundError):
        read_renewal(env["q"], env["b"], agreement["id"])


def test_auto_needs_both_dates_and_room_for_the_window(env: Dict[str, Any]) -> None:
    undated = _active(env, effective_start=None)
    with pytest.raises(AgreementConflictError) as caught:
        _auto(env, undated)
    assert caught.value.code == CODE_RENEWAL_NEEDS_DATES

    agreement = _active(env)
    with pytest.raises(AgreementConflictError) as caught:
        _auto(env, agreement, today=END - timedelta(days=13))
    assert caught.value.code == CODE_WINDOW_TOO_SHORT
    assert _auto(env, agreement, today=END - timedelta(days=14))["mode"] == "auto"


def test_an_ended_agreement_s_settings_are_frozen(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    transition_agreement(env["db"], env["a"], agreement["id"], "terminate", actor=ADA)
    with pytest.raises(AgreementConflictError) as caught:
        _auto(env, agreement)
    assert caught.value.code == CODE_AGREEMENT_ENDED
    state = read_renewal(env["q"], env["a"], agreement["id"], today=START)
    assert not state["can_configure"] and not state["can_renew"]


# -------------------------------------------------------------------------------- auto-renewal


def test_an_auto_renewal_is_scheduled_at_the_deadline_once(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    _auto(env, agreement)
    assert _mine(schedule_auto_renewals(env["db"], today=DEADLINE - timedelta(days=1), limit=500), agreement) == []
    (row,) = _mine(schedule_auto_renewals(env["db"], today=DEADLINE, limit=500), agreement)
    assert row["opt_out_until"] == DEADLINE + timedelta(days=14)
    assert (row["new_effective_start"], row["new_effective_end"]) == (date(2027, 7, 1), date(2028, 6, 30))
    assert _mine(schedule_auto_renewals(env["db"], today=DEADLINE, limit=500), agreement) == []

    state = read_renewal(env["q"], env["a"], agreement["id"], today=DEADLINE)
    assert state["current"]["status"] == "scheduled" and state["current"]["requested_by"] == "Lifecycle engine"
    assert state["can_opt_out"] and not state["can_renew"]
    # While scheduled, no renewal notice: the scheduling email told the story.
    notices = claim_renewal_notices(env["db"], today=END - timedelta(days=7), limit=500)
    assert _mine(notices, agreement) == []


def test_an_auto_renewal_is_applied_after_the_window(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    _auto(env, agreement)
    (scheduled,) = _mine(schedule_auto_renewals(env["db"], today=DEADLINE, limit=500), agreement)
    until = scheduled["opt_out_until"]
    assert _mine(apply_due_renewals(env["db"], today=until, limit=500), agreement) == []

    (applied,) = _mine(apply_due_renewals(env["db"], today=until + timedelta(days=1), limit=500), agreement)
    assert applied["outcome"] == "renewed" and applied["version"] == agreement["version"] + 1
    renewed = read_agreement(env["q"], env["a"], agreement["id"])
    assert renewed["status"] == "active"
    assert (renewed["effective_start"], renewed["effective_end"]) == (date(2027, 7, 1), date(2028, 6, 30))
    assert renewed["terms"] == agreement["terms"] and renewed["legal_text"] == agreement["legal_text"]
    (event,) = _events(env, agreement, "renew")
    assert event["actor"] == "Lifecycle engine" and event["version"] == renewed["version"]
    (history,) = list_renewals(env["q"], env["a"], agreement["id"], limit=10)
    assert (history["status"], history["new_version"], history["previous_end"]) == ("renewed", renewed["version"], END)
    # The signing state stays the signed version's: the renewal is not signed again.
    signing = read_signatures(env["q"], env["a"], agreement["id"])
    assert signing["version"] == agreement["version"] and signing["complete"]
    # It does not expire on the old end date, and the new period is scheduled next year.
    assert _mine(expire_due(env["db"], today=END + timedelta(days=1), limit=500), agreement) == []
    nxt = date(2028, 6, 30) - timedelta(days=30)
    assert len(_mine(schedule_auto_renewals(env["db"], today=nxt, limit=500), agreement)) == 1


def test_a_party_opts_out_in_the_window_and_the_agreement_ends(env: Dict[str, Any]) -> None:
    agreement = _active(env, share=True)
    _auto(env, agreement)
    schedule_auto_renewals(env["db"], today=DEADLINE, limit=500)
    with pytest.raises(AgreementRenewalError) as caught:
        _opt_out(env, agreement, party="Auditor", today=DEADLINE)
    assert caught.value.code == CODE_PARTY_CANNOT_OPT_OUT and caught.value.details["parties"] == ["Acme", "Globex"]

    result = _opt_out(env, agreement, party="globex", today=DEADLINE + timedelta(days=14))
    assert result["renewal"]["status"] == "opted_out" and result["renewal"]["opted_out_party"] == "Globex"
    assert result["state"]["decided"]["status"] == "opted_out" and not result["state"]["can_opt_out"]
    (event,) = _events(env, agreement, "opt_out")
    assert (event["party"], event["reason"]) == ("Globex", "Moving to v2.")
    with pytest.raises(AgreementConflictError) as caught:
        _opt_out(env, agreement, today=DEADLINE + timedelta(days=14))
    assert caught.value.code == CODE_ALREADY_OPTED_OUT
    # Nothing is applied or re-scheduled; the agreement expires after its end date.
    assert _mine(apply_due_renewals(env["db"], today=END, limit=500), agreement) == []
    assert _mine(schedule_auto_renewals(env["db"], today=END, limit=500), agreement) == []
    assert len(_mine(expire_due(env["db"], today=END + timedelta(days=1), limit=500), agreement)) == 1


def test_an_opt_out_ahead_of_time_stops_the_schedule(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    with pytest.raises(AgreementConflictError) as caught:
        _opt_out(env, agreement)
    assert caught.value.code == CODE_NOT_AUTO_RENEWING  # still manual
    _auto(env, agreement)
    assert _opt_out(env, agreement)["renewal"]["renewal_type"] == "auto"
    assert _mine(schedule_auto_renewals(env["db"], today=DEADLINE, limit=500), agreement) == []


def test_switching_to_manual_cancels_a_scheduled_renewal(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    _auto(env, agreement)
    schedule_auto_renewals(env["db"], today=DEADLINE, limit=500)
    body = RenewalConfigBody(mode="manual")
    state = set_renewal_config(env["db"], env["a"], agreement["id"], body, actor=ADA, today=DEADLINE)
    assert state["current"] is None and state["can_renew"]
    (history,) = list_renewals(env["q"], env["a"], agreement["id"], limit=10)
    assert history["status"] == "cancelled" and history["reason"] == "Renewal was set to manual."


def test_a_terminated_agreement_s_scheduled_renewal_is_cancelled(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    _auto(env, agreement)
    schedule_auto_renewals(env["db"], today=DEADLINE, limit=500)
    transition_agreement(env["db"], env["a"], agreement["id"], "terminate", actor=ADA)
    (row,) = _mine(apply_due_renewals(env["db"], today=DEADLINE, limit=500), agreement)
    assert row["outcome"] == "cancelled"
    assert read_agreement(env["q"], env["a"], agreement["id"])["effective_end"] == END


# ------------------------------------------------------------------------------- expiry effects


def test_expiry_disables_the_data_sharing_and_ends_consent(env: Dict[str, Any]) -> None:
    agreement = _active(env, share=True)
    assert read_data_sharing(env["q"], env["a"], agreement["id"])["enabled"] is True
    grant = ConsentGrantBody.model_validate(
        {
            "class_schema_id": env["customer"],
            "granting_party": "Northwind",
            "granting_party_kind": "organization",
            "collection_method": "explicit_opt_in",
        }
    )
    record_consent(env["db"], env["a"], agreement["id"], grant, actor=ADA)

    (expired,) = _mine(expire_due(env["db"], today=END + timedelta(days=1), limit=500), agreement)
    assert expired["consent_ended"] == 1
    sharing = read_data_sharing(env["q"], env["a"], agreement["id"])
    assert (sharing["enabled"], sharing["disabled_reason"]) == (False, "expired")
    assert len(sharing["elements"]) == 1  # the definition is kept for the record
    spec = read_data_sharing_spec(env["q"], env["a"], agreement["id"])
    assert (spec["enabled"], spec["disabled_reason"]) == (False, "expired")
    (ended,) = list_consent_grants(env["q"], env["a"], agreement["id"], limit=10)
    assert ended["status"] == "expired" and "data sharing ended" in ended["ended_reason"]


# -------------------------------------------------------------------------------- manual renewal


def test_a_manual_renewal_drafts_a_successor_that_completes_it(env: Dict[str, Any]) -> None:
    agreement = _active(env, share=True)
    started = request_renewal(env["db"], env["a"], agreement["id"], RenewalRequestBody(reason="New year"), actor=ADA)
    successor = started["agreement"]
    assert successor["status"] == "draft" and successor["id"] != agreement["id"]
    assert (successor["effective_start"], successor["effective_end"]) == (date(2027, 7, 1), date(2028, 6, 30))
    assert [term["id"] for term in successor["terms"]] == [term["id"] for term in agreement["terms"]]
    assert successor["legal_text"] == "Both parties agree."
    copied = read_data_sharing(env["q"], env["a"], successor["id"])["elements"]
    assert [element["class_schema_id"] for element in copied] == [env["customer"]]
    assert started["renewal"]["status"] == "pending" and started["renewal"]["new_agreement_id"] == successor["id"]
    (created,) = _events(env, successor, "create")
    assert created["reason"] == f"Renewal of Orders API SLA (version {agreement['version']}). New year"

    with pytest.raises(AgreementConflictError) as caught:
        request_renewal(env["db"], env["a"], agreement["id"], RenewalRequestBody(), actor=ADA)
    assert caught.value.code == CODE_RENEWAL_IN_PROGRESS

    # Both sides see the renewal; the successor knows where it came from.
    assert [row["id"] for row in list_renewals(env["q"], env["a"], successor["id"], limit=10)] == [
        started["renewal"]["id"]
    ]
    assert read_renewal(env["q"], env["a"], successor["id"])["renewed_from"]["agreement_id"] == agreement["id"]

    _sign_all(env, successor["id"])
    (done,) = list_renewals(env["q"], env["a"], agreement["id"], limit=10)
    assert done["status"] == "renewed" and done["new_agreement_status"] == "active" and done["renewed_at"]
    # A renewal done for this end date silences the old agreement's notices and auto-scheduling.
    assert _mine(claim_renewal_notices(env["db"], today=END - timedelta(days=7), limit=500), agreement) == []


def test_deleting_the_successor_draft_drops_the_pending_renewal(env: Dict[str, Any]) -> None:
    agreement = _active(env)
    started = request_renewal(env["db"], env["a"], agreement["id"], RenewalRequestBody(), actor=ADA)
    delete_agreement(env["db"], env["a"], started["agreement"]["id"])
    assert list_renewals(env["q"], env["a"], agreement["id"], limit=10) == []
    assert read_renewal(env["q"], env["a"], agreement["id"])["can_renew"]


def test_only_an_agreement_in_effect_or_expired_renews(env: Dict[str, Any]) -> None:
    draft = create_agreement(env["db"], env["a"], _content(), actor=ADA)
    with pytest.raises(AgreementConflictError) as caught:
        request_renewal(env["db"], env["a"], draft["id"], RenewalRequestBody(), actor=ADA)
    assert caught.value.code == CODE_NOT_RENEWABLE
    expired = _active(env)
    expire_due(env["db"], today=END + timedelta(days=1), limit=500)
    started = request_renewal(env["db"], env["a"], expired["id"], RenewalRequestBody(), actor=ADA)
    assert started["agreement"]["effective_start"] == date(2027, 7, 1)
    with pytest.raises(AgreementNotFoundError):
        request_renewal(env["db"], env["b"], expired["id"], RenewalRequestBody(), actor=ADA)


# -------------------------------------------------------------------------------------- notices


def test_notices_follow_the_agreement_s_lead_times(env: Dict[str, Any]) -> None:
    default = _active(env)
    custom = _active(env)
    set_renewal_config(
        env["db"],
        env["a"],
        custom["id"],
        RenewalConfigBody(mode="manual", notice_days=[45, 3], decision_days=10),
        actor=ADA,
        today=START,
    )

    def claimed(today: date, agreement: Dict[str, Any]) -> List[Tuple[int, str]]:
        rows = _mine(claim_renewal_notices(env["db"], today=today, limit=500), agreement)
        return [(row["days_before"], row["mode"]) for row in rows]

    assert claimed(END - timedelta(days=45), custom) == [(45, "manual")]
    assert claimed(END - timedelta(days=30), custom) == []  # 30 is not one of its lead times
    assert claimed(END - timedelta(days=7), default) == [(7, "manual")]  # the new 7-day default
    assert claimed(END - timedelta(days=3), custom) == [(3, "manual")]
