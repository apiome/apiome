"""Schema cases against a live Postgres — SCT-9.6 (#7481).

The contract and run routes over the real schema (apiome-db V479), inside one always-rolled-back
transaction:

* the database takes ``kind = 'schema'`` — a negative one too — and still refuses a negative trace,
  an operation hint beside a trace or a schema case, and a kind it does not know;
* a schema case is created, listed, edited, reordered and deleted through the case routes, and a
  revision keeps it with ``kind: schema``; the hash of an exchange-only revision is what it was;
* body values are redacted before they are stored, with pointers under ``/body``;
* runs: valid and invalid payloads, a removed and a renamed schema, a mixed contract, a contract of
  schema cases only against a version with nothing to call, and the same result on a second run;
* the publish gate and the ``contract-tests`` signal fail on a broken schema case as on an exchange (SCT-9.11);
* another workspace never reads a schema case or its run;
* a contract file is refused for a contract that holds schema cases.

The version read is a fixed document per version label (loading a real one is
:mod:`app.contract_check_service`'s job, tested there); the version rows it names are real. Skipped
without a database or V479.
"""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Tuple

import psycopg2
import pytest
from fastapi.testclient import TestClient

from app import contract_file_routes, contract_routes, contract_run_routes, contract_run_service
from app.auth import validate_authentication
from app.contract_automation import claim_queued, process_queue_item
from app.contract_check_service import NO_OPERATIONS, CheckError, CheckSpec
from app.contract_run_store import reset_prune_cursor
from app.contract_service import BoundVersion
from app.contract_tests_publish_gate import assess_contract_tests_gate, read_contract_tests
from app.deploy_gate import evaluate_contract_tests
from app.main import app
from tests import test_usage_index_db as index_db

tx = index_db.tx

pytestmark = pytest.mark.requires_db

client = TestClient(app)

SECRET = "sk_live_51Habcdefghijklmnop"
FORMAT = "apiome.contract.payload/v1"

ORDER: Dict[str, Any] = {
    "type": "object",
    "required": ["id", "total"],
    "properties": {
        "id": {"type": "integer"},
        "total": {"type": "number", "minimum": 0},
        "apiKey": {"type": "string", "example": "key-example"},
    },
}
PATHS: Dict[str, Any] = {
    "/orders/{id}": {
        "get": {
            "operationId": "getOrder",
            "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}],
            "responses": {
                "200": {
                    "description": "An order",
                    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Order"}}},
                }
            },
        }
    }
}


def _document(schemas: Dict[str, Any], paths: Any = None) -> Dict[str, Any]:
    document: Dict[str, Any] = {"openapi": "3.0.3", "info": {"title": "Shop", "version": "1"}}
    if paths is not None:
        document["paths"] = paths
    document["components"] = {"schemas": schemas}
    return document


#: What each version label renders: 1.0.0 as published; 2.0.0 renames ``Order``; 3.0.0 removes it and
#: has nothing to call; 4.0.0 keeps it and has nothing to call.
DOCUMENTS: Dict[str, Dict[str, Any]] = {
    "1.0.0": _document({"Order": ORDER}, PATHS),
    "2.0.0": _document({"Orders": ORDER, "OrderLine": {"type": "object"}}, PATHS),
    "3.0.0": _document({"Invoice": {"type": "object"}}),
    "4.0.0": _document({"Order": ORDER}),
}


def schema_case(schema: str = "Order", body: Any = None, **payload: Any) -> Dict[str, Any]:
    json_body = {"id": 1, "total": 12.5} if body is None else body
    return {"kind": "schema", "payload": {"schema": schema, "body": {"json": json_body}, **payload}}


def exchange_case(name: str = "One order", order_id: Any = 1) -> Dict[str, Any]:
    return {
        "name": name,
        "request": {"method": "GET", "path": "/orders/1"},
        "response": {"status": 200, "body": {"contentType": "application/json", "json": {"id": order_id, "total": 1}}},
    }


