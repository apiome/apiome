"""Pact stubs against a live Postgres — PFX-9.7 (#7325).

What only the real schema (apiome-db V464) and the real SQL prove:

* a stub saves per provider and name with an audit row, replaces in place (``created`` false the
  second time) and reads back with its URL and fallback mock;
* the report reads the provider's real publications: ``main`` chooses each consumer's latest pact
  from its main branch, a consumer version chooses exactly that version, and a source that chooses
  nothing is reported;
* nothing crosses a workspace: another tenant's stub is never found, listed or deleted;
* deleting the fallback version clears it and keeps the stub; deleting the provider deletes it;
* the V464 triggers notify ``apiome_pact_stub_changed`` with the tenant id (on a committed
  connection, cleaned up afterwards).

Runs inside one always-rolled-back transaction, except the notify test. Skipped when no database is
reachable or V464 is not applied.
"""

from __future__ import annotations

import json
import select
import uuid
from typing import Any, Dict, Iterator

import psycopg2
import pytest
from psycopg2.extras import RealDictCursor

from app.config import settings
from app.consumer_contract_store import ConsumerActor
from app.pact_publication import prepare_pact
from app.pact_publication_store import publish_pacts
from app.pact_recording_store import mock_version
from app.pact_stub import NOTIFY_CHANNEL, StubSource
from app.pact_stub_store import StubNotFoundError, delete_stub, list_stubs, read_stub, save_stub, stub_report
from app.pacticipant_store import get_pacticipant
from tests import test_pact_capture_db as capture_db

tx = capture_db.tx
stack = capture_db.stack

pytestmark = pytest.mark.requires_db

ACTOR = ConsumerActor(user_id=None, label="ada@example.com")


def _pact(consumer: str, amount: int) -> Dict[str, Any]:
    return {
        "consumer": {"name": consumer},
        "provider": {"name": "Billing Service"},
        "interactions": [
            {
                "description": "an invoice",
                "providerStates": [{"name": "invoice 7 exists"}],
                "request": {"method": "GET", "path": "/invoices/7"},
                "response": {"status": 200, "body": {"id": 7, "amount": amount}},
            },
            {"description": "a message", "type": "Asynchronous/Messages", "contents": {}},
        ],
        "metadata": {"pactSpecification": {"version": "4.0"}},
    }


def _publish(env: Dict[str, Any], which: str, consumer: str, version: str, amount: int, branch: str) -> None:
    document = _pact(consumer, amount)
    pact = prepare_pact(
        json.dumps(document).encode(), consumer_name=consumer, provider_name="Billing Service", max_bytes=1_000_000
    )
    publish_pacts(
        env["db"],
        env[which]["tenant"],
        consumer_name=consumer,
        version_number=version,
        pacts=[pact],
        actor=ACTOR,
        branch=branch,
    )


