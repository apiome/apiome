"""Contracts settings without a database — SCT-6.8 (#7410).

* the defaults of a workspace with no row are the documented ones; a row is read as stored;
* saving validates ignore rules the way the engine reads them (reason required, a selector, a date),
  upserts for the caller's tenant and reports which settings changed;
* the routes: reading needs ``contracts:view``, saving ``contracts:delete``; ``can_edit`` follows
  ``contracts:delete``; the save is audited as ``contracts.settings.update`` with the changed names only;
* the workspace's rules are added after a policy's own, numbered on.
"""

from __future__ import annotations

from typing import Any, Dict, Iterator, List, Optional, Tuple
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.consumer_contract_store import ConsumerActor
from app.contract_check_policy import CheckPolicy, parse_ignore_rules
from app.contract_settings_service import (
    ContractSettingsBody,
    SettingsInvalidError,
    read_settings,
    save_settings,
    validate_ignore,
    with_workspace_ignore,
    workspace_defaults,
)
from app.main import app

client = TestClient(app)

TENANT = "11111111-1111-4111-8111-111111111111"
ACTOR = ConsumerActor(user_id="33333333-3333-4333-8333-333333333333", label="ada@example.com")
AUTH = {"tenant_id": TENANT, "user_id": "u-1", "auth_method": "jwt", "user_email": "ada@example.com"}
ROUTES = "app.contract_settings_routes"
URL = "/v1/tenants/acme/contracts/settings"
RULE = {"code": "request.header.undeclared", "reason": "Added by the gateway.", "expires": None}


def _row(**overrides: Any) -> Dict[str, Any]:
    row: Dict[str, Any] = {
        "run_keep_count": 50,
        "run_keep_days": 30,
        "default_profile": "strict",
        "default_mode": "consumer",
        "ignore_rules": [{"code": "request.header.undeclared", "reason": "Added by the gateway."}],
        "agent_run_start": True,
        "gate_policy": "block",
        "updated_at": "2026-12-01T10:00:00+00:00",
    }
    row.update(overrides)
    return row


def _body(**overrides: Any) -> Dict[str, Any]:
    body: Dict[str, Any] = {
        "default_profile": "balanced",
        "default_mode": "provider",
        "run_keep_count": 200,
        "run_keep_days": 180,
        "ignore": [],
        "agent_run_start": False,
        "gate_policy": "warn",
    }
    body.update(overrides)
    return body


class _Cursor:
    """Records statements; ``fetchone`` answers the given row."""

    def __init__(self, row: Dict[str, Any]) -> None:
        self.row = row
        self.statements: List[Tuple[str, Tuple[Any, ...]]] = []

    def execute(self, sql: str, params: Tuple[Any, ...] = ()) -> None:
        self.statements.append((sql, params))

    def fetchone(self) -> Dict[str, Any]:
        return self.row


def _db(before: Optional[Dict[str, Any]], stored: Dict[str, Any]) -> Tuple[MagicMock, _Cursor]:
    cursor = _Cursor(stored)
    db = MagicMock()
    db.execute_query.return_value = [before] if before else []
    db._guarded_tx.side_effect = lambda work: work(cursor)
    return db, cursor


# ----------------------------------------------------------------------------------------- reading


def test_a_workspace_without_a_row_reads_the_defaults() -> None:
    settings = read_settings(lambda *_: [], TENANT)
    assert settings.configured is False and settings.can_edit is False
    assert (settings.default_profile, settings.default_mode) == ("balanced", "provider")
    assert (settings.run_keep_count, settings.run_keep_days) == (200, 180)
    assert settings.ignore == [] and settings.agent_run_start is False and settings.gate_policy == "warn"


def test_a_malformed_tenant_reads_the_defaults_without_a_query() -> None:
    fetch = MagicMock()
    assert read_settings(fetch, "not-a-uuid").configured is False
    fetch.assert_not_called()


def test_a_stored_row_is_read_as_stored() -> None:
    settings = read_settings(lambda *_: [_row()], TENANT, can_edit=True)
    assert settings.configured and settings.can_edit
    assert (settings.default_profile, settings.default_mode, settings.gate_policy) == ("strict", "consumer", "block")
    assert settings.ignore[0]["reason"] == "Added by the gateway."