@pytest.fixture
def env(tx: Tuple[Any, Any], monkeypatch: pytest.MonkeyPatch) -> Iterator[Dict[str, Any]]:
    """A tenant with a project and four versions (1.0.0 published); the routes on the transaction."""
    db, cursor = tx
    cursor.execute(
        "SELECT 1 AS ok FROM pg_constraint WHERE conname = 'contract_case_kind_shape_check' "
        "AND conrelid = to_regclass('apiome.contract_case')"
    )
    if not cursor.fetchone():
        pytest.skip("V479 not applied")
    tenant = index_db._tenant(cursor)
    other = index_db._tenant(cursor)
    cursor.execute("SELECT id::text AS id FROM apiome.users LIMIT 1")
    user = cursor.fetchone()["id"]
    cursor.execute("SELECT slug FROM apiome.projects WHERE id = %s", (tenant["project"],))
    project_slug = cursor.fetchone()["slug"]
    versions: Dict[str, str] = {}
    for label in DOCUMENTS:
        cursor.execute(
            """INSERT INTO apiome.versions (project_id, creator_id, version_id, published, published_at)
               VALUES (%s, %s, %s, %s, CASE WHEN %s THEN now() END) RETURNING id::text AS id""",
            (tenant["project"], user, label, label == "1.0.0", label == "1.0.0"),
        )
        versions[label] = cursor.fetchone()["id"]
    asked: List[Dict[str, Any]] = []

    def load_spec(ref: str, *, require_operations: bool = True, **_: Any) -> CheckSpec:
        """The fixed document of a version label, refused as the real reader refuses."""
        asked.append({"ref": ref, "require_operations": require_operations})
        token = ref.rsplit("/", 1)[-1]
        by_id = {revision: name for name, revision in versions.items()}
        label = {"latest-published": "1.0.0", "latest": "4.0.0", **by_id}.get(token, token)
        if label not in versions:
            raise CheckError(404, "contracts-check-reference-not-found", f"Version {token!r} was not found.")
        document = json.loads(json.dumps(DOCUMENTS[label]))
        unreadable = None if document.get("paths") else NO_OPERATIONS
        if unreadable and require_operations:
            raise CheckError(422, "contracts-check-spec-unreadable", NO_OPERATIONS)
        coordinates = {"revisionId": versions[label], "versionLabel": label}
        return CheckSpec(ref=ref, document=document, coordinates=coordinates, unreadable=unreadable)

    for module in (contract_routes, contract_run_routes, contract_file_routes):
        monkeypatch.setattr(module, "db", db)
        monkeypatch.setattr(module, "enforce_permission", lambda *a, **k: user)
    for module in (contract_routes, contract_run_routes, contract_file_routes):
        monkeypatch.setattr(module, "record_contract_audit", lambda *a, **k: True)
    monkeypatch.setattr("app.contract_run_service.load_spec", load_spec)
    bound = BoundVersion(reference="x", document=DOCUMENTS["1.0.0"], schemas=DOCUMENTS["1.0.0"])
    for module in (contract_routes, contract_file_routes):
        monkeypatch.setattr(module, "load_bound_version", lambda contract, tenant_id, database: bound)
        monkeypatch.setattr(module, "_entropy", lambda tenant_id: True)
    auth = {"tenant_id": tenant["tenant"], "auth_method": "session", "user_id": user, "user_email": "ada@example.com"}
    app.dependency_overrides[validate_authentication] = lambda: auth
    reset_prune_cursor()
    yield {
        "db": db,
        "cursor": cursor,
        "tenant": tenant,
        "other": other,
        "project_slug": project_slug,
        "versions": versions,
        "auth": auth,
        "asked": asked,
        "base": "/v1/tenants/acme/contracts",
    }
    app.dependency_overrides.pop(validate_authentication, None)


