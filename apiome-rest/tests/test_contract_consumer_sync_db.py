"""Saved contracts in the consumer registry against a live Postgres — SCT-7.4 (#7415).

Over the real schema (apiome-db V476), inside one always-rolled-back transaction:

* a run of a contract that names a consumer declares its surface, and a breaking change to a field its
  case reads names the consumer and the contract;
* a pact's surface and several contracts' surfaces are current side by side, whichever comes last;
* deleting or rebinding the contract removes its surface, restoring it brings the surface back, and the
  graph's ``consumes`` edges follow;
* a run of some cases, a contract without a consumer and a failing run after a passing one declare nothing.

Skipped without a database or V476.
"""

# ruff: noqa: F811 - the imported fixtures are used as parameters
from __future__ import annotations

from typing import Any, Dict, List

import pytest

from app import consumer_contract_store, consumer_impact_service
from app.change_taxonomy import ClassifiedChange, classify_openapi_changes, summarize_changes
from app.consumer_contract import ConsumerContractSurface, ConsumerInput
from app.consumer_contract_store import (
    ConsumerActor,
    create_consumer,
    current_contract,
    get_consumer,
    list_consumer_summaries,
    record_contract,
    retire_consumer,
    saved_contracts_of,
)
from app.consumer_impact import render_consumer_impact_markdown
from app.consumer_impact_service import consumer_impact_for_diff
from tests.test_contract_runs_db import (
    DOCUMENT,
    _case,
    _contract,
    _run,
    client,
    env,  # noqa: F401 - the SCT-3.3 fixture, reused
)
from tests.test_usage_index_db import tx  # noqa: F401 - the transaction fixture

pytestmark = pytest.mark.requires_db

ACTOR = ConsumerActor(label="ada@example.com")
ID_FIELD = "/paths/~1pets~1{id}/get/responses/200/content/application~1json/schema/properties/id"


