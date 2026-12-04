"""Agreement templates against a live Postgres — CAG-1.3 (#6977).

What only the real schema (apiome-db V482) and the real SQL prove:

* every workspace sees the five built-ins, first, and its own custom templates — never another
  workspace's;
* a custom template is saved with its declared placeholders, and its name is unique in the workspace;
* the database refuses a built-in with a tenant and a custom template without one;
* a draft created from a built-in carries the filled legal text into the agreement and its version 1,
  and the ``create`` event names the template.

Runs inside one always-rolled-back transaction. Skipped when no database is reachable or V482 is not
applied.
"""

from __future__ import annotations

from typing import Any, Dict, Iterator, Tuple

import psycopg2
import pytest

from app.agreement_store import create_agreement, list_events, list_versions, read_agreement
from app.agreement_template_model import AgreementInstantiateBody, AgreementTemplateContent, instantiate
from app.agreement_template_store import (
    CODE_NAME_TAKEN,
    TemplateConflictError,
    TemplateNotFoundError,
    create_template,
    list_templates,
    read_template,
    template_content,
)
from app.consumer_contract_store import ConsumerActor
from tests import test_usage_index_db as index_db

tx = index_db.tx

pytestmark = pytest.mark.requires_db

ACTOR = ConsumerActor(user_id=None, label="ada@example.com")
STANDARD_API = "c4a90000-0000-4000-8000-000000000001"


@pytest.fixture
def env(tx: Tuple[Any, Any]) -> Iterator[Dict[str, Any]]:
    """Two tenants on one rolled-back transaction."""
    db, cursor = tx
    cursor.execute("SELECT to_regclass('apiome.agreement_template') AS t")
    if not cursor.fetchone()["t"]:
        pytest.skip("V482 not applied")

    def run(sql: str, params: Tuple[Any, ...]) -> Any:
        cursor.execute(sql, params)
        return [dict(row) for row in cursor.fetchall()]

    yield {
        "db": db,
        "cursor": cursor,
        "q": run,
        "a": index_db._tenant(cursor)["tenant"],
        "b": index_db._tenant(cursor)["tenant"],
    }


def _content(title: str = "{{provider_name}} ↔ Us") -> AgreementTemplateContent:
    return AgreementTemplateContent.model_validate(
        {
            "title": title,
            "parties": [{"name": "{{provider_name}}", "role": "provider"}, {"name": "Us", "role": "consumer"}],
            "terms": [],
            "legal_text": "{{provider_name}} agrees.",
        }
    )


def _save(env: Dict[str, Any], tenant: str = "a", name: str = "Ours") -> Dict[str, Any]:
    return create_template(
        env["db"], env[tenant], name=name, category="other", summary=" Mine ", content=_content(), actor=ACTOR
    )


def test_every_workspace_sees_the_five_built_ins_first(env: Dict[str, Any]) -> None:
    _save(env, name="Aardvark terms")
    names = [(t["name"], t["builtin"]) for t in list_templates(env["q"], env["a"])]
    assert names[:5] == [
        ("Data Processing Agreement (DPA)", True),
        ("Data Sharing Agreement", True),
        ("Internal Service Level Agreement", True),
        ("Partner Integration Agreement", True),
        ("Standard API Agreement", True),
    ]
    assert names[5:] == [("Aardvark terms", False)]
    assert [t["name"] for t in list_templates(env["q"], env["a"], category="data_processing")] == [
        "Data Processing Agreement (DPA)"
    ]


def test_custom_templates_stay_in_their_workspace(env: Dict[str, Any]) -> None:
    saved = _save(env)
    assert saved["builtin"] is False and saved["summary"] == "Mine"
    assert saved["placeholders"] == [{"name": "provider_name", "label": "Provider name"}]
    assert read_template(env["q"], env["a"], saved["id"])["name"] == "Ours"
    assert "Ours" not in [t["name"] for t in list_templates(env["q"], env["b"])]
    with pytest.raises(TemplateNotFoundError):
        read_template(env["q"], env["b"], saved["id"])
    # The other workspace may use the same name.
    assert _save(env, tenant="b")["name"] == "Ours"


def test_a_name_is_unique_in_the_workspace_case_insensitively(env: Dict[str, Any]) -> None:
    _save(env)
    with pytest.raises(TemplateConflictError) as caught:
        _save(env, name=" OURS ")
    assert caught.value.code == CODE_NAME_TAKEN


def test_the_database_ties_builtin_to_having_no_tenant(env: Dict[str, Any]) -> None:
    cursor = env["cursor"]
    cursor.execute("SAVEPOINT s")
    with pytest.raises(psycopg2.errors.CheckViolation):
        cursor.execute(
            "INSERT INTO apiome.agreement_template (tenant_id, builtin, name, title_template, parties_template) "
            "VALUES (%s::uuid, true, 'x', 'x', '[{}, {}]')",
            (env["a"],),
        )
    cursor.execute("ROLLBACK TO SAVEPOINT s")
    with pytest.raises(psycopg2.errors.CheckViolation):
        cursor.execute(
            "INSERT INTO apiome.agreement_template (tenant_id, builtin, name, title_template, parties_template) "
            "VALUES (NULL, false, 'x', 'x', '[{}, {}]')"
        )
    cursor.execute("ROLLBACK TO SAVEPOINT s")


def test_a_draft_from_a_built_in_carries_the_filled_legal_text(env: Dict[str, Any]) -> None:
    template = read_template(env["q"], env["a"], STANDARD_API)
    content = instantiate(
        template_content(template),
        AgreementInstantiateBody(variables={"provider_name": "Acme", "consumer_name": "Globex"}),
    )
    agreement = create_agreement(env["db"], env["a"], content, actor=ACTOR, reason="Created from the template")
    stored = read_agreement(env["q"], env["a"], agreement["id"])
    assert stored["title"] == "Acme ↔ Globex API Agreement"
    assert stored["legal_text"].startswith('1. Scope. Acme ("Provider") makes the API available to Globex')
    assert len(stored["terms"]) == 4 and stored["status"] == "draft"
    versions = list_versions(env["q"], env["a"], agreement["id"], limit=5)
    assert versions[0]["legal_text"] == stored["legal_text"]
    events = list_events(env["q"], env["a"], agreement["id"], limit=5)
    assert events[0]["reason"] == "Created from the template"
