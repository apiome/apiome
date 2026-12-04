"""Render a signed agreement as a PDF — CAG-1.5 (#6979).

When the last required party signs, :mod:`app.agreement_signing_store` activates the agreement and
stores this document: the version that was signed (title, parties, dates, service levels and legal
text, worded as the **Preview** tab words them) followed by a **Signatures** section with one block
per signature — the party, the signer's name, title and account, when and from which address they
signed, and the acknowledgment they ticked.

The pipeline is the one :mod:`app.change_report_pdf` uses: HTML laid out by ``fpdf2`` with the
bundled DejaVu fonts, no system package. Every value is HTML-escaped, so nothing an agreement holds
is interpreted as markup. The document's creation date is pinned to the time the caller passes (the
last signature), so the same inputs always give the same bytes and the stored SHA-256 identifies the
document.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timezone
from html import escape
from typing import Any, List, Mapping, Optional, Sequence

from fpdf import FPDF
from fpdf.fonts import FontFace

from .change_report_pdf import _BODY_FAMILY, _BODY_SIZE_PT, _INK, _MARGIN_MM, FONT_DIR

__all__ = ["clause_sentences", "render_signed_agreement_pdf", "signed_document_html", "signed_pdf_sha256"]

_ROLE_TITLES = (("provider", "Provider"), ("consumer", "Consumer"), ("observer", "Observer"))
_TYPE_LABELS = {
    "uptime": "Uptime",
    "latency": "Response latency",
    "error_rate": "Error rate",
    "rate_limit": "Rate limit",
    "data_retention": "Data retention",
}
_WINDOW_PHRASES = {
    "rolling_24h": "over a rolling 24 hours",
    "monthly": "monthly",
    "quarterly": "quarterly",
    "yearly": "yearly",
}


def _number(value: Any) -> str:
    """A number as the screens show it: thousands separators, at most four decimals, no trailing zeros."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    text = f"{number:,.4f}".rstrip("0").rstrip(".")
    return text or "0"


def _sentence(text: str) -> str:
    """A sentence from a phrase: capital first letter (a percentile keeps its ``p``), full stop."""
    trimmed = text.strip()
    if not trimmed:
        return ""
    is_percentile = len(trimmed) > 1 and trimmed[0] == "p" and trimmed[1].isdigit()
    body = trimmed if is_percentile else trimmed[0].upper() + trimmed[1:]
    return body if body[-1] in ".!?" else f"{body}."


def _summary(term: Mapping[str, Any]) -> str:
    """One clause as a phrase, worded as the Preview tab words it (``summarizeTerm`` in apiome-ui)."""
    value = _number(term.get("target"))
    metric = str(term.get("metric") or "")
    kind = term.get("type")
    after = ""
    if kind == "uptime":
        what = f"{value}% uptime"
    elif kind == "latency":
        what = f"{metric} latency under {value} ms"
    elif kind == "error_rate":
        name = "error rate (4xx and 5xx)" if metric == "error_percent" else "server error rate (5xx)"
        what = f"{name} at most {value}%"
    elif kind == "rate_limit":
        what = f"up to {value} {metric.replace('requests_per_', 'requests per ')}"
    elif kind == "data_retention":
        target = term.get("target") or 0
        if target == 0:
            what = "data not stored"
        else:
            what = f"data kept at most {value} {'day' if target == 1 else 'days'}"
            if term.get("delete_on_termination") is not False:
                after = ", deleted when the agreement ends"
    else:
        what = f"{metric} {value}".strip()
    breach = term.get("breach_consequence") or {}
    if breach.get("type") == "credit":
        consequence = f"{_number(breach.get('credit_percent'))}% service credit"
    elif breach.get("type") == "termination":
        consequence = "a right to terminate"
    else:
        consequence = "a notification"
    window = _WINDOW_PHRASES.get(str(term.get("window")), str(term.get("window") or ""))
    return f"{what} measured {window}{after}; breach triggers {consequence}"