@pytest.fixture
def reg(env: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Dict[str, Any]:
    """The run environment with a registered consumer and the registry on the same transaction."""
    env["cursor"].execute(
        "SELECT 1 FROM information_schema.columns WHERE table_schema = 'apiome' "
        "AND table_name = 'consumer_contract' AND column_name = 'saved_contract_id'"
    )
    if not env["cursor"].fetchone():
        pytest.skip("V476 not applied")
    for module in (consumer_contract_store, consumer_impact_service):
        monkeypatch.setattr(module, "db", env["db"])
    env["t"], env["p"] = env["tenant"]["tenant"], env["tenant"]["project"]
    env["consumer"] = create_consumer(env["t"], env["p"], ConsumerInput(name="Checkout"), actor=ACTOR)
    return env


def _bound(env: Dict[str, Any], slug: str = "pets", **extra: Any) -> Dict[str, Any]:
    return _contract(env, [_case("Rex")], slug=slug, mode="consumer", consumer=env["consumer"].id, **extra)


def _uses(env: Dict[str, Any]) -> Dict[str, Any]:
    """Contract handle → the pointers its current surface declares (``None`` before a run)."""
    found = saved_contracts_of(env["t"], env["consumer"], name_contracts=True)
    return {use.slug: use.surface and use.surface.surface.operations for use in found}


def _edges(env: Dict[str, Any]) -> List[str]:
    env["cursor"].execute(
        "SELECT DISTINCT source_ref FROM apiome.catalog_edges WHERE tenant_id = %s AND edge_kind = 'consumes' "
        "AND stale_since IS NULL",
        (env["t"],),
    )
    return [row["source_ref"] for row in env["cursor"].fetchall()]


def _id_becomes_a_string() -> Any:
    import copy

    head = copy.deepcopy(DOCUMENT)
    schema = head["paths"]["/pets/{id}"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    schema["properties"]["id"] = {"type": "string"}
    return classify_openapi_changes(DOCUMENT, head)


def test_a_run_declares_the_surface_and_a_break_names_consumer_and_contract(reg: Dict[str, Any]) -> None:
    _bound(reg)
    assert _uses(reg) == {"pets": None}
    assert _run(reg).json()["verdict"] == "passed"
    (operation,) = _uses(reg)["pets"]
    assert sorted((f.location, f.path) for f in operation.fields) == [("parameter", "id"), ("response", "id")]

    report = consumer_impact_for_diff(reg["t"], reg["p"], _id_becomes_a_string(), name_contracts=True)
    assert report.breaking_consumers == ["checkout"]
    (verdict,) = report.consumers
    (saved,) = verdict.saved_contracts
    assert (saved.slug, saved.name, saved.run, saved.verdict) == ("pets", "Pets", 1, "breaking")
    assert all(impact.contracts == ["pets"] for impact in verdict.impacts) and verdict.impacts
    text = render_consumer_impact_markdown(report)
    assert "`checkout` — breaking" in text and "Pets (`pets`) — breaking, surface from run 1 on 1.0.0" in text

    hidden = consumer_impact_for_diff(reg["t"], reg["p"], _id_becomes_a_string())
    assert hidden.breaking_consumers == ["checkout"] and "pets`" not in render_consumer_impact_markdown(hidden)


def test_pact_and_contract_surfaces_coexist(reg: Dict[str, Any]) -> None:
    _bound(reg, "one")
    _bound(reg, "two")
    assert _run(reg, "one").status_code == _run(reg, "two").status_code == 201
    pact = record_contract(reg["t"], reg["p"], reg["consumer"], ConsumerContractSurface(), actor=ACTOR, source="pact")
    assert _run(reg, "one", version="2.0.0").status_code == 201  # fails there: nothing replaced
    assert current_contract(reg["t"], reg["consumer"].id).id == pact.id and pact.revision == 3
    uses = _uses(reg)
    assert set(uses) == {"one", "two"} and all(uses.values())
    (summary,) = list_consumer_summaries(reg["t"], reg["p"])
    assert summary.contract and summary.contract.source == "pact" and len(summary.saved_contracts) == 2
    assert {use.slug for use in summary.saved_contracts} == {None}  # unnamed unless asked for


def test_deleting_removes_the_surface_and_restoring_brings_it_back(reg: Dict[str, Any]) -> None:
    contract = _bound(reg)
    _run(reg)
    assert len(_edges(reg)) == 1
    assert client.delete(f"{reg['base']}/pets").status_code in (200, 204)
    assert _uses(reg) == {} and _edges(reg) == []
    assert reg["db"].find_consumer_contracts_by_pointers(reg["p"], reg["t"], [ID_FIELD]) == []
    report = consumer_impact_for_diff(reg["t"], reg["p"], _id_becomes_a_string())
    assert report.breaking_consumers == [] and report.consumers[0].verdict == "undeclared"
    assert client.post(f"{reg['base']}/{contract['id']}/restore").status_code == 200
    assert _uses(reg)["pets"] and len(_edges(reg)) == 1


def test_rebinding_moves_nothing_until_a_run(reg: Dict[str, Any]) -> None:
    _bound(reg)
    _run(reg)
    other = create_consumer(reg["t"], reg["p"], ConsumerInput(name="Mobile"), actor=ACTOR)
    assert client.patch(f"{reg['base']}/pets", json={"consumer": other.id}).status_code == 200
    assert _uses(reg) == {}
    (use,) = saved_contracts_of(reg["t"], other)
    assert use.surface is None
    _run(reg)
    (use,) = saved_contracts_of(reg["t"], other)
    assert use.surface is not None and use.surface.consumer_id == other.id
    assert client.patch(f"{reg['base']}/pets", json={"consumer": None}).status_code == 200
    assert saved_contracts_of(reg["t"], other) == [] and _edges(reg) == []
    # Naming the first consumer again brings back what a run declared for it.
    assert client.patch(f"{reg['base']}/pets", json={"consumer": reg["consumer"].id}).status_code == 200
    assert _uses(reg)["pets"]


def test_runs_that_declare_nothing(reg: Dict[str, Any]) -> None:
    _contract(reg, [_case("Rex")], slug="free")
    _run(reg, "free")
    _contract(reg, [_case("Rex"), _case("Max")], slug="two", mode="consumer", consumer=reg["consumer"].id)
    _run(reg, "two", cases=["Rex"])
    assert _uses(reg) == {"two": None}
    _run(reg, "two")
    _run(reg, "two")  # unchanged: no second revision
    reg["cursor"].execute("SELECT count(*) AS n FROM apiome.consumer_contract WHERE tenant_id = %s", (reg["t"],))
    assert reg["cursor"].fetchone()["n"] == 1


def test_a_retired_consumer_gets_no_surface(reg: Dict[str, Any]) -> None:
    _bound(reg)
    retire_consumer(reg["t"], reg["p"], "checkout", actor=ACTOR)
    assert _run(reg).status_code == 201
    assert reg["db"].list_saved_contract_surfaces(reg["p"], reg["t"]) == []
    reg["cursor"].execute("SELECT count(*) AS n FROM apiome.consumer_contract WHERE tenant_id = %s", (reg["t"],))
    assert reg["cursor"].fetchone()["n"] == 0


def test_the_store_refuses_a_surface_for_a_contract_that_names_another_consumer(reg: Dict[str, Any]) -> None:
    contract = _contract(reg, [_case("Rex")], slug="free")
    stored = reg["db"].insert_consumer_contract(
        tenant_id=reg["t"],
        project_id=reg["p"],
        consumer_id=reg["consumer"].id,
        surface={},
        surface_pointers=[],
        operation_count=0,
        field_count=0,
        source="contract",
        saved_contract_id=contract["id"],
    )
    assert stored is None


def test_another_workspace_sees_nothing(reg: Dict[str, Any]) -> None:
    _bound(reg)
    _run(reg)
    assert reg["db"].list_saved_contract_surfaces(reg["p"], reg["other"]["tenant"]) == []
    assert get_consumer(reg["t"], reg["p"], "checkout").id == reg["consumer"].id


def test_a_change_elsewhere_touches_no_contract(reg: Dict[str, Any]) -> None:
    _bound(reg)
    _run(reg)
    change = ClassifiedChange(
        rule_id="x", severity="breaking", pointer="/paths/~1owners/get", change_kind="removed", message="gone"
    )
    report = consumer_impact_for_diff(reg["t"], reg["p"], summarize_changes([change]), name_contracts=True)
    (verdict,) = report.consumers
    assert verdict.verdict == "unaffected" and verdict.saved_contracts[0].verdict == "unaffected"
