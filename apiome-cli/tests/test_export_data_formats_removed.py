"""``apiome export sql|parquet|iceberg|…`` after the data-platform formats were removed — SCP-4 (#8016).

Apiome covers APIs only, so the SQL DDL target (with its DBML, Prisma, Liquibase and Flyway outputs),
the Apache Arrow target (with its Parquet, BigQuery and Spark modes) and the Iceberg, ODCS, dbt and
Kafka Connect formats are gone from the REST registries. The CLI no longer maps ``sql`` / ``ddl`` /
``dbml`` / … onto ``sql-ddl`` or ``parquet`` / ``bigquery`` / ``spark`` onto ``arrow``, the ``--dialect``
option is gone, and a user who types one of those verbs is told the target was removed, not that the
format is unknown.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from apiome_cli.client.export_registry import (
    removed_export_target_notice,
    resolve_export_target,
    unknown_export_target_message,
)
from apiome_cli.exit_codes import EXIT_SUCCESS, EXIT_USAGE
from apiome_cli.main import app

runner = CliRunner()

_FIXTURES = Path(__file__).resolve().parent / "fixtures"
#: A live-shaped targets list that, like every registry now, has none of the removed targets.
_TARGETS = json.loads((_FIXTURES / "export-targets-asn1.json").read_text())

_PROJECT_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
_PROJECT = {"id": _PROJECT_ID, "name": "Orders", "slug": "orders", "enabled": True}
_BASE = "http://localhost:8000"
_TARGETS_URL = f"{_BASE}/v1/export/acme-corp/targets?artifact={_PROJECT_ID}&version=1.0.0"

#: Every removed verb with the words its error starts with.
_REMOVED = [
    ("sql", "SQL DDL (`sql-ddl`)"),
    ("sql-ddl", "SQL DDL (`sql-ddl`)"),
    ("ddl", "SQL DDL (`sql-ddl`)"),
    ("dbml", "DBML (`dbml`, the SQL DDL target's DBML output)"),
    ("prisma", "Prisma schema (`prisma`, the SQL DDL target's Prisma output)"),
    ("liquibase", "Liquibase changelog (`liquibase`, the SQL DDL target's Liquibase output)"),
    ("flyway", "Flyway migration (`flyway`, the SQL DDL target's Flyway output)"),
    ("arrow", "Apache Arrow (`arrow`)"),
    ("parquet", "Parquet (`parquet`, the Apache Arrow target's Parquet output)"),
    ("bigquery", "BigQuery schema (`bigquery`, the Apache Arrow target's BigQuery mode)"),
    ("spark", "Spark schema (`spark`, the Apache Arrow target's Spark mode)"),
    ("iceberg", "Apache Iceberg (`iceberg`)"),
    ("odcs", "Open Data Contract Standard (`odcs`)"),
    ("dbt", "dbt (`dbt`)"),
    ("kafka-connect", "Kafka Connect (`kafka-connect`)"),
]
_VERBS = [verb for verb, _label in _REMOVED]


@pytest.fixture
def api_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APIOME_API_KEY", "test-key")
    monkeypatch.setenv("APIOME_BASE_URL", _BASE)
    monkeypatch.setenv("APIOME_TENANT_ID", "acme-corp")


def _mock_lookup(httpx_mock: object) -> None:
    """Serve the project lookup and a targets list that has none of the removed targets."""
    httpx_mock.add_response(url=f"{_BASE}/v1/projects/acme-corp/by-slug/orders", json=_PROJECT)
    httpx_mock.add_response(url=_TARGETS_URL, json=_TARGETS)


@pytest.mark.parametrize("spelling", [*_VERBS, "SQL", "Parquet", "kafka_connect"])
def test_no_spelling_resolves_any_more(spelling: str) -> None:
    with pytest.raises(ValueError):
        resolve_export_target(spelling, _TARGETS["targets"])


@pytest.mark.parametrize(("spelling", "label"), [*_REMOVED, ("SQL", "SQL DDL (`sql-ddl`)"),
                                                 ("kafka_connect", "Kafka Connect (`kafka-connect`)")])
def test_the_error_names_the_removed_target(spelling: str, label: str) -> None:
    message = unknown_export_target_message(spelling, _TARGETS["targets"])
    assert message.startswith(f"{label} export is no longer supported: Apiome covers APIs only.")
    assert "Available targets:" in message


def test_the_notice_is_only_for_removed_targets() -> None:
    assert removed_export_target_notice(" Iceberg ") == (
        "Apache Iceberg (`iceberg`) export is no longer supported: Apiome covers APIs only."
    )
    assert removed_export_target_notice("openapi") is None
    assert removed_export_target_notice("nope") is None


@pytest.mark.usefixtures("api_key_env")
@pytest.mark.parametrize(("verb", "label"), _REMOVED)
def test_every_removed_verb_exits_with_a_usage_error_naming_the_removal(
    httpx_mock: object, tmp_path: Path, verb: str, label: str
) -> None:
    _mock_lookup(httpx_mock)
    out = tmp_path / "out"
    result = runner.invoke(app, ["export", verb, "orders", "--version", "1.0.0", "--out", str(out)])
    assert result.exit_code == EXIT_USAGE, result.output
    assert f"{label} export is no longer supported" in result.output
    assert not out.exists()
    # Nothing was submitted: only the project lookup and the targets list were read.
    assert [request.method for request in httpx_mock.get_requests()] == ["GET", "GET"]


@pytest.mark.usefixtures("api_key_env")
def test_the_removed_dialect_option_does_not_hide_the_removal(httpx_mock: object, tmp_path: Path) -> None:
    """A script still passing ``--dialect`` is told the SQL target is gone, not "No such option"."""
    _mock_lookup(httpx_mock)
    out = tmp_path / "schema.sql"
    result = runner.invoke(
        app, ["export", "sql", "orders", "--version", "1.0.0", "--out", str(out), "--dialect", "mysql"]
    )
    assert result.exit_code == EXIT_USAGE, result.output
    assert "SQL DDL (`sql-ddl`) export is no longer supported" in result.output
    assert "No such option" not in result.output
    assert not out.exists()


@pytest.mark.usefixtures("api_key_env")
def test_a_removed_target_in_the_targets_list_is_refused_by_name(httpx_mock: object, tmp_path: Path) -> None:
    """``--targets`` (one job, several targets) refuses a removed target the same way."""
    httpx_mock.add_response(url=f"{_BASE}/v1/projects/acme-corp/by-slug/orders", json=_PROJECT)
    httpx_mock.add_response(url=f"{_BASE}/v1/export/acme-corp/targets?artifact={_PROJECT_ID}", json=_TARGETS)
    result = runner.invoke(
        app, ["export", "asn1", "orders", "--targets", "parquet", "--out", str(tmp_path / "bundle.zip")]
    )
    assert result.exit_code == EXIT_USAGE, result.output
    assert "Parquet (`parquet`, the Apache Arrow target's Parquet output) export is no longer supported" in result.output


@pytest.mark.parametrize("verb", ["sql", "parquet", "iceberg"])
def test_the_help_of_a_removed_verb_says_it_was_removed(verb: str) -> None:
    result = runner.invoke(app, ["export", verb, "--help"])
    assert result.exit_code == EXIT_SUCCESS
    # The help text wraps, so compare it with its whitespace collapsed.
    assert "export is no longer supported" in " ".join(result.output.split())
    assert "--dialect" not in result.output


def test_a_kept_target_does_not_take_the_dialect_option() -> None:
    result = runner.invoke(app, ["export", "asn1", "orders", "--out", "x", "--dialect", "mysql"])
    assert result.exit_code == EXIT_USAGE
    assert "No such option" in result.output
