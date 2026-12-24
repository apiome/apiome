"""The mock's "is a public spec" decision is the database's one predicate (RDB-16, #7785)."""

from __future__ import annotations

from apiome_mock import spec_loader


def test_access_decision_calls_is_publicly_listed() -> None:
    """``is_public_spec`` comes from ``apiome.is_publicly_listed`` on the joined rows (V506)."""
    sql = spec_loader._RESOLVE_MOCK_ACCESS
    assert "apiome.is_publicly_listed(v, p, t) AS is_public_spec" in sql
    # The joins still bind the tenant row the predicate reads.
    assert "INNER JOIN apiome.tenants t ON t.id = p.tenant_id" in sql


def test_access_decision_no_longer_restates_the_predicate() -> None:
    """No inline copy left to drift from the views (#7581, #7637)."""
    sql = spec_loader._RESOLVE_MOCK_ACCESS
    assert "p.enabled IS TRUE" not in sql
    assert "v.enabled IS TRUE" not in sql
