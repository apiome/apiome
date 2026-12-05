"""The consent rules without a database — CAG-2.2 (#6982).

Pins the request bodies (trimming, URL checks, times), a grant's read status, the agreement's
aggregate status and the CSV audit-trail export.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.agreement_consent_model import (
    EXPORT_COLUMNS,
    MAX_EVIDENCE_URLS,
    ConsentGrantBody,
    ConsentRevokeBody,
    aggregate_status,
    expiring_soon,
    export_csv,
    grant_status,
)

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
CS = "c5000000-0000-4000-8000-000000000001"


def _body(**extra: object) -> ConsentGrantBody:
    """A valid grant body with ``extra`` fields over it."""
    return ConsentGrantBody.model_validate(
        {
            "class_schema_id": CS,
            "granting_party": "Northwind",
            "granting_party_kind": "organization",
            "collection_method": "explicit_opt_in",
            **extra,
        }
    )


def test_a_grant_body_trims_and_drops_blank_optionals() -> None:
    body = _body(granting_party="  Northwind  ", granting_party_reference="  ", note=" ok ")
    assert body.granting_party == "Northwind"
    assert body.granting_party_reference is None
    assert body.note == "ok"
    assert body.evidence_urls == []


@pytest.mark.parametrize("field", ["granting_party", "class_schema_id"])
def test_a_grant_body_refuses_blank_required_values(field: str) -> None:
    with pytest.raises(ValidationError):
        _body(**{field: "   "})


@pytest.mark.parametrize(
    "field,value",
    [("granting_party_kind", "person"), ("collection_method", "verbal"), ("surprise", 1)],
)
def test_a_grant_body_refuses_unknown_values_and_fields(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        _body(**{field: value})


def test_evidence_urls_are_http_links_kept_once() -> None:
    body = _body(evidence_urls=[" https://a.example/form.pdf ", "https://a.example/form.pdf", "http://b.example/x"])
    assert body.evidence_urls == ["https://a.example/form.pdf", "http://b.example/x"]


@pytest.mark.parametrize("url", ["javascript:alert(1)", "ftp://a.example/x", "https://", "not a url"])
def test_evidence_urls_refuse_anything_but_http(url: str) -> None:
    with pytest.raises(ValidationError):
        _body(evidence_urls=[url])


def test_evidence_urls_are_capped() -> None:
    urls = [f"https://a.example/{n}" for n in range(MAX_EVIDENCE_URLS + 1)]
    with pytest.raises(ValidationError):
        _body(evidence_urls=urls)


def test_check_times() -> None:
    assert _body().check_times(NOW) is None
    assert _body(granted_at=NOW - timedelta(days=1), expires_at=NOW + timedelta(days=365)).check_times(NOW) is None
    assert _body(granted_at=NOW + timedelta(hours=1)).check_times(NOW) == "granted_in_future"
    assert _body(granted_at=NOW + timedelta(minutes=2)).check_times(NOW) is None  # clock skew
    assert _body(granted_at=NOW, expires_at=NOW).check_times(NOW) == "expiry_before_grant"
    # Without granted_at the grant time is now.
    assert _body(expires_at=NOW - timedelta(days=1)).check_times(NOW) == "expiry_before_grant"
    # A naive time is UTC.
    assert _body(granted_at=datetime(2026, 12, 1), expires_at=datetime(2026, 12, 2)).check_times(NOW) is None


def test_a_revocation_needs_a_reason() -> None:
    assert ConsentRevokeBody(reason="  withdrawn  ").reason == "withdrawn"
    with pytest.raises(ValidationError):
        ConsentRevokeBody(reason="   ")
    with pytest.raises(ValidationError):
        ConsentRevokeBody.model_validate({})


def test_grant_status() -> None:
    assert grant_status(None, None, NOW) == "active"
    assert grant_status(None, NOW + timedelta(seconds=1), NOW) == "active"
    assert grant_status(None, NOW, NOW) == "expired"
    assert grant_status("revoked", NOW + timedelta(days=9), NOW) == "revoked"
    assert grant_status("expired", None, NOW) == "expired"


def test_expiring_soon() -> None:
    assert expiring_soon("active", NOW + timedelta(days=30), NOW)
    assert not expiring_soon("active", NOW + timedelta(days=31), NOW)
    assert not expiring_soon("active", None, NOW)
    assert not expiring_soon("revoked", NOW + timedelta(days=1), NOW)


@pytest.mark.parametrize(
    "total,consented,expected",
    [(0, 0, "no_data_sharing"), (3, 3, "all_consented"), (3, 1, "partial"), (3, 0, "missing")],
)
def test_aggregate_status(total: int, consented: int, expected: str) -> None:
    assert aggregate_status(total, consented) == expected


def test_export_csv_has_a_header_and_one_row_per_entry() -> None:
    entry = {
        "entry_id": "e1",
        "grant_id": "g1",
        "status": "active",
        "recorded_at": NOW,
        "granting_party": '=HYPERLINK("http://evil")',
        "evidence_urls": ["https://a.example/1", "https://a.example/2"],
        "expires_at": None,
    }
    rows = list(csv.reader(io.StringIO(export_csv([entry]))))
    assert rows[0] == list(EXPORT_COLUMNS)
    row = dict(zip(rows[0], rows[1]))
    assert row["recorded_at"] == "2026-12-04T12:00:00+00:00"
    assert row["evidence_urls"] == "https://a.example/1;https://a.example/2"
    assert row["expires_at"] == ""
    # A formula is defused for spreadsheets.
    assert row["granting_party"].startswith("'=")
    assert len(rows) == 2
