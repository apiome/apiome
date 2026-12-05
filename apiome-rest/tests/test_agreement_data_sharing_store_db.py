"""Agreement data sharing against a live Postgres — CAG-2.1 (#6981).

What only the real schema (apiome-db V486) and the real SQL prove:

* the picker lists the frozen class schemas of the workspace's live project versions, with their
  properties, filtered and paged — and nothing of another workspace or of a deleted version;
* defining and replacing a draft's definition writes the next version, whose snapshot and content
  hash carry the elements, and an ``update`` event; the same definition again writes nothing;
* a class schema of another workspace, an undeclared property, a second ``POST`` and an agreement
  that is not a draft are refused;
* a proposal carries the definition into its version, and a deleted project version leaves the
  element readable as ``available: false``;
* the exported spec is bound to the current version's content hash.

Runs inside one always-rolled-back transaction. Skipped when no database is reachable or V486 is not
applied.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Dict, Iterator, Tuple

import pytest

from app.agreement_data_sharing_model import SPEC_FORMAT, DataSharingBody
from app.agreement_data_sharing_store import (
    CODE_DATA_SHARING_EXISTS,
    CODE_NO_ELEMENTS,
    CODE_UNKNOWN_CLASS_SCHEMA,
    CODE_UNKNOWN_PROPERTIES,
    AgreementDataSharingError,
    list_shareable_schemas,
    read_data_sharing,
    read_data_sharing_spec,
    save_data_sharing,
)
from app.agreement_model import AgreementContent
from app.agreement_store import (
    AgreementConflictError,
    AgreementPreconditionError,
    create_agreement,
    list_events,
    list_versions,
    read_agreement,
    transition_agreement,
)
from app.consumer_contract_store import ConsumerActor
from tests import test_usage_index_db as index_db

tx = index_db.tx

pytestmark = pytest.mark.requires_db

ADA = ConsumerActor(user_id=None, label="ada@example.com")

CUSTOMER = {
    "$id": "https://apiome.dev/acme/crm/1.0.0/Customer.json",
    "type": "object",
    "required": ["id"],
    "properties": {"id": {"type": "string"}, "email": {"type": "string"}, "spend": {"type": "number"}},
}
ORDER = {"type": "object", "properties": {"id": {"type": "string"}, "total": {"type": "number"}}}


def _query(cursor: Any) -> Any:
    def run(sql: str, params: Tuple[Any, ...]) -> Any:
        cursor.execute(sql, params)
        return [dict(row) for row in cursor.fetchall()]

    return run


def _class_schema(
    cursor: Any, tenant: str, project_slug: str, label: str, name: str, schema: Dict[str, Any]
) -> Dict[str, str]:
    """A project (made once per slug), a published version, a class and its frozen schema."""
    cursor.execute("SELECT id::text AS id FROM apiome.users LIMIT 1")
    user = cursor.fetchone()["id"]
    cursor.execute(
        "SELECT id::text AS id FROM apiome.projects WHERE tenant_id = %s AND slug = %s", (tenant, project_slug)
    )
    row = cursor.fetchone()
    if row:
        project = row["id"]
    else:
        cursor.execute(
            "INSERT INTO apiome.projects (tenant_id, creator_id, name, slug) VALUES (%s, %s, %s, %s) "
            "RETURNING id::text AS id",
            (tenant, user, project_slug.upper(), project_slug),
        )
        project = cursor.fetchone()["id"]
    cursor.execute(
        "SELECT id::text AS id FROM apiome.versions WHERE project_id = %s AND version_id = %s", (project, label)
    )
    row = cursor.fetchone()
    if row:
        version = row["id"]
    else:
        cursor.execute(
            "INSERT INTO apiome.versions (project_id, creator_id, version_id, published, published_at) "
            "VALUES (%s, %s, %s, true, CURRENT_TIMESTAMP) RETURNING id::text AS id",
            (project, user, label),
        )
        version = cursor.fetchone()["id"]
    cursor.execute(
        "INSERT INTO apiome.classes (version_id, name, schema) VALUES (%s, %s, %s::jsonb) RETURNING id::text AS id",
        (version, name, json.dumps(schema)),
    )
    klass = cursor.fetchone()["id"]
    cursor.execute(
        "INSERT INTO apiome.class_schema (version_id, class_id, schema) VALUES (%s, %s, %s::jsonb) "
        "RETURNING id::text AS id",
        (version, klass, json.dumps(schema)),
    )
    return {"id": cursor.fetchone()["id"], "version": version, "project": project}


@pytest.fixture
def env(tx: Tuple[Any, Any]) -> Iterator[Dict[str, Any]]:
    """Two tenants with captured schemas on one rolled-back transaction."""
    db, cursor = tx
    cursor.execute("SELECT to_regclass('apiome.agreement_data_sharing') AS t")
    if not cursor.fetchone()["t"]:
        pytest.skip("V486 not applied")
    a = index_db._tenant(cursor)["tenant"]
    b = index_db._tenant(cursor)["tenant"]
    slug = f"crm-{uuid.uuid4().hex[:8]}"
    yield {
        "db": db,
        "cursor": cursor,
        "q": _query(cursor),
        "a": a,
        "b": b,
        "slug": slug,
        "customer": _class_schema(cursor, a, slug, "1.0.0", "Customer", CUSTOMER),
        "order": _class_schema(cursor, a, slug, "1.0.0", "Order", ORDER),
        "foreign": _class_schema(cursor, b, slug, "1.0.0", "Customer", CUSTOMER),
    }


def _draft(env: Dict[str, Any], tenant: str = "a") -> Dict[str, Any]:
    content = AgreementContent.model_validate(
        {
            "title": "Customer data sharing",
            "parties": [{"name": "Acme", "role": "provider"}, {"name": "Globex", "role": "consumer"}],
        }
    )
    return create_agreement(env["db"], env[tenant], content, actor=ADA)


def _body(*elements: Dict[str, Any]) -> DataSharingBody:
    return DataSharingBody.model_validate({"elements": list(elements)})


def _element(class_schema_id: str, *properties: str, **extra: Any) -> Dict[str, Any]:
    return {
        "class_schema_id": class_schema_id,
        "included_properties": list(properties) or ["id"],
        "access_level": "read",
        **extra,
    }


def _save(env: Dict[str, Any], agreement: Dict[str, Any], body: DataSharingBody, **kwargs: Any) -> Dict[str, Any]:
    kwargs.setdefault("define", False)
    return save_data_sharing(env["db"], env["a"], agreement["id"], body, actor=ADA, **kwargs)


def _event_at(env: Dict[str, Any], agreement: Dict[str, Any], version: int) -> Dict[str, Any]:
    """The event that wrote ``version`` (one transaction gives every event the same time)."""
    events = list_events(env["q"], env["a"], agreement["id"], limit=50)
    return next(event for event in events if event["version"] == version)


# ------------------------------------------------------------------------------ shareable schemas


def test_the_picker_lists_this_workspaces_captured_schemas(env: Dict[str, Any]) -> None:
    rows = list_shareable_schemas(env["q"], env["a"], limit=10)
    assert [(row["project_slug"], row["class_name"]) for row in rows] == [
        (env["slug"], "Customer"),
        (env["slug"], "Order"),
    ]
    customer = rows[0]
    assert customer["class_schema_id"] == env["customer"]["id"]
    assert customer["published"] is True
    assert [(prop["name"], prop["required"]) for prop in customer["properties"]] == [
        ("id", True),
        ("email", False),
        ("spend", False),
    ]


def test_the_picker_filters_and_pages(env: Dict[str, Any]) -> None:
    assert [row["class_name"] for row in list_shareable_schemas(env["q"], env["a"], q="ord", limit=10)] == ["Order"]
    assert list_shareable_schemas(env["q"], env["a"], project="nope", limit=10) == []
    first = list_shareable_schemas(env["q"], env["a"], limit=1)
    after = [first[0]["project_slug"], first[0]["version_label"], first[0]["class_name"], first[0]["class_schema_id"]]
    assert [row["class_name"] for row in list_shareable_schemas(env["q"], env["a"], limit=10, after=after)] == ["Order"]


def test_the_picker_leaves_out_deleted_versions(env: Dict[str, Any]) -> None:
    env["cursor"].execute(
        "UPDATE apiome.versions SET deleted_at = CURRENT_TIMESTAMP WHERE id = %s", (env["customer"]["version"],)
    )
    assert list_shareable_schemas(env["q"], env["a"], limit=10) == []


# ---------------------------------------------------------------------------------------- writes


def test_defining_writes_the_next_version_with_the_elements(env: Dict[str, Any]) -> None:
    agreement = _draft(env)
    hash_before = list_versions(env["q"], env["a"], agreement["id"], limit=1)[0]["content_hash"]
    result = _save(
        env,
        agreement,
        _body(
            _element(
                env["customer"]["id"],
                "id",
                "email",
                access_level="aggregate_only",
                handling_requirements={"encryption_at_rest": True, "retention_days": 90},
            ),
            _element(env["order"]["id"], "total", access_level="write"),
        ),
        define=True,
        expected_version=1,
    )
    assert result["changed"] is True and result["version"] == 2 and result["editable"] is True
    customer, order = result["elements"]
    assert customer["class_name"] == "Customer" and customer["project_slug"] == env["slug"]
    assert customer["version_label"] == "1.0.0" and customer["available"] is True
    assert customer["schema_id"] == CUSTOMER["$id"]
    assert customer["handling_requirements"] == {"encryption_at_rest": True, "no_export": False, "retention_days": 90}
    assert order["access_level"] == "write" and order["included_properties"] == ["total"]

    latest = list_versions(env["q"], env["a"], agreement["id"], limit=1)[0]
    assert latest["number"] == 2
    assert [element["class_name"] for element in latest["data_sharing"]] == ["Customer", "Order"]
    assert latest["content_hash"] != hash_before
    event = _event_at(env, agreement, 2)
    assert (event["action"], event["reason"]) == ("update", "Data sharing defined.")


def test_the_same_definition_again_writes_nothing(env: Dict[str, Any]) -> None:
    agreement = _draft(env)
    body = _body(_element(env["customer"]["id"], "id"))
    _save(env, agreement, body)
    again = _save(env, agreement, body)
    assert again["changed"] is False and again["version"] == 2
    assert read_agreement(env["q"], env["a"], agreement["id"])["version"] == 2


def test_replacing_and_removing_each_write_a_version(env: Dict[str, Any]) -> None:
    agreement = _draft(env)
    _save(env, agreement, _body(_element(env["customer"]["id"], "id")))
    replaced = _save(env, agreement, _body(_element(env["order"]["id"], "id")))
    assert [e["class_name"] for e in replaced["elements"]] == ["Order"] and replaced["version"] == 3
    removed = _save(env, agreement, _body())
    assert removed["elements"] == [] and removed["version"] == 4
    assert list_versions(env["q"], env["a"], agreement["id"], limit=1)[0]["data_sharing"] is None
    assert _event_at(env, agreement, 4)["reason"] == "Data sharing removed."


def test_define_refuses_an_empty_list_and_a_second_definition(env: Dict[str, Any]) -> None:
    agreement = _draft(env)
    with pytest.raises(AgreementDataSharingError) as empty:
        _save(env, agreement, _body(), define=True)
    assert empty.value.code == CODE_NO_ELEMENTS
    _save(env, agreement, _body(_element(env["customer"]["id"])), define=True)
    with pytest.raises(AgreementConflictError) as twice:
        _save(env, agreement, _body(_element(env["order"]["id"])), define=True)
    assert twice.value.code == CODE_DATA_SHARING_EXISTS


def test_a_foreign_or_unknown_class_schema_is_refused(env: Dict[str, Any]) -> None:
    agreement = _draft(env)
    with pytest.raises(AgreementDataSharingError) as foreign:
        _save(env, agreement, _body(_element(env["foreign"]["id"]), _element("not-a-uuid")))
    assert foreign.value.code == CODE_UNKNOWN_CLASS_SCHEMA
    assert foreign.value.details["ids"] == [env["foreign"]["id"], "not-a-uuid"]


def test_an_undeclared_property_is_refused(env: Dict[str, Any]) -> None:
    agreement = _draft(env)
    with pytest.raises(AgreementDataSharingError) as unknown:
        _save(env, agreement, _body(_element(env["customer"]["id"], "id", "ssn")))
    assert unknown.value.code == CODE_UNKNOWN_PROPERTIES
    assert unknown.value.details == {"class_schema_id": env["customer"]["id"], "names": ["ssn"]}


def test_a_stale_if_match_is_refused(env: Dict[str, Any]) -> None:
    agreement = _draft(env)
    with pytest.raises(AgreementPreconditionError):
        _save(env, agreement, _body(_element(env["customer"]["id"])), expected_version=7)


def test_only_a_draft_changes_and_a_proposal_carries_the_definition(env: Dict[str, Any]) -> None:
    agreement = _draft(env)
    _save(env, agreement, _body(_element(env["customer"]["id"], "id")))
    transition_agreement(env["db"], env["a"], agreement["id"], "submit", actor=ADA)
    with pytest.raises(AgreementConflictError) as locked:
        _save(env, agreement, _body())
    assert locked.value.code == "agreement_not_a_draft"
    reading = read_data_sharing(env["q"], env["a"], agreement["id"])
    assert reading["editable"] is False and reading["status"] == "in_review"

    from app.agreement_negotiation_store import propose_revision

    content = AgreementContent.model_validate(
        {
            "title": "Customer data sharing v2",
            "parties": [{"name": "Acme", "role": "provider"}, {"name": "Globex", "role": "consumer"}],
        }
    )
    propose_revision(env["db"], env["a"], agreement["id"], content, actor=ADA, summary="Retitle.")
    latest = list_versions(env["q"], env["a"], agreement["id"], limit=1)[0]
    assert latest["number"] == 3 and latest["title"] == "Customer data sharing v2"
    assert [element["class_name"] for element in latest["data_sharing"]] == ["Customer"]


def test_a_deleted_schema_leaves_the_element_readable(env: Dict[str, Any]) -> None:
    agreement = _draft(env)
    _save(env, agreement, _body(_element(env["customer"]["id"], "id")))
    env["cursor"].execute("DELETE FROM apiome.class_schema WHERE id = %s", (env["customer"]["id"],))
    element = read_data_sharing(env["q"], env["a"], agreement["id"])["elements"][0]
    assert element["available"] is False and element["class_schema_id"] is None
    assert element["class_name"] == "Customer" and element["properties"] == []


def test_a_republished_schema_reports_properties_it_dropped(env: Dict[str, Any]) -> None:
    agreement = _draft(env)
    _save(env, agreement, _body(_element(env["customer"]["id"], "id", "email")))
    env["cursor"].execute(
        "UPDATE apiome.class_schema SET schema = %s::jsonb WHERE id = %s",
        (json.dumps({"type": "object", "properties": {"id": {"type": "string"}}}), env["customer"]["id"]),
    )
    element = read_data_sharing(env["q"], env["a"], agreement["id"])["elements"][0]
    assert element["unknown_properties"] == ["email"]


def test_nothing_crosses_a_tenant(env: Dict[str, Any]) -> None:
    agreement = _draft(env)
    _save(env, agreement, _body(_element(env["customer"]["id"])))
    from app.agreement_store import AgreementNotFoundError

    with pytest.raises(AgreementNotFoundError):
        read_data_sharing(env["q"], env["b"], agreement["id"])


# ----------------------------------------------------------------------------------------- spec


def test_the_spec_is_bound_to_the_current_version(env: Dict[str, Any]) -> None:
    agreement = _draft(env)
    _save(env, agreement, _body(_element(env["customer"]["id"], "id", "spend", access_level="aggregate_only")))
    spec = read_data_sharing_spec(env["q"], env["a"], agreement["id"])
    latest = list_versions(env["q"], env["a"], agreement["id"], limit=1)[0]
    assert spec["format"] == SPEC_FORMAT
    assert spec["agreement"]["version"] == 2 and spec["agreement"]["content_hash"] == latest["content_hash"]
    share = spec["shares"][0]
    assert share["class"]["name"] == "Customer" and share["class"]["available"] is True
    assert share["properties"] == [{"name": "id", "type": "string"}, {"name": "spend", "type": "number"}]
    assert share["access_level"] == "aggregate_only"