def test_new_contracts_start_with_the_workspace_defaults() -> None:
    assert workspace_defaults(lambda *_: [_row()], TENANT) == {"profile": "strict", "mode": "consumer"}
    assert workspace_defaults(lambda *_: [], TENANT) == {"profile": "balanced", "mode": "provider"}


# ---------------------------------------------------------------------------------------- validation


@pytest.mark.parametrize(
    "rule",
    [
        {"code": "request.header.undeclared"},  # no reason
        {"code": "request.header.undeclared", "reason": "  "},
        {"reason": "Why"},  # no selector
        {"code": "no.such.rule", "reason": "Why"},
        {"code": "request.header.undeclared", "reason": "Why", "expires": "soon"},
        {"code": "request.header.undeclared", "reason": "Why", "colour": "red"},
    ],
)
def test_an_ignore_rule_the_engine_refuses_is_refused(rule: Dict[str, Any]) -> None:
    with pytest.raises(SettingsInvalidError) as raised:
        validate_ignore([rule])
    assert raised.value.location == "ignore"


def test_empty_keys_of_a_rule_are_dropped() -> None:
    assert validate_ignore([RULE]) == [{"code": "request.header.undeclared", "reason": "Added by the gateway."}]


@pytest.mark.parametrize(
    "overrides",
    [
        {"default_profile": "loose"},
        {"default_mode": "both"},
        {"run_keep_count": 0},
        {"run_keep_count": 10001},
        {"run_keep_days": 0},
        {"run_keep_days": 3651},
        {"gate_policy": "ask"},
        {"unknown": 1},
        {"ignore": [{"reason": "x"}] * 101},
    ],
)
def test_a_malformed_body_is_refused(overrides: Dict[str, Any]) -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ContractSettingsBody.model_validate(_body(**overrides))


def test_every_setting_is_required() -> None:
    from pydantic import ValidationError

    body = _body()
    del body["gate_policy"]
    with pytest.raises(ValidationError):
        ContractSettingsBody.model_validate(body)


# -------------------------------------------------------------------------------------------- saving


def test_saving_upserts_for_the_tenant_and_names_what_changed() -> None:
    db, cursor = _db(None, _row(default_profile="balanced", default_mode="provider", gate_policy="warn"))
    body = ContractSettingsBody.model_validate(
        _body(run_keep_count=50, run_keep_days=30, agent_run_start=True, ignore=[RULE])
    )
    stored, changed = save_settings(db, TENANT, body, actor=ACTOR)
    sql, params = cursor.statements[0]
    assert "ON CONFLICT (tenant_id) DO UPDATE" in sql
    assert params[0] == TENANT and params[-1] == ACTOR.user_id
    assert changed == ["agent_run_start", "ignore", "run_keep_count", "run_keep_days"]
    assert stored.can_edit is True and stored.configured is True


def test_saving_the_same_settings_changes_nothing() -> None:
    db, _ = _db(_row(), _row())
    body = ContractSettingsBody.model_validate(
        _body(
            default_profile="strict",
            default_mode="consumer",
            run_keep_count=50,
            run_keep_days=30,
            agent_run_start=True,
            gate_policy="block",
            ignore=[{"code": "request.header.undeclared", "reason": "Added by the gateway."}],
        )
    )
    assert save_settings(db, TENANT, body, actor=ACTOR)[1] == []


def test_an_invalid_rule_is_refused_before_anything_is_written() -> None:
    db, cursor = _db(None, _row())
    body = ContractSettingsBody.model_validate(_body(ignore=[{"code": "request.header.undeclared", "reason": ""}]))
    with pytest.raises(SettingsInvalidError):
        save_settings(db, TENANT, body, actor=ACTOR)
    assert cursor.statements == []


# ------------------------------------------------------------------------------- the engine's policy


def test_workspace_rules_follow_the_policys_own_and_continue_its_numbering() -> None:
    own = CheckPolicy(profile="strict", ignore=parse_ignore_rules([{"code": "response.*", "reason": "Own."}]))
    merged = with_workspace_ignore(own, lambda *_: [_row()], TENANT)
    assert merged.profile == "strict"
    assert [rule.reason for rule in merged.ignore] == ["Own.", "Added by the gateway."]
    assert [rule.index for rule in merged.ignore] == [0, 1]


