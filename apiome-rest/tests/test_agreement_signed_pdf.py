"""The signed PDF — CAG-1.5 (#6979): what it says, that it escapes, and that it is reproducible."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Dict, List

from app.agreement_signed_pdf import (
    clause_sentences,
    render_signed_agreement_pdf,
    signed_document_html,
    signed_pdf_sha256,
)
from app.agreement_signing_model import ACKNOWLEDGMENT_TEXT

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
UPTIME = {
    "id": "term-1",
    "type": "uptime",
    "metric": "uptime_percent",
    "target": 99.95,
    "window": "monthly",
    "breach_consequence": {"type": "credit", "credit_percent": 10},
    "exclusions": "Scheduled maintenance",
}


def _agreement(**overrides: Any) -> Dict[str, Any]:
    agreement = {
        "id": "00000000-0000-4000-8000-000000000001",
        "title": "Orders API SLA",
        "description": "Service levels for the Orders API.",
        "version": 3,
        "parties": [
            {"name": "Acme", "role": "provider", "organization": "acme.example"},
            {"name": "Globex", "role": "consumer"},
            {"name": "Auditor", "role": "observer"},
        ],
        "terms": [UPTIME],
        "effective_start": date(2027, 1, 1),
        "effective_end": None,
        "renewal_date": "2027-12-01",
        "legal_text": "First paragraph.\n\nSecond\nparagraph.",
    }
    agreement.update(overrides)
    return agreement


def _signatures() -> List[Dict[str, Any]]:
    return [
        {
            "party": "Acme",
            "signer_name": "Ada Lovelace",
            "signer_title": "VP Engineering",
            "signer": "ada@acme.example",
            "signed_at": NOW,
            "ip_address": "203.0.113.7",
            "acknowledgment_text": ACKNOWLEDGMENT_TEXT,
        },
        {
            "party": "Globex",
            "signer_name": "Bo Chen",
            "signer_title": None,
            "signer": None,
            "signed_at": NOW,
            "ip_address": None,
            "acknowledgment_text": ACKNOWLEDGMENT_TEXT,
        },
    ]


def test_clauses_read_as_the_preview_words_them() -> None:
    assert clause_sentences(UPTIME) == [
        "99.95% uptime measured monthly; breach triggers 10% service credit.",
        "Excluded from the measurement: Scheduled maintenance.",
    ]
    latency = {"type": "latency", "metric": "p95", "target": 1200, "window": "rolling_24h", "scope": "GET only"}
    assert clause_sentences({**latency, "breach_consequence": {"type": "notification"}}) == [
        "p95 latency under 1,200 ms measured over a rolling 24 hours; breach triggers a notification.",
        "Measurement: GET only.",
    ]
    cases = [
        ({"type": "error_rate", "metric": "error_percent", "target": 0.1}, "Error rate (4xx and 5xx) at most 0.1%"),
        ({"type": "error_rate", "metric": "server_error_percent", "target": 1}, "Server error rate (5xx) at most 1%"),
        ({"type": "rate_limit", "metric": "requests_per_minute", "target": 1000}, "Up to 1,000 requests per minute"),
        ({"type": "data_retention", "metric": "retention_days", "target": 0}, "Data not stored measured yearly;"),
        (
            {"type": "data_retention", "metric": "retention_days", "target": 1},
            "Data kept at most 1 day measured yearly, deleted",
        ),
        (
            {"type": "data_retention", "metric": "retention_days", "target": 30, "delete_on_termination": False},
            "Data kept at most 30 days measured yearly;",
        ),
    ]
    for term, start in cases:
        full = {**term, "window": "yearly", "breach_consequence": {"type": "termination"}}
        sentence = clause_sentences(full)[0]
        assert sentence.startswith(start), sentence
        assert sentence.endswith("breach triggers a right to terminate.")


def test_the_document_names_the_version_the_parties_the_terms_and_every_signature() -> None:
    html = signed_document_html(_agreement(), _signatures(), content_hash="ab" * 32)
    for expected in (
        "<h1>Orders API SLA</h1>",
        "version 3",
        "content SHA-256 " + "ab" * 32,
        "<b>Provider:</b> Acme (acme.example)",
        "<b>Consumer:</b> Globex",
        "<b>Observer:</b> Auditor",
        "in effect from 2027-01-01, with no end date, and is up for renewal on 2027-12-01.",
        "<h3>1. Uptime</h3>",
        "<h2>Terms and conditions</h2>",
        "<p>Second paragraph.</p>",
        "<h3>Acme</h3>",
        "<b>Signed by:</b> Ada Lovelace, VP Engineering",
        "<b>Account:</b> ada@acme.example",
        "<b>Signed at:</b> 2026-12-04 12:00:00 UTC",
        "<b>IP address:</b> 203.0.113.7",
        "<b>Signed by:</b> Bo Chen</p>",
        "<b>IP address:</b> not recorded",
    ):
        assert expected in html, expected
    assert html.count("authorized to sign it") == 2
    assert html.index("<h3>Acme</h3>") < html.index("<h3>Globex</h3>")


def test_an_agreement_without_terms_dates_or_legal_text_still_reads() -> None:
    bare = _agreement(terms=[], effective_start=None, renewal_date=None, legal_text=None, description=None)
    html = signed_document_html(bare, _signatures())
    assert "No service levels have been agreed." in html
    assert "This agreement has no effective dates." in html
    assert "Terms and conditions" not in html and "content SHA-256" not in html


def test_nothing_an_agreement_holds_is_markup() -> None:
    hostile = _agreement(title="<script>alert(1)</script>", legal_text="<img src=x> & more")
    signatures = _signatures()
    signatures[0]["signer_name"] = "<b>Mallory</b>"
    html = signed_document_html(hostile, signatures)
    assert "<script>" not in html and "<img" not in html and "<b>Mallory" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html and "&lt;b&gt;Mallory&lt;/b&gt;" in html


def test_the_pdf_is_a_pdf_and_the_same_inputs_give_the_same_bytes() -> None:
    first = render_signed_agreement_pdf(_agreement(), _signatures(), content_hash="ab" * 32, pinned_at=NOW)
    again = render_signed_agreement_pdf(_agreement(), _signatures(), content_hash="ab" * 32, pinned_at=NOW)
    assert first.startswith(b"%PDF-") and first == again
    digest = signed_pdf_sha256(first)
    assert len(digest) == 64 and digest == signed_pdf_sha256(again)

    other = _signatures()
    other[1]["signer_name"] = "Someone Else"
    changed = render_signed_agreement_pdf(_agreement(), other, content_hash="ab" * 32, pinned_at=NOW)
    assert signed_pdf_sha256(changed) != digest
    # Without a time the creation date is the epoch, not the wall clock.
    assert render_signed_agreement_pdf(_agreement(), _signatures()) == render_signed_agreement_pdf(
        _agreement(), _signatures()
    )