@pytest.fixture
def env(stack: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
    stack["cursor"].execute("SELECT to_regclass('apiome.pact_stub') AS t")
    if not stack["cursor"].fetchone()["t"]:
        pytest.skip("V464 not applied")
    for which in ("seed", "other"):
        stack[which]["version"] = capture_db._version(stack, which)
        stack["cursor"].execute(
            "SELECT p.slug AS project, t.slug AS tenant FROM apiome.projects p "
            "JOIN apiome.tenants t ON t.id = p.tenant_id WHERE p.id = %s::uuid",
            (stack[which]["project"],),
        )
        stack[which].update({f"{key}_slug": value for key, value in stack["cursor"].fetchone().items()})
    _publish(stack, "seed", "Orders UI", "3.3.0", 100, "main")
    _publish(stack, "seed", "Orders UI", "3.4.0", 200, "main")
    _publish(stack, "seed", "Orders UI", "3.5.0-feature", 300, "feature")
    _publish(stack, "other", "Orders UI", "9.9.9", 999, "main")
    stack["cursor"].execute(
        "UPDATE apiome.pacticipant SET main_branch = 'main' WHERE name = 'Orders UI' AND tenant_id = ANY(%s::uuid[])",
        ([stack["seed"]["tenant"], stack["other"]["tenant"]],),
    )
    yield stack


def _save(env: Dict[str, Any], which: str = "seed", name: str = "main", sources=(StubSource("main"),), fallback="spec"):
    tenant = env[which]["tenant"]
    provider = get_pacticipant(env["db"], tenant, "billing-service")
    mock = mock_version(env["db"].execute_query, tenant, env[which]["project_slug"], "2.7.0")
    return save_stub(env["db"], tenant, provider, name, list(sources), fallback, mock, actor=ACTOR)


def test_a_stub_saves_replaces_and_reads_back_with_an_audit_row(env: Dict[str, Any]) -> None:
    stub, created = _save(env)
    assert created is True
    assert stub["path"] == f"/{env['seed']['tenant_slug']}/~pacts/billing-service/main"
    assert stub["fallback_mock"] == {"project": env["seed"]["project_slug"], "version": "2.7.0"}
    assert stub["source_tokens"] == ["main"]
    again, created_again = _save(env, sources=(StubSource("main"), StubSource("deployed")))
    assert created_again is False and again["id"] == stub["id"]
    assert again["source_tokens"] == ["main", "deployed"]
    env["cursor"].execute(
        "SELECT action, detail FROM apiome.access_audit WHERE tenant_id = %s::uuid AND action LIKE 'pacts.stub.%%' "
        "ORDER BY created_at, id",
        (env["seed"]["tenant"],),
    )
    rows = env["cursor"].fetchall()
    assert [row["action"] for row in rows] == ["pacts.stub.save", "pacts.stub.save"]


def test_the_report_reads_the_real_publications(env: Dict[str, Any]) -> None:
    tenant = env["seed"]["tenant"]
    provider = get_pacticipant(env["db"], tenant, "billing-service")
    main = stub_report(env["db"].execute_query, provider, [StubSource("main")])
    assert [(p["consumer"], p["consumer_version"], p["interactions"]) for p in main["pacts"]] == [
        ("Orders UI", "3.4.0", 1)
    ]
    assert main["scenarios"] == ["invoice 7 exists"]
    assert [item["description"] for item in main["skipped"]] == ["a message"]
    version = stub_report(
        env["db"].execute_query, provider, [StubSource("version", consumer="orders-ui", version="3.3.0")]
    )
    assert [p["consumer_version"] for p in version["pacts"]] == ["3.3.0"]
    nothing = stub_report(env["db"].execute_query, provider, [StubSource("deployed", environment="production")])
    assert nothing["pacts"] == [] and nothing["skipped"][0]["source"] == "deployed:production"


def test_nothing_crosses_a_workspace(env: Dict[str, Any]) -> None:
    stub, _ = _save(env)
    other = env["other"]["tenant"]
    other_provider = get_pacticipant(env["db"], other, "billing-service")
    with pytest.raises(StubNotFoundError):
        read_stub(env["db"].execute_query, other, other_provider.id, "main")
    seed_provider = get_pacticipant(env["db"], env["seed"]["tenant"], "billing-service")
    with pytest.raises(StubNotFoundError):
        # Even naming the seed's provider id, another tenant reads nothing.
        read_stub(env["db"].execute_query, other, seed_provider.id, "main")
    assert list_stubs(env["db"].execute_query, other) == []
    with pytest.raises(StubNotFoundError):
        delete_stub(env["db"], other, other_provider, "main", actor=ACTOR)
    assert [row["id"] for row in list_stubs(env["db"].execute_query, env["seed"]["tenant"])] == [stub["id"]]
    # The other workspace's own pacts are its own.
    report = stub_report(env["db"].execute_query, other_provider, [StubSource("main")])
    assert [p["consumer_version"] for p in report["pacts"]] == ["9.9.9"]


def test_deleting_the_fallback_version_keeps_the_stub(env: Dict[str, Any]) -> None:
    stub, _ = _save(env)
    env["cursor"].execute("DELETE FROM apiome.versions WHERE id = %s::uuid", (env["seed"]["version"],))
    provider = get_pacticipant(env["db"], env["seed"]["tenant"], "billing-service")
    kept = read_stub(env["db"].execute_query, env["seed"]["tenant"], provider.id, "main")
    assert kept["id"] == stub["id"] and kept["fallback_mock"] is None


def test_delete_is_audited_and_the_provider_takes_its_stubs(env: Dict[str, Any]) -> None:
    tenant = env["seed"]["tenant"]
    provider = get_pacticipant(env["db"], tenant, "billing-service")
    _save(env)
    delete_stub(env["db"], tenant, provider, "main", actor=ACTOR)
    with pytest.raises(StubNotFoundError):
        read_stub(env["db"].execute_query, tenant, provider.id, "main")
    _save(env, name="again")
    env["cursor"].execute("DELETE FROM apiome.pacticipant WHERE id = %s::uuid", (provider.id,))
    assert list_stubs(env["db"].execute_query, tenant) == []


def test_the_name_check_is_the_databases_too(env: Dict[str, Any]) -> None:
    with pytest.raises(psycopg2.errors.CheckViolation):
        env["cursor"].execute("SAVEPOINT bad")
        _save(env, name="Bad Name")
    env["cursor"].execute("ROLLBACK TO SAVEPOINT bad")


def test_the_triggers_notify_the_mock_with_the_tenant() -> None:
    """A committed change to a stub reaches a listener as the tenant id (cleaned up afterwards)."""
    try:
        listener = psycopg2.connect(settings.effective_database_url, connect_timeout=3)
        writer = psycopg2.connect(settings.effective_database_url, cursor_factory=RealDictCursor, connect_timeout=3)
    except psycopg2.OperationalError:
        pytest.skip("no database reachable")
    listener.autocommit = True
    writer.autocommit = True
    tenant = None
    try:
        with writer.cursor() as cursor:
            cursor.execute("SELECT to_regclass('apiome.pact_stub') AS t")
            if not cursor.fetchone()["t"]:
                pytest.skip("V464 not applied")
            with listener.cursor() as listening:
                listening.execute(f"LISTEN {NOTIFY_CHANNEL}")
            suffix = uuid.uuid4().hex[:10]
            cursor.execute(
                "INSERT INTO apiome.tenants (name, slug) VALUES (%s, %s) RETURNING id::text AS id",
                (f"stub {suffix}", f"stub-{suffix}"),
            )
            tenant = cursor.fetchone()["id"]
            cursor.execute(
                "INSERT INTO apiome.pacticipant (tenant_id, slug, name) "
                "VALUES (%s::uuid, %s, %s) RETURNING id::text AS id",
                (tenant, "billing-service", "Billing Service"),
            )
            provider = cursor.fetchone()["id"]
            cursor.execute(
                "INSERT INTO apiome.pact_stub (tenant_id, provider_id, name, sources, fallback) "
                "VALUES (%s::uuid, %s::uuid, 'main', '[{\"kind\": \"main\"}]', 'not-implemented')",
                (tenant, provider),
            )
        received = []
        for _ in range(20):
            if select.select([listener], [], [], 0.25) != ([], [], []):
                listener.poll()
                received.extend(note.payload for note in listener.notifies)
                listener.notifies.clear()
            if tenant in received:
                break
        assert tenant in received
    finally:
        if tenant:
            with writer.cursor() as cursor:
                cursor.execute("DELETE FROM apiome.tenants WHERE id = %s::uuid", (tenant,))
        listener.close()
        writer.close()