def test_a_workspace_without_rules_leaves_the_policy_alone() -> None:
    own = CheckPolicy()
    assert with_workspace_ignore(own, lambda *_: [], TENANT) is own


# ------------------------------------------------------------------------------------------- routes


@pytest.fixture
def auth() -> Iterator[None]:
    app.dependency_overrides[validate_authentication] = lambda: AUTH
    yield
    app.dependency_overrides.pop(validate_authentication, None)


def _enforce(allowed: set[str]) -> Any:
    def enforce(db: Any, auth_data: Any, resource: Any, action: Any, **_: Any) -> str:
        if str(getattr(action, "value", action)) not in allowed:
            raise HTTPException(status_code=403, detail=f"Permission denied: {resource}:{action}")
        return "u-1"

    return enforce


def test_reading_needs_view_and_shows_whether_the_caller_may_edit(auth: None) -> None:
    for may_edit in (True, False):
        with (
            patch(f"{ROUTES}.enforce_permission", side_effect=_enforce({"view"})),
            patch(f"{ROUTES}.has_permission", return_value=may_edit),
            patch(
                f"{ROUTES}.read_settings",
                wraps=lambda ex, t, can_edit=False: read_settings(lambda *_: [], t, can_edit=can_edit),
            ),
        ):
            response = client.get(URL)
        assert response.status_code == 200, response.text
        assert response.json()["can_edit"] is may_edit
        assert response.json()["configured"] is False


def test_reading_without_view_is_refused(auth: None) -> None:
    with patch(f"{ROUTES}.enforce_permission", side_effect=_enforce(set())):
        assert client.get(URL).status_code == 403


def test_saving_needs_delete_and_a_viewer_or_editor_is_refused(auth: None) -> None:
    with (
        patch(f"{ROUTES}.enforce_permission", side_effect=_enforce({"view", "create", "edit"})),
        patch(f"{ROUTES}.save_settings") as save,
    ):
        assert client.put(URL, json=_body()).status_code == 403
    save.assert_not_called()


def test_saving_audits_the_changed_names_only(auth: None) -> None:
    stored = read_settings(lambda *_: [_row()], TENANT, can_edit=True)
    with (
        patch(f"{ROUTES}.enforce_permission", side_effect=_enforce({"delete"})),
        patch(f"{ROUTES}.save_settings", return_value=(stored, ["gate_policy", "ignore"])) as save,
        patch(f"{ROUTES}.record_contract_audit") as audit,
    ):
        response = client.put(URL, json=_body(gate_policy="block"))
    assert response.status_code == 200, response.text
    assert response.json()["gate_policy"] == "block"
    assert save.call_args.args[1] == TENANT
    args, kwargs = audit.call_args
    assert args[2] == "contracts.settings.update"
    assert kwargs["detail"]["fields"] == ["gate_policy", "ignore"]
    assert "reason" not in kwargs["detail"]  # a rule's reason is content; only names are audited


def test_a_refused_rule_is_a_422_naming_the_field_and_is_not_audited(auth: None) -> None:
    with (
        patch(f"{ROUTES}.enforce_permission", side_effect=_enforce({"delete"})),
        patch(f"{ROUTES}.save_settings", side_effect=SettingsInvalidError("ignore[0].reason is required", "ignore")),
        patch(f"{ROUTES}.record_contract_audit") as audit,
    ):
        response = client.put(URL, json=_body(ignore=[{"code": "request.header.undeclared"}]))
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "contracts-settings-invalid" and detail["location"] == "ignore"
    audit.assert_not_called()


def test_the_tenant_is_the_authenticated_one_not_the_urls(auth: None) -> None:
    stored = read_settings(lambda *_: [], TENANT, can_edit=True)
    with (
        patch(f"{ROUTES}.enforce_permission", side_effect=_enforce({"delete"})),
        patch(f"{ROUTES}.save_settings", return_value=(stored, [])) as save,
        patch(f"{ROUTES}.record_contract_audit"),
    ):
        client.put("/v1/tenants/other-tenant/contracts/settings", json=_body())
    assert save.call_args.args[1] == TENANT