def _contract(env: Dict[str, Any], cases: List[Dict[str, Any]], slug: str = "orders", **extra: Any) -> Dict[str, Any]:
    body = {"slug": slug, "name": "Orders", "project": env["project_slug"], "cases": cases, **extra}
    response = client.post(env["base"], json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _cases(env: Dict[str, Any], slug: str = "orders") -> List[Dict[str, Any]]:
    return client.get(f"{env['base']}/{slug}/cases").json()["items"]


def _run(env: Dict[str, Any], slug: str = "orders", **body: Any) -> Any:
    return client.post(f"{env['base']}/{slug}/runs", json=body)


def _entries(env: Dict[str, Any], number: int, slug: str = "orders") -> List[Dict[str, Any]]:
    return client.get(f"{env['base']}/{slug}/runs/{number}").json()["report"]["exchanges"]


@contextmanager
def _refused(cursor: Any, error: Any) -> Iterator[None]:
    """The statement inside is refused by the database; the transaction goes on."""
    cursor.execute("SAVEPOINT refused")
    with pytest.raises(error):
        yield
    cursor.execute("ROLLBACK TO SAVEPOINT refused")


# ------------------------------------------------------------------------------- the constraints


def test_the_database_takes_schema_cases_and_keeps_the_shape_of_each_kind(env: Dict[str, Any]) -> None:
    contract = _contract(env, [exchange_case()])["contract"]
    cursor = env["cursor"]
    insert = """
        INSERT INTO apiome.contract_case
          (id, tenant_id, contract_id, position, kind, name, exchange, expect, operation_hint)
        VALUES (gen_random_uuid(), %s, %s, %s, %s, %s, '{}'::jsonb, %s, %s::jsonb)
    """
    key = (env["tenant"]["tenant"], contract["id"])
    cursor.execute(insert, (*key, 10, "schema", "valid payload", "valid", None))
    cursor.execute(insert, (*key, 11, "schema", "negative payload", "invalid", None))
    cursor.execute(insert, (*key, 12, "trace", "a trace", "valid", None))
    cursor.execute(insert, (*key, 13, "exchange", "hinted", "invalid", '{"operationId": "getOrder"}'))
    with _refused(cursor, psycopg2.errors.CheckViolation):
        cursor.execute(insert, (*key, 14, "trace", "negative trace", "invalid", None))
    with _refused(cursor, psycopg2.errors.CheckViolation):
        cursor.execute(insert, (*key, 14, "trace", "hinted trace", "valid", '{"operationId": "getOrder"}'))
    with _refused(cursor, psycopg2.errors.CheckViolation):
        cursor.execute(insert, (*key, 14, "schema", "hinted payload", "valid", '{"operationId": "getOrder"}'))
    with _refused(cursor, psycopg2.errors.CheckViolation):
        cursor.execute(insert, (*key, 14, "payload", "unknown kind", "valid", None))
    cursor.execute(
        "SELECT conname FROM pg_constraint WHERE conrelid = 'apiome.contract_case'::regclass "
        "AND conname IN ('contract_case_trace_shape_check', 'contract_case_kind_shape_check', "
        "'contract_case_kind_check') "
        "AND convalidated ORDER BY conname"
    )
    assert [row["conname"] for row in cursor.fetchall()] == [
        "contract_case_kind_check",
        "contract_case_kind_shape_check",
    ]


# ------------------------------------------------------------------------------ cases and revisions


def test_schema_cases_are_created_listed_and_kept_in_the_revision(env: Dict[str, Any]) -> None:
    written = _contract(
        env,
        [
            exchange_case(),
            schema_case(name="Fits"),
            schema_case(body={"total": "12.50"}, name="Breaks", expect="invalid"),
        ],
    )
    assert [case["kind"] for case in written["cases"]] == ["exchange", "schema", "schema"]
    advice = written["advice"]["cases"]
    assert [(entry["resolved"], entry["outcome"]) for entry in advice] == [
        (True, "matched"),
        (True, "schema"),
        (True, "schema"),
    ]

    exchange, fits, breaks = _cases(env)
    assert exchange["payload"] is None and exchange["exchange"]["request"]["path"] == "/orders/1"
    assert fits["exchange"] is None and fits["trace"] is None and fits["operation"] is None
    assert fits["payload"] == {
        "format": FORMAT,
        "name": "Fits",
        "schema": "Order",
        "body": {"json": {"id": 1, "total": 12.5}},
        "expect": "valid",
    }
    assert (breaks["name"], breaks["expect"], breaks["payload"]["expect"]) == ("Breaks", "invalid", "invalid")

    env["cursor"].execute(
        "SELECT kind, expect, operation_hint, exchange FROM apiome.contract_case WHERE id = %s", (breaks["id"],)
    )
    row = env["cursor"].fetchone()
    assert (row["kind"], row["expect"], row["operation_hint"]) == ("schema", "invalid", None)
    # The document is kept in `exchange`, as a trace is; name and expect are columns.
    assert row["exchange"] == {"format": FORMAT, "schema": "Order", "body": {"json": {"total": "12.50"}}}

    revision = client.get(f"{env['base']}/orders/revisions/1").json()
    assert [case.get("kind") for case in revision["cases"]] == [None, "schema", "schema"]
    assert revision["cases"][2]["exchange"] == row["exchange"] and revision["cases"][2]["operation"] is None


def test_the_hash_of_an_exchange_only_revision_is_unchanged(env: Dict[str, Any]) -> None:
    """Existing hashes: an exchange case's snapshot carries no `kind`, so its revision hashes as before."""
    written = _contract(env, [exchange_case()])
    snapshot = [
        {
            "name": "One order",
            "expect": "valid",
            "operation": None,
            "tags": [],
            "enabled": True,
            "exchange": {
                "protocol": "http",
                "request": {"method": "GET", "path": "/orders/1", "headers": []},
                "response": {
                    "status": 200,
                    "headers": [],
                    "body": {"contentType": "application/json", "json": {"id": 1, "total": 1}},
                },
            },
            "redactions": [],
        }
    ]
    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    before = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert written["contract"]["revision"]["content_hash"] == before
    assert client.get(f"{env['base']}/orders/revisions/1").json()["cases"] == snapshot

    # Adding a schema case is a new revision with another hash; removing it brings the first hash back.
    added = client.post(f"{env['base']}/orders/cases", json={"cases": [schema_case()]}).json()
    assert added["revision_created"] and added["contract"]["revision"]["number"] == 2
    assert added["contract"]["revision"]["content_hash"] != before
    removed = client.delete(f"{env['base']}/orders/cases/{added['cases'][0]['id']}")
    assert removed.status_code == 200, removed.text
    assert removed.json()["contract"]["revision"]["content_hash"] == before


def test_a_schema_case_is_edited_reordered_and_refused_like_any_case(env: Dict[str, Any]) -> None:
    _contract(env, [exchange_case(), schema_case(name="Fits")])
    exchange, schema = _cases(env)
    base = f"{env['base']}/orders/cases"

    edited = client.patch(f"{base}/{schema['id']}", json={"name": "Negative", "expect": "invalid", "tags": ["smoke"]})
    assert edited.status_code == 200, edited.text
    case = edited.json()["cases"][0]
    assert (case["id"], case["name"], case["expect"], case["tags"]) == (schema["id"], "Negative", "invalid", ["smoke"])
    assert case["payload"]["schema"] == "Order" and edited.json()["revision_created"]

    replaced = client.patch(f"{base}/{schema['id']}", json={"payload": {"schema": "Orders", "body": {"json": [1]}}})
    case = replaced.json()["cases"][0]
    assert case["payload"] == {
        "format": FORMAT,
        "name": "Negative",
        "schema": "Orders",
        "body": {"json": [1]},
        "expect": "invalid",
    }
    advised = {entry["id"]: entry["outcome"] for entry in replaced.json()["advice"]["cases"]}
    assert advised == {exchange["id"]: "matched", schema["id"]: "schema-missing"}

    refused = client.patch(f"{base}/{schema['id']}", json={"operation": {"operationId": "getOrder"}})
    assert refused.status_code == 422 and "schema case" in refused.json()["detail"]["message"]
    assert (
        client.patch(f"{base}/{exchange['id']}", json={"payload": {"schema": "Order", "body": {"json": 1}}}).status_code
        == 422
    )
    assert client.post(base, json={"cases": [{"kind": "schema", "payload": {"body": {"json": 1}}}]}).status_code == 422
    assert client.post(base, json={"cases": [{**schema_case(), "expect": "invalid"}]}).status_code == 422

    reordered = client.post(f"{base}/reorder", json={"order": [schema["id"], exchange["id"]]})
    assert reordered.status_code == 200, reordered.text
    assert [(case["kind"], case["id"]) for case in _cases(env)] == [
        ("schema", schema["id"]),
        ("exchange", exchange["id"]),
    ]
    assert _cases(env)[0]["payload"]["schema"] == "Orders"

    disabled = client.patch(f"{base}/{schema['id']}", json={"enabled": False})
    assert disabled.json()["cases"][0]["enabled"] is False
    revisions = client.get(f"{env['base']}/orders/revisions").json()["items"]
    assert [revision["number"] for revision in revisions] == [5, 4, 3, 2, 1]
    assert client.get(f"{env['base']}/orders/revisions/1").json()["cases"][1]["name"] == "Fits"


def test_body_values_are_redacted_before_they_are_stored(env: Dict[str, Any]) -> None:
    written = _contract(env, [schema_case(body={"id": 1, "total": 2, "apiKey": SECRET}, name="With a key")])
    case = written["cases"][0]
    assert case["redactions"] == ["/body/json/apiKey"]
    # Restored from the schema's example, so the stored case still validates.
    assert case["payload"]["body"]["json"] == {"id": 1, "total": 2, "apiKey": "key-example"}
    env["cursor"].execute(
        """SELECT (SELECT string_agg(exchange::text || redactions::text, '') FROM apiome.contract_case
                   WHERE contract_id = %s) AS cases,
                  (SELECT string_agg(cases::text, '') FROM apiome.contract_revision
                   WHERE contract_id = %s) AS revisions""",
        (written["contract"]["id"], written["contract"]["id"]),
    )
    row = env["cursor"].fetchone()
    assert SECRET not in row["cases"] and SECRET not in row["revisions"]
    assert _run(env).json()["verdict"] == "passed"

    # An edit of another field keeps the case as stored: it is not redacted a second time.
    renamed = client.patch(f"{env['base']}/orders/cases/{case['id']}", json={"name": "Still with a key"}).json()
    assert renamed["cases"][0]["redactions"] == ["/body/json/apiKey"]
    assert renamed["cases"][0]["payload"]["body"]["json"]["apiKey"] == "key-example"


# ------------------------------------------------------------------------------------------ runs


def test_a_run_checks_valid_and_invalid_payloads(env: Dict[str, Any]) -> None:
    _contract(
        env,
        [
            schema_case(name="Fits"),
            schema_case(body={"total": "12.50"}, name="Breaks"),
            schema_case(body={"total": "12.50"}, name="Rejected, as expected", expect="invalid"),
            schema_case(name="Accepted, unexpectedly", expect="invalid"),
        ],
    )
    response = _run(env)
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["verdict"] == "failed" and run["counts"] == {"passed": 2, "failed": 2, "unchecked": 0, "disabled": 0}
    assert run["version_label"] == "1.0.0" and len(run["spec_sha256"]) == 64
    entries = _entries(env, 1)
    assert [entry["verdict"] for entry in entries] == ["passed", "failed", "passed", "failed"]
    assert all(entry["kind"] == "schema" for entry in entries)
    assert entries[0]["target"] == {"name": "Order", "pointer": "/components/schemas/Order"}
    assert sorted(finding["exchangePointer"] for finding in entries[1]["findings"]) == ["/id", "/total"]
    assert {finding["code"] for finding in entries[1]["findings"]} == {"payload.schema"}

    case = client.get(f"{env['base']}/orders/runs/1/cases/1").json()
    assert case["name"] == "Breaks" and case["verdict"] == "failed" and case["operation"] is None
    assert case["entry"]["target"]["name"] == "Order"
    env["cursor"].execute(
        "SELECT operation FROM apiome.contract_run_case c JOIN apiome.contract_run r ON r.id = c.run_id "
        "WHERE r.contract_id = (SELECT id FROM apiome.contract WHERE slug = 'orders' AND tenant_id = %s)",
        (env["tenant"]["tenant"],),
    )
    assert all(row["operation"] is None for row in env["cursor"].fetchall())

    report = client.get(f"{env['base']}/orders/runs/1").json()["report"]
    assert report["summary"]["unresolved"] == 0 and report["summary"]["byOperation"] == []
    assert report["coverage"]["touched"] == 0
    for accept, needle in (
        ("text/markdown", "payload.schema"),
        ("application/xml", "<testcase"),
        ("application/sarif+json", "payload.schema"),
    ):
        rendered = client.get(f"{env['base']}/orders/runs/1", headers={"Accept": accept})
        assert rendered.status_code == 200 and needle in rendered.text

    # The same revision against the same version gives the same result.
    assert _run(env).json()["counts"] == run["counts"] and _entries(env, 2) == entries


def test_the_contracts_own_profile_mode_and_ignore_rules_apply(env: Dict[str, Any]) -> None:
    extra = schema_case(body={"id": 1, "total": 1, "coupon": "X"}, name="Extra")
    _contract(env, [extra], slug="balanced")
    _contract(env, [extra], slug="strict", profile="strict")
    rule = {"code": "payload.undeclared", "schema": "Order", "reason": "Coupons are rolling out"}
    _contract(env, [extra], slug="ignored", profile="strict", ignore=[rule])
    _contract(env, [schema_case(body={"id": 1}, name="Partial")], slug="consumer", mode="consumer")
    assert _run(env, "balanced").json()["verdict"] == "passed"
    assert _run(env, "strict").json()["verdict"] == "failed"
    assert _entries(env, 1, "strict")[0]["findings"][0]["code"] == "payload.undeclared"
    assert _run(env, "ignored").json()["verdict"] == "passed"
    assert _entries(env, 1, "ignored")[0]["counts"]["ignored"] == 1
    consumer = _run(env, "consumer").json()
    assert consumer["verdict"] == "passed" and consumer["mode"] == "consumer"
    assert _entries(env, 1, "consumer")[0]["mode"] == "consumer"
    assert _run(env, "balanced", profile="strict").json()["verdict"] == "failed"


def test_a_renamed_or_removed_schema_fails_the_case(env: Dict[str, Any]) -> None:
    _contract(env, [schema_case(name="Fits"), schema_case(name="Negative", body={}, expect="invalid")])
    assert _run(env).json()["verdict"] == "passed"

    renamed = _run(env, version="2.0.0").json()
    assert renamed["verdict"] == "failed" and renamed["counts"]["failed"] == 2 and renamed["version_label"] == "2.0.0"
    fits, negative = _entries(env, 2)
    assert [finding["code"] for finding in fits["findings"]] == ["payload.target"]
    assert "did you mean 'Orders'" in fits["findings"][0]["message"]
    assert fits["target"] == {"name": "Order", "pointer": "/components/schemas/Order"}
    # A negative case fails as well: nothing rejected the payload.
    assert negative["verdict"] == "failed" and "does not have its schema" in negative["reason"]

    removed = _run(env, version="3.0.0").json()
    assert removed["verdict"] == "failed" and removed["version_label"] == "3.0.0"
    assert _entries(env, 3)[0]["findings"][0]["expected"] == ["Invoice"]


def test_a_contract_of_schema_cases_runs_against_a_version_with_nothing_to_call(env: Dict[str, Any]) -> None:
    _contract(env, [schema_case(name="Fits"), schema_case(body={}, name="Breaks")])
    response = _run(env, version="4.0.0")
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["verdict"] == "failed" and run["counts"] == {"passed": 1, "failed": 1, "unchecked": 0, "disabled": 0}
    assert run["version_id"] == env["versions"]["4.0.0"]
    assert env["asked"][-1] == {"ref": f"project/{env['project_slug']}/4.0.0", "require_operations": False}


def test_a_mixed_contract_leaves_its_exchanges_unchecked_there_with_the_reason(env: Dict[str, Any]) -> None:
    _contract(env, [exchange_case(), schema_case(name="Fits"), exchange_case("Wrong id", order_id="one")])
    published = _run(env).json()
    assert published["counts"] == {"passed": 2, "failed": 1, "unchecked": 0, "disabled": 0}
    assert [entry.get("kind") for entry in _entries(env, 1)] == [None, "schema", None]

    bare = _run(env, version="4.0.0").json()
    assert bare["verdict"] == "passed" and bare["counts"] == {"passed": 1, "failed": 0, "unchecked": 2, "disabled": 0}
    exchange, schema, wrong = _entries(env, 2)
    assert exchange["verdict"] == wrong["verdict"] == "unchecked" and schema["verdict"] == "passed"
    assert exchange["reason"] == NO_OPERATIONS and exchange["resolution"]["outcome"] == "no-operations"

    # Only the schema case selected, or only the exchanges.
    assert _run(env, version="4.0.0", cases=["Fits"]).json()["counts"]["passed"] == 1
    refused = _run(env, version="4.0.0", cases=["One order"])
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "contracts-check-spec-unreadable"
    assert env["asked"][-1]["require_operations"] is True


def test_an_exchange_only_contract_is_still_refused_by_a_version_with_nothing_to_call(env: Dict[str, Any]) -> None:
    _contract(env, [exchange_case()])
    response = _run(env, version="4.0.0")
    assert response.status_code == 422 and response.json()["detail"]["message"] == NO_OPERATIONS
    assert client.get(f"{env['base']}/orders/runs").json()["items"] == []


def test_a_disabled_schema_case_is_counted_not_checked(env: Dict[str, Any]) -> None:
    _contract(env, [schema_case(name="Fits"), {**schema_case(body={}, name="Off"), "enabled": False}])
    run = _run(env).json()
    assert run["verdict"] == "passed" and run["counts"] == {"passed": 1, "failed": 0, "unchecked": 0, "disabled": 1}


# ------------------------------------------------------------------------------ tenant isolation


def test_another_workspace_never_reads_a_schema_case_or_its_run(env: Dict[str, Any]) -> None:
    _contract(env, [schema_case(name="Fits")])
    case = _cases(env)[0]
    assert _run(env).status_code == 201
    env["auth"]["tenant_id"] = env["other"]["tenant"]
    base = f"{env['base']}/orders"
    assert client.get(base).status_code == 404
    assert client.get(f"{base}/cases").status_code == 404
    assert client.get(f"{base}/revisions/1").status_code == 404
    assert client.get(f"{base}/runs/1").status_code == 404
    assert client.get(f"{base}/runs/1/cases/0").status_code == 404
    assert client.patch(f"{base}/cases/{case['id']}", json={"expect": "invalid"}).status_code == 404
    assert client.post(f"{base}/cases", json={"cases": [schema_case()]}).status_code == 404
    assert client.post(f"{base}/runs", json={}).status_code == 404
    assert client.get(env["base"]).json()["items"] == []
    # The same handle in the other workspace is another contract, with its own cases.
    other_project = env["cursor"]
    other_project.execute("SELECT slug FROM apiome.projects WHERE id = %s", (env["other"]["project"],))
    body = {"slug": "orders", "name": "Theirs", "project": other_project.fetchone()["slug"], "cases": []}
    assert client.post(env["base"], json=body).status_code == 201
    assert _cases(env) == []
    env["auth"]["tenant_id"] = env["tenant"]["tenant"]
    assert [item["name"] for item in _cases(env)] == ["Fits"]
    # The database refuses a schema case that names another workspace's contract.
    env["cursor"].execute(
        "SELECT id FROM apiome.contract WHERE slug = 'orders' AND tenant_id = %s", (env["tenant"]["tenant"],)
    )
    contract_id = env["cursor"].fetchone()["id"]
    with _refused(env["cursor"], psycopg2.errors.ForeignKeyViolation):
        env["cursor"].execute(
            """INSERT INTO apiome.contract_case (id, tenant_id, contract_id, position, kind, name, exchange, expect)
               VALUES (gen_random_uuid(), %s, %s, 9, 'schema', 'Theirs', '{}'::jsonb, 'valid')""",
            (env["other"]["tenant"], contract_id),
        )


# -------------------------------------------------------------------------------- contract files


@pytest.mark.parametrize("fmt", ["yaml", "json", "zip"])
def test_a_pulled_file_pushes_back_unchanged_and_pulls_the_same_bytes(env: Dict[str, Any], fmt: str) -> None:
    """Export → import → export: the same bytes, the same case ids, no new revision (SCT-9.7)."""
    cases = [
        exchange_case(),
        {**schema_case(name="Fits"), "tags": ["payload"]},
        {**schema_case(body={"id": "x"}, name="Breaks", expect="invalid"), "enabled": False},
    ]
    _contract(env, cases)
    before = _cases(env)
    url = f"{env['base']}/orders/file"
    exported = client.get(url, params={"format": fmt})
    assert exported.status_code == 200, exported.text
    plan = client.put(url, params={"dry_run": "true"}, content=exported.content).json()
    assert plan["outcome"] == "no-change" and plan["cases"] == []
    imported = client.put(url, content=exported.content)
    assert imported.status_code == 200, imported.text
    assert imported.json()["revision_created"] is False
    assert [case["id"] for case in _cases(env)] == [case["id"] for case in before]
    assert [case["kind"] for case in _cases(env)] == ["exchange", "schema", "schema"]
    assert client.get(url, params={"format": fmt}).content == exported.content


def test_a_file_adds_changes_and_removes_schema_cases(env: Dict[str, Any]) -> None:
    _contract(env, [schema_case(name="Fits"), schema_case(name="Goes")])
    kept = _cases(env)[0]["id"]
    document = {
        "format": "apiome.contract/v1",
        "name": "Orders",
        "project": env["project_slug"],
        "cases": [
            {"name": "Fits", "kind": "schema", "schema": "Order", "body": {"json": {"id": 2, "total": 3}}},
            {"kind": "schema", "schema": "Order", "expect": "invalid", "body": {"json": {"id": "x"}}},
        ],
    }
    url = f"{env['base']}/orders/file"
    plan = client.put(url, params={"dry_run": "true"}, json=document).json()
    assert [(row["change"], row["name"]) for row in plan["cases"]] == [
        ("changed", "Fits"),
        ("added", "Payload for Order"),
        ("removed", "Goes"),
    ]
    imported = client.put(url, json=document)
    assert imported.status_code == 200, imported.text
    stored = _cases(env)
    assert stored[0]["id"] == kept and stored[0]["payload"]["body"] == {"json": {"id": 2, "total": 3}}
    assert [case["expect"] for case in stored] == ["valid", "invalid"]
    run = _run(env)
    assert run.status_code == 201, run.text
    assert [entry["verdict"] for entry in _entries(env, run.json()["number"])] == ["passed", "passed"]


def test_a_refused_payload_names_its_place_in_the_file(env: Dict[str, Any]) -> None:
    _contract(env, [])
    document = {
        "format": "apiome.contract/v1",
        "name": "Orders",
        "project": env["project_slug"],
        "cases": [{"kind": "schema", "schema": "Order", "body": {"jsn": 1}}],
    }
    refused = client.put(f"{env['base']}/orders/file", json=document)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["pointer"] == "/cases/0/body/jsn"


# ------------------------------------------------------------------------- the gates (SCT-9.11)


def _gates(env: Dict[str, Any], label: str) -> Tuple[Any, Any]:
    """The publish gate's verdict on a draft and the ``contract-tests`` signal, as publish and deploy read them."""
    tenant, project = env["tenant"]["tenant"], env["tenant"]["project"]
    version = {"id": env["versions"][label], "version_id": label, "published": False}
    loader = contract_run_service.load_spec
    publish = assess_contract_tests_gate(
        database=env["db"], tenant_id=tenant, project_id=project, version=version, permitted=True, loader=loader
    )
    bound = read_contract_tests(env["db"], tenant, project, version, loader=loader)
    return publish, evaluate_contract_tests(bound=bound)


@pytest.mark.parametrize(
    ("case", "label", "schema"),
    [
        (exchange_case(order_id="one"), "1.0.0", None),
        (schema_case(body={"id": "one", "total": 1}, name="One order"), "1.0.0", "Order"),
        (schema_case(name="One order"), "2.0.0", "Order"),  # renamed there
        (schema_case(name="One order"), "3.0.0", "Order"),  # removed, from a version with nothing to call
        (schema_case(body={"id": "one", "total": 1}, name="One order"), "4.0.0", "Order"),  # broken, nothing to call
    ],
    ids=["exchange", "schema", "renamed", "removed", "no operations"],
)
def test_a_broken_schema_case_holds_back_publish_and_deploy_as_an_exchange_does(
    env: Dict[str, Any], case: Dict[str, Any], label: str, schema: Any
) -> None:
    env["cursor"].execute(
        "INSERT INTO apiome.contract_settings (tenant_id, gate_policy) VALUES (%s, 'block')",
        (env["tenant"]["tenant"],),
    )
    _contract(env, [case], version_policy="every-version")
    # The gate judges drafts: 1.0.0, the version the cases fit, is one here.
    env["cursor"].execute(
        "UPDATE apiome.versions SET published = FALSE, published_at = NULL WHERE id = %s", (env["versions"][label],)
    )
    publish, signal = _gates(env, label)
    assert (publish.status, signal.reason) == ("checking", "contract-tests-pending")
    assert [process_queue_item(env["db"], row) for row in claim_queued(env["db"], limit=50)] == ["done"]

    publish, signal = _gates(env, label)
    assert publish.blocked and (signal.status, signal.satisfied) == ("fail", False)
    finding = publish.as_payload()["contracts"][0]["finding"]
    assert finding == signal.data["failingContracts"][0]["finding"]
    assert finding["case"] == "One order" and (finding["schema"] or {}).get("name") == schema
