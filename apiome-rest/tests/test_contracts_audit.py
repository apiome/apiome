"""The Contracts audit helper — SCT-1.4 (#7377).

Audit rows carry the actor, the contract id and the run id, and never a payload: the detail is a
closed set of keys holding short values, and anything else is refused before a row is written.
"""

from __future__ import annotations

from typing import Any, Dict, List

import pytest

from app.contracts_audit import (
    AUDIT_ACTIONS,
    DETAIL_KEYS,
    MAX_DETAIL_TEXT,
    build_contract_audit_detail,
    contract_audit_target,
    record_contract_audit,
)

USER = "11111111-1111-4111-8111-111111111111"
CONTRACT = "22222222-2222-4222-8222-222222222222"
RUN = "33333333-3333-4333-8333-333333333333"


class _Db:
    """Records ``write_access_audit`` calls; optionally fails them."""

    def __init__(self, fail: bool = False) -> None:
        self.rows: List[Dict[str, Any]] = []
        self.fail = fail

    def write_access_audit(self, **row: Any) -> None:
        if self.fail:
            raise RuntimeError("database down")
        self.rows.append(row)


def _person() -> Dict[str, Any]:
    return {"tenant_id": "tenant-acme", "user_id": USER, "user_email": "dev@example.com", "auth_method": "jwt"}


def _ci_key() -> Dict[str, Any]:
    return {"tenant_id": "tenant-acme", "user_id": USER, "auth_method": "api_key", "scopes": ["contracts:write"]}


def test_the_vocabulary_is_the_issue_s() -> None:
    assert AUDIT_ACTIONS == (
        "contracts.contract.create",
        "contracts.contract.update",
        "contracts.contract.delete",
        "contracts.run.create",
        "contracts.settings.update",
        "contracts.agent.refused",
    )


def test_a_run_row_carries_actor_contract_and_run_ids() -> None:
    db = _Db()
    written = record_contract_audit(
        db,
        _ci_key(),
        "contracts.run.create",
        contract_id=CONTRACT,
        run_id=RUN,
        detail={"slug": "orders-api", "trigger": "cli", "version": "1.4.0", "revision_id": "rev-7"},
    )
    assert written is True
    (row,) = db.rows
    assert row["tenant_id"] == "tenant-acme"
    assert row["action"] == "contracts.run.create"
    assert row["actor_id"] == USER
    assert row["source"] == "api_key"
    assert row["target"] == f"contract/{CONTRACT}/run/{RUN}"
    assert row["detail"] == {
        "contract_id": CONTRACT,
        "run_id": RUN,
        "slug": "orders-api",
        "trigger": "cli",
        "version": "1.4.0",
        "revision_id": "rev-7",
    }


def test_a_contract_row_from_the_page() -> None:
    db = _Db()
    record_contract_audit(
        db,
        _person(),
        "contracts.contract.update",
        contract_id=CONTRACT,
        detail={"change": "cases", "fields": ["enabled", "name"], "case_count": 4},
    )
    (row,) = db.rows
    assert row["source"] == "web"
    assert row["actor_label"] == "dev@example.com"
    assert row["target"] == f"contract/{CONTRACT}"
    assert row["detail"]["fields"] == ["enabled", "name"]
    assert "run_id" not in row["detail"]


def test_a_settings_row_names_the_workspace() -> None:
    db = _Db()
    record_contract_audit(db, _person(), "contracts.settings.update", detail={"fields": ["default_profile"]})
    (row,) = db.rows
    assert row["target"] == "contracts/settings"
    assert row["detail"] == {"fields": ["default_profile"]}


def test_an_unattributable_actor_is_stored_as_none() -> None:
    db = _Db()
    auth = {"tenant_id": "tenant-acme", "user_id": "not-a-uuid", "auth_method": "api_key"}
    record_contract_audit(db, auth, "contracts.contract.delete", contract_id=CONTRACT, detail={"reason": "retired"})
    assert db.rows[0]["actor_id"] is None


@pytest.mark.parametrize(
    "detail",
    [
        {"body": "{\"card\": \"4111\"}"},  # not an allowed key
        {"request": {"method": "GET"}},  # not an allowed key
        {"exchange": "…"},  # not an allowed key
        {"contract_id": CONTRACT},  # ids go in their own arguments
        {"reason": "x" * (MAX_DETAIL_TEXT + 1)},  # too long to be anything but content
        {"fields": [{"name": "a"}]},  # a list of objects
        {"fields": ["f"] * 51},  # too many items
        {"counts": {"pass": "3"}},  # counts are ints
        {"counts": {"pass": True}},  # not a bool either
        {"version": b"1.0"},  # bytes
        {"verdict": {"nested": {"deep": 1}}},  # a nested object
    ],
)
def test_a_detail_that_could_hold_a_payload_is_refused(detail: Dict[str, Any]) -> None:
    db = _Db()
    with pytest.raises(ValueError):
        record_contract_audit(db, _person(), "contracts.contract.update", contract_id=CONTRACT, detail=detail)
    assert db.rows == []


@pytest.mark.parametrize(
    ("action", "kwargs"),
    [
        ("contracts.contract.creat", {"contract_id": CONTRACT}),  # unknown action
        ("pacts.pacticipant.create", {"contract_id": CONTRACT}),  # the other area's action
        ("contracts.contract.create", {}),  # no contract id
        ("contracts.run.create", {"contract_id": CONTRACT}),  # no run id
        ("contracts.contract.update", {"contract_id": CONTRACT, "run_id": RUN}),  # a run on a contract row
        ("contracts.settings.update", {"contract_id": CONTRACT}),  # settings are the workspace's
        ("contracts.agent.refused", {"contract_id": CONTRACT}),  # so is an agent refusal
    ],
)
def test_a_malformed_call_is_a_programming_error(action: str, kwargs: Dict[str, Any]) -> None:
    db = _Db()
    with pytest.raises(ValueError):
        record_contract_audit(db, _person(), action, **kwargs)
    assert db.rows == []


def test_no_tenant_writes_nothing() -> None:
    db = _Db()
    auth = {"user_id": USER, "auth_method": "jwt"}
    assert record_contract_audit(db, auth, "contracts.contract.create", contract_id=CONTRACT) is False
    assert db.rows == []


def test_a_failed_insert_never_fails_the_change() -> None:
    assert record_contract_audit(_Db(fail=True), _person(), "contracts.contract.create", contract_id=CONTRACT) is False


def test_every_allowed_key_takes_a_short_value() -> None:
    detail = {key: "v" for key in DETAIL_KEYS}
    assert build_contract_audit_detail(contract_id=CONTRACT, detail=detail) == {"contract_id": CONTRACT, **detail}
    assert build_contract_audit_detail(detail={"counts": {"pass": 3, "fail": 1}}) == {"counts": {"pass": 3, "fail": 1}}


def test_targets() -> None:
    assert contract_audit_target("contracts.contract.create", CONTRACT) == f"contract/{CONTRACT}"
    assert contract_audit_target("contracts.run.create", CONTRACT, RUN) == f"contract/{CONTRACT}/run/{RUN}"
    assert contract_audit_target("contracts.settings.update") == "contracts/settings"
    assert contract_audit_target("contracts.agent.refused") == "contracts/agent"
