"""The import dry run's plan — SCT-6.3 (#7405).

:func:`app.contract_file_service.plan_import` and :func:`~app.contract_file_service.create_body`
are pure: these tests feed them stored contracts and prepared cases directly (the route test in
``test_contract_file_routes_db.py`` covers the same plan over the real store).
"""

from __future__ import annotations

from typing import Any, Dict

from app.contract_file_service import plan_import
from app.contract_model import StoredCase, cases_hash

PROJECT = "11111111-1111-1111-1111-111111111111"
TEAM = "22222222-2222-2222-2222-222222222222"


def _case(name: str, status: int = 200) -> StoredCase:
    return StoredCase(name=name, exchange={"request": {"method": "GET", "path": "/p"}, "response": {"status": status}})


def _changes(**extra: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "name": "Checkout",
        "description": None,
        "project_id": PROJECT,
        "version_policy": "latest-published",
        "profile": "balanced",
        "mode": "provider",
        "ignore": (),
        "owner_team_id": None,
        "consumer_id": None,
        "labels": (),
    }
    return {**base, **extra}


def _contract(cases: Any) -> Dict[str, Any]:
    return {
        "slug": "checkout",
        "name": "Checkout",
        "project": {"id": PROJECT, "slug": "payments"},
        "version_policy": "latest-published",
        "profile": "balanced",
        "mode": "provider",
        "labels": [],
        "ignore": [],
        "revision": {"content_hash": cases_hash(cases)},
    }


def test_a_free_handle_plans_a_create_with_every_case_added() -> None:
    document = {"name": "Checkout", "project": "payments", "ignore": [{"rule": "x"}]}
    changes = _changes(owner_team_id=TEAM, labels=("web",), description="Text")
    plan = plan_import(
        slug="checkout", document=document, changes=changes, prepared=[_case("A"), _case("")], contract=None
    )
    assert plan["outcome"] == "create" and plan["revision_created"] is True and plan["case_count"] == 2
    assert plan["cases"] == [{"change": "added", "name": "A"}, {"change": "added", "name": "#2"}]
    assert plan["create"] == {
        "slug": "checkout",
        "name": "Checkout",
        "project": PROJECT,
        "version_policy": "latest-published",
        "profile": "balanced",
        "mode": "provider",
        "description": "Text",
        "owner_team": TEAM,
        "labels": ["web"],
        "ignore": [{"rule": "x"}],
    }


def test_the_same_cases_and_settings_plan_no_change() -> None:
    stored = [_case("A"), _case("B")]
    current = [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}]
    plan = plan_import(
        slug="checkout",
        document={"project": "payments"},
        changes=_changes(),
        prepared=stored,
        contract=_contract(stored),
        current=current,
        previous=current,
        snapshots={"a": stored[0].snapshot(), "b": stored[1].snapshot()},
        content_hash=cases_hash(stored),
    )
    assert plan["outcome"] == "no-change" and plan["settings"] == [] and plan["cases"] == []
    assert plan["reordered"] is False and plan["create"] is None


def test_added_changed_removed_reordered_and_settings_are_listed() -> None:
    stored = [_case("A"), _case("B"), _case("C")]
    current = [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}, {"id": "c", "name": "C"}]
    prepared = [_case("B"), _case("A", status=404), _case("D")]
    plan = plan_import(
        slug="checkout",
        document={"profile": "strict"},
        changes=_changes(profile="strict"),
        prepared=prepared,
        contract=_contract(stored),
        current=current,
        previous=[current[1], current[0], None],
        snapshots={case["id"]: stored[i].snapshot() for i, case in enumerate(current)},
        content_hash=cases_hash(prepared),
    )
    assert plan["outcome"] == "change" and plan["revision_created"] is True
    assert plan["settings"] == [{"key": "profile", "saved": "balanced", "file": "strict"}]
    assert plan["cases"] == [
        {"change": "changed", "name": "A"},
        {"change": "added", "name": "D"},
        {"change": "removed", "name": "C"},
    ]
    assert plan["reordered"] is True