def clause_sentences(term: Mapping[str, Any]) -> List[str]:
    """The sentences of one clause, in reading order.

    Args:
        term: The clause as the agreement stores it.

    Returns:
        Its summary, then what is measured, the exclusions and its own description, when it has them.
    """
    lines = [_sentence(_summary(term))]
    if str(term.get("scope") or "").strip():
        lines.append(_sentence(f"Measurement: {term['scope']}"))
    if str(term.get("exclusions") or "").strip():
        lines.append(_sentence(f"Excluded from the measurement: {term['exclusions']}"))
    if str(term.get("description") or "").strip():
        lines.append(_sentence(str(term["description"])))
    return lines


def _day(value: Any) -> Optional[str]:
    """A date as ISO text, ``None`` when there is none."""
    if value is None or value == "":
        return None
    return value.isoformat() if isinstance(value, date) else str(value)


def _effective_sentence(agreement: Mapping[str, Any]) -> str:
    """When the agreement is in effect, in words."""
    start, end = _day(agreement.get("effective_start")), _day(agreement.get("effective_end"))
    renewal = _day(agreement.get("renewal_date"))
    if start and end:
        text = f"This agreement is in effect from {start} to {end}"
    elif start:
        text = f"This agreement is in effect from {start}, with no end date"
    elif end:
        text = f"This agreement is in effect until {end}"
    else:
        text = "This agreement has no effective dates"
    return f"{text}{f', and is up for renewal on {renewal}' if renewal else ''}."


def _utc(value: Any) -> str:
    """A signing time as ``2026-12-04 12:00:00 UTC``."""
    if isinstance(value, datetime):
        aware = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return aware.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    return str(value or "")


def _p(text: str) -> str:
    """One escaped paragraph."""
    return f"<p>{escape(text)}</p>"


def signed_document_html(
    agreement: Mapping[str, Any],
    signatures: Sequence[Mapping[str, Any]],
    *,
    content_hash: Optional[str] = None,
) -> str:
    """The signed agreement as the HTML the PDF is laid out from.

    Args:
        agreement: The agreement at the signed version (``{id, title, description, parties, terms,
            effective_start, effective_end, renewal_date, legal_text, version}``).
        signatures: The signatures of that version, in the order to print them (``{party,
            signer_name, signer_title, signer, signed_at, ip_address, acknowledgment_text}``).
        content_hash: The SHA-256 of the signed version's content, printed so the document can be
            matched to the version record.

    Returns:
        An HTML fragment in which every value is escaped.
    """
    parties = list(agreement.get("parties") or [])
    parts: List[str] = [f"<h1>{escape(str(agreement.get('title') or 'Agreement'))}</h1>"]
    if str(agreement.get("description") or "").strip():
        parts.append(_p(str(agreement["description"])))
    reference = f"Agreement {agreement.get('id')} · version {agreement.get('version')}"
    if content_hash:
        reference += f" · content SHA-256 {content_hash}"
    parts.append(_p(reference))

    parts.append("<h2>Parties</h2>")
    for role, title in _ROLE_TITLES:
        names = [
            f"{party.get('name')} ({party['organization']})" if party.get("organization") else str(party.get("name"))
            for party in parties
            if party.get("role") == role
        ]
        if names:
            parts.append(f"<p><b>{title}:</b> {escape('; '.join(names))}</p>")
    parts.append(_p(_effective_sentence(agreement)))

    parts.append("<h2>Service levels</h2>")
    terms = list(agreement.get("terms") or [])
    if not terms:
        parts.append(_p("No service levels have been agreed."))
    for index, term in enumerate(terms, start=1):
        heading = str(term.get("title") or "").strip() or _TYPE_LABELS.get(str(term.get("type")), str(term.get("type")))
        parts.append(f"<h3>{index}. {escape(heading)}</h3>")
        parts.append(_p(" ".join(clause_sentences(term))))

    paragraphs = [block.strip() for block in str(agreement.get("legal_text") or "").split("\n\n") if block.strip()]
    if paragraphs:
        parts.append("<h2>Terms and conditions</h2>")
        parts.extend(_p(" ".join(paragraph.split())) for paragraph in paragraphs)

    parts.append("<h2>Signatures</h2>")
    parts.append(
        _p("Each party signed electronically by ticking the acknowledgment below and selecting Sign agreement.")
    )
    for signature in signatures:
        parts.append(f"<h3>{escape(str(signature.get('party')))}</h3>")
        signer = str(signature.get("signer_name") or "")
        if signature.get("signer_title"):
            signer += f", {signature['signer_title']}"
        lines = [("Signed by", signer)]
        if signature.get("signer"):
            lines.append(("Account", str(signature["signer"])))
        lines.append(("Signed at", _utc(signature.get("signed_at"))))
        lines.append(("IP address", str(signature.get("ip_address") or "not recorded")))
        lines.append(("Acknowledgment", str(signature.get("acknowledgment_text") or "")))
        parts.extend(f"<p><b>{label}:</b> {escape(value)}</p>" for label, value in lines)
    return "\n".join(parts)


