"""Which addresses may record without an API key — RMK-6 (#7730): what may be saved, and through the route."""

from __future__ import annotations

from typing import Any, Dict, Iterator, List
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.consumer_contract_store import ConsumerActor
from app.pact_capture import MAX_ALLOWED_CIDRS
from app.pact_capture_allowlist import capture_cidrs
from app.pact_capture_routes import router
from app.pact_capture_store import save_settings

SETTINGS = "/v1/tenants/t/pact-captures/settings"


class TestCaptureCidrs:
    def test_entries_are_canonical_and_listed_once(self) -> None:
        typed = [" 203.0.113.7 ", "203.0.113.7/32", "10.0.0.0/8", "2001:DB8::/32"]
        assert capture_cidrs(typed) == ["203.0.113.7/32", "10.0.0.0/8", "2001:db8::/32"]
        assert capture_cidrs([]) == []

    @pytest.mark.parametrize(
        "value", ["", "office", "10.0.0.1/24", "10.0.0.0/33", "::ffff:203.0.113.7", "1.2.3.4, 5.6.7.8"]
    )
    def test_an_entry_that_is_not_a_network_is_refused(self, value: str) -> None:
        with pytest.raises(ValueError):
            capture_cidrs([value])

    @pytest.mark.parametrize("values", [["0.0.0.0/0"], ["::/0"], ["0.0.0.0/1", "128.0.0.0/1"], ["10.0.0.0/8", "::/0"]])
    def test_every_address_needs_a_confirmation(self, values: List[str]) -> None:
        with pytest.raises(ValueError, match="confirm_any_address"):
            capture_cidrs(values)
        assert capture_cidrs(values, allow_any=True) == values

    def test_the_list_is_bounded(self) -> None:
        full = [f"10.0.{n}.0/24" for n in range(MAX_ALLOWED_CIDRS)]
        assert len(capture_cidrs(full)) == MAX_ALLOWED_CIDRS
        with pytest.raises(ValueError, match="at most 100"):
            capture_cidrs([*full, "10.1.0.0/24"])


@pytest.fixture
def saves() -> Iterator[Dict[str, Any]]:
    """The settings route over a store that only remembers what it was asked to save."""
    stored: Dict[str, Any] = {
        "retention_days": 7,
        "allowed_cidrs": [],
        "configured": False,
        "refused_calls": 0,
        "last_refused_reason": None,
        "last_refused_at": None,
        "updated_by_label": None,
        "updated_at": None,
    }
    save = MagicMock()
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[validate_authentication] = lambda: {"tenant_id": "00000000-0000-4000-8000-000000000002"}
    with (
        patch("app.pact_capture_routes.enforce_permission", return_value=None),
        patch("app.pact_capture_routes.read_settings", return_value=stored),
        patch("app.pact_capture_routes.save_settings", save),
        TestClient(app) as client,
    ):
        yield {"client": client, "save": save}


class TestSaveRoute:
    @pytest.mark.parametrize(
        "body, days, cidrs",
        [
            ({"retention_days": 14}, 14, None),
            ({"allowed_cidrs": ["203.0.113.7"]}, None, ["203.0.113.7/32"]),
            ({"allowed_cidrs": []}, None, []),
            ({"retention_days": 1, "allowed_cidrs": ["10.0.0.0/8"]}, 1, ["10.0.0.0/8"]),
            ({"allowed_cidrs": ["0.0.0.0/0"], "confirm_any_address": True}, None, ["0.0.0.0/0"]),
        ],
    )
    def test_only_the_fields_sent_are_saved(self, saves: Dict[str, Any], body: Any, days: Any, cidrs: Any) -> None:
        response = saves["client"].put(SETTINGS, json=body)
        assert response.status_code == 200, response.text
        assert response.json()["limits"]["max_allowed_cidrs"] == MAX_ALLOWED_CIDRS
        kwargs = saves["save"].call_args.kwargs
        assert (kwargs["retention_days"], kwargs["allowed_cidrs"]) == (days, cidrs)

    @pytest.mark.parametrize(
        "body, says",
        [
            ({}, "Give retention_days, allowed_cidrs or both"),
            ({"confirm_any_address": True}, "Give retention_days, allowed_cidrs or both"),
            ({"allowed_cidrs": ["0.0.0.0/0"]}, "confirm_any_address"),
            ({"allowed_cidrs": ["10.0.0.1/24"]}, "10.0.0.1/24"),
            ({"allowed_cidr": ["10.0.0.0/8"]}, "allowed_cidr"),
        ],
    )
    def test_a_bad_body_saves_nothing_and_says_why(self, saves: Dict[str, Any], body: Any, says: str) -> None:
        response = saves["client"].put(SETTINGS, json=body)
        assert response.status_code == 422
        assert says in response.text
        saves["save"].assert_not_called()


class _GuardedDb:
    """A database that commits as :meth:`app.database.Database._guarded_tx` does: only what returns a value."""

    def __init__(self) -> None:
        self.statements: List[Any] = []
        self.committed = False

    def execute(self, query: str, params: Any) -> None:
        self.statements.append(params)

    def execute_query(self, query: str, params: Any) -> List[Any]:
        return []

    def _append_access_audit(self, cursor: Any, **row: Any) -> None:
        pass

    def _guarded_tx(self, work: Any) -> Any:
        result = work(self)
        self.committed = result is not None
        return result


def test_saving_the_settings_is_committed() -> None:
    """The save answered 200 but was rolled back: its transaction returned nothing, which means "undo"."""
    db = _GuardedDb()
    save_settings(db, "t-1", allowed_cidrs=["203.0.113.0/24"], actor=ConsumerActor(user_id=None, label="ada"))
    assert db.statements[0]["cidrs"] == ["203.0.113.0/24"]
    assert db.committed