def render_signed_agreement_pdf(
    agreement: Mapping[str, Any],
    signatures: Sequence[Mapping[str, Any]],
    *,
    content_hash: Optional[str] = None,
    pinned_at: Optional[datetime] = None,
) -> bytes:
    """Render the signed agreement to PDF bytes.

    Args:
        agreement: The agreement at the signed version (see :func:`signed_document_html`).
        signatures: The signatures of that version, in the order to print them.
        content_hash: The SHA-256 of the signed version's content.
        pinned_at: The time of the last signature; pins the PDF's creation date so the same inputs
            always give the same bytes. The Unix epoch when ``None``.

    Returns:
        The PDF document.
    """
    pinned = pinned_at or datetime(1970, 1, 1, tzinfo=timezone.utc)
    if pinned.tzinfo is None:
        pinned = pinned.replace(tzinfo=timezone.utc)

    pdf = FPDF(format="A4")
    pdf.set_margins(_MARGIN_MM, _MARGIN_MM, _MARGIN_MM)
    pdf.set_auto_page_break(auto=True, margin=_MARGIN_MM)
    regular = str(FONT_DIR / "DejaVuSans.ttf")
    bold = str(FONT_DIR / "DejaVuSans-Bold.ttf")
    pdf.add_font(_BODY_FAMILY, "", regular)
    pdf.add_font(_BODY_FAMILY, "B", bold)
    # No oblique face is bundled: emphasis falls back to the upright faces.
    pdf.add_font(_BODY_FAMILY, "I", regular)
    pdf.add_font(_BODY_FAMILY, "BI", bold)

    pdf.set_title(f"{agreement.get('title') or 'Agreement'} (signed, version {agreement.get('version')})")
    pdf.set_creator("Apiome")
    pdf.set_creation_date(pinned.astimezone(timezone.utc))
    pdf.add_page()
    pdf.set_font(_BODY_FAMILY, size=_BODY_SIZE_PT)
    pdf.write_html(
        signed_document_html(agreement, signatures, content_hash=content_hash),
        font_family=_BODY_FAMILY,
        tag_styles={
            "h1": FontFace(color=_INK, size_pt=20),
            "h2": FontFace(color=_INK, size_pt=15),
            "h3": FontFace(color=_INK, size_pt=12),
        },
    )
    return bytes(pdf.output())


def signed_pdf_sha256(pdf: bytes) -> str:
    """The SHA-256 of a signed PDF as lowercase hex — the value stored with it.

    Args:
        pdf: The PDF document.

    Returns:
        64 lowercase hex characters.
    """
    return hashlib.sha256(pdf).hexdigest()
