"""The agreement signing store — CAG-1.5 (#6979).

Reads and writes ``apiome.agreement_signature`` and ``agreement_signed_document`` (V484).

* **Signing follows approval.** A party signs the current version of an agreement in review once
  every required party has approved that version (``409 approvals_incomplete`` with the ``missing``
  parties otherwise; ``409 agreement_not_in_review`` in any other status).
* **A signature** records the party, the version, the signer (user, name, title, account), the time,
  the address the request came from and the acknowledgment text
  (:data:`app.agreement_signing_model.ACKNOWLEDGMENT_TEXT`). A workspace member signs on a party's
  behalf, and may sign for more than one party. Only a provider or a consumer signs
  (``422 party_does_not_sign`` for an observer, ``422 unknown_party`` for a name the agreement does
  not have); a party signs a version once (``409 already_signed``). The caller names the version it
  read and is :class:`AgreementPreconditionError` when a proposal has moved the agreement on.
* **The last signature activates.** In the same transaction as the signature that completes the
  set, the agreement moves ``in_review`` → ``active`` (an ``activate`` event), the signed PDF is
  rendered (:mod:`app.agreement_signed_pdf`) and stored with its SHA-256. Either all of it commits or
  none of it.
* **Signatures are immutable** (V484): nothing here updates or deletes one. They name a version, so
  a proposal — the next version — leaves the current version with none.

Reads take ``execute_query`` (``db.execute_query`` or a transaction cursor twin); the write takes ``db``.
"""

from __future__ import annotations

import ipaddress
from typing import Any, Dict, List, Optional

import psycopg2

from .agreement_negotiation_model import REQUIRED_ROLES, find_party
from .agreement_negotiation_store import (
    CODE_NOT_IN_REVIEW,
    CODE_UNKNOWN_PARTY,
    AgreementNegotiationError,
    read_approvals,
)
from .agreement_signed_pdf import render_signed_agreement_pdf, signed_pdf_sha256
from .agreement_signing_model import ACKNOWLEDGMENT_TEXT, AgreementSignBody, signature_status
from .agreement_store import (
    CODE_APPROVALS_INCOMPLETE,
    AgreementConflictError,
    AgreementNotFoundError,
    AgreementPreconditionError,
    ExecuteQuery,
    _cursor_query,
    _insert_event,
    _label,
    _lock,
    _set_status,
    _user_id,
    read_agreement,
    read_version,
)
from .consumer_contract_store import ConsumerActor

__all__ = [
    "CODE_ALREADY_SIGNED",
    "CODE_PARTY_DOES_NOT_SIGN",
    "CODE_SIGNED_DOCUMENT_NOT_FOUND",
    "SIGNATURE_HISTORY_LIMIT",
    "normalize_ip",
    "read_signatures",
    "read_signed_document",
    "sign_agreement",
]

CODE_ALREADY_SIGNED = "already_signed"
CODE_PARTY_DOES_NOT_SIGN = "party_does_not_sign"
CODE_SIGNED_DOCUMENT_NOT_FOUND = "signed_document_not_found"

#: The most signatures one read answers, newest version first (a fixed cap in SQL).
SIGNATURE_HISTORY_LIMIT = 1000

_SIGNATURE_COLUMNS = """
    s.id::text AS id, s.party, s.version, s.signer_name, s.signer_title, s.signer_label AS signer,
    s.signed_at, host(s.ip_address) AS ip_address, s.acknowledgment_text
"""


def normalize_ip(value: Optional[str]) -> Optional[str]:
    """An address as stored: canonical text, an IPv4-mapped IPv6 address as IPv4, ``None`` when it is not one.

    Args:
        value: What the request layer established as the caller's address.

    Returns:
        The address, or ``None`` — a signature is still recorded when the address is unknown.
    """
    try:
        address = ipaddress.ip_address(str(value or "").strip())
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return str(address.ipv4_mapped)
    return str(address)


def _signatures(
    execute_query: ExecuteQuery, tenant_id: str, agreement_id: str, version: Optional[int] = None
) -> List[Dict[str, Any]]:
    """The agreement's signatures, newest version first; of one version when ``version`` is given."""
    clauses = "s.tenant_id = %s::uuid AND s.agreement_id = %s::uuid"
    params: List[Any] = [tenant_id, agreement_id]
    if version is not None:
        clauses += " AND s.version = %s"
        params.append(version)
    params.append(SIGNATURE_HISTORY_LIMIT)
    rows = execute_query(
        f"SELECT {_SIGNATURE_COLUMNS} FROM apiome.agreement_signature s WHERE {clauses} "
        "ORDER BY s.version DESC, s.signed_at DESC, s.id DESC LIMIT %s",
        tuple(params),
    )
    return [dict(row) for row in rows]


def read_signatures(execute_query: ExecuteQuery, tenant_id: str, agreement_id: str) -> Dict[str, Any]:
    """An agreement's signing state: who signed the current version, every signature, the signed PDF.

    Args:
        execute_query: ``db.execute_query`` or a transaction twin.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.

    Returns:
        ``{status, version, can_sign, approvals_missing, complete, missing, parties, signatures,
        acknowledgment_text, signed_document}`` — the agreement's status and current version (once
        activated, the signed version: an auto-renewal's later versions are not signed again, CAG-2.3);
        ``can_sign``: it is in review and every required party approved the current version
        (``approvals_missing`` names those that have not); then
        :func:`app.agreement_signing_model.signature_status`; ``signatures``: every signature
        recorded (``{id, party, version, signer_name, signer_title, signer, signed_at, ip_address,
        acknowledgment_text}``), newest version first; ``acknowledgment_text``: what a signer agrees
        to now; ``signed_document``: ``{version, sha256, bytes, created_at}`` of the stored PDF, or
        ``None`` before activation.

    Raises:
        AgreementNotFoundError: No such agreement.
    """
    approvals = read_approvals(execute_query, tenant_id, agreement_id)
    version = int(approvals["version"])
    agreement = read_agreement(execute_query, tenant_id, agreement_id)
    signatures = _signatures(execute_query, tenant_id, agreement_id)
    documents = execute_query(
        "SELECT d.version, d.sha256, octet_length(d.content) AS bytes, d.created_at "
        "FROM apiome.agreement_signed_document d WHERE d.tenant_id = %s::uuid AND d.agreement_id = %s::uuid",
        (tenant_id, agreement_id),
    )
    in_review = approvals["status"] == "in_review"
    if documents and approvals["status"] not in ("draft", "in_review"):
        # CAG-2.3 (#6983): an auto-renewal writes the next version of an active agreement without new
        # signatures, so after activation the signing state is the one of the signed version.
        version = int(documents[0]["version"])
    return {
        "status": approvals["status"],
        "can_sign": in_review and bool(approvals["complete"]),
        "approvals_missing": list(approvals["missing"]) if in_review else [],
        **signature_status(agreement["parties"], signatures, version),
        "signatures": signatures,
        "acknowledgment_text": ACKNOWLEDGMENT_TEXT,
        "signed_document": dict(documents[0]) if documents else None,
    }


def _store_signed_document(cursor: Any, tenant_id: str, agreement_id: str, version: int) -> None:
    """Render the signed PDF of ``version`` and store it with its SHA-256 (the caller activated the agreement).

    The signature blocks follow the agreement's party order; the PDF's creation date is the last
    signature's time, so the same signatures always give the same bytes.
    """
    query = _cursor_query(cursor)
    agreement = read_agreement(query, tenant_id, agreement_id)
    snapshot = read_version(query, tenant_id, agreement_id, version)
    signatures = _signatures(query, tenant_id, agreement_id, version)
    order = {str(party["name"]).strip().casefold(): index for index, party in enumerate(agreement["parties"])}
    signatures.sort(key=lambda row: order.get(str(row["party"]).strip().casefold(), len(order)))
    pdf = render_signed_agreement_pdf(
        agreement,
        signatures,
        content_hash=snapshot["content_hash"],
        pinned_at=max(row["signed_at"] for row in signatures),
    )
    cursor.execute(
        "INSERT INTO apiome.agreement_signed_document (agreement_id, tenant_id, version, content, sha256) "
        "VALUES (%s::uuid, %s::uuid, %s, %s, %s)",
        (agreement_id, tenant_id, version, psycopg2.Binary(pdf), signed_pdf_sha256(pdf)),
    )


def sign_agreement(
    db: Any,
    tenant_id: str,
    agreement_id: str,
    signature: AgreementSignBody,
    *,
    actor: ConsumerActor,
    ip_address: Optional[str] = None,
) -> Dict[str, Any]:
    """Record a party's signature of the current version; the last required one activates the agreement.

    Args:
        db: The database (``_guarded_tx``).
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        signature: The validated signature block (the acknowledgment is accepted).
        actor: The workspace member signing on the party's behalf.
        ip_address: The address the request came from, when it could be established.

    Returns:
        The signing state after the signature (see :func:`read_signatures`); ``status`` is ``active``
        and ``signed_document`` is set when this signature completed the set.

    Raises:
        AgreementNotFoundError: No such agreement.
        AgreementConflictError: It is not in review (``agreement_not_in_review``), a required party
            has not approved the current version (``approvals_incomplete``, with
            ``details["missing"]``), or the party has signed this version already (``already_signed``).
        AgreementPreconditionError: ``signature.version`` is not the current version.
        AgreementNegotiationError: No party of that name (``unknown_party``), or it is an observer
            (``party_does_not_sign``).
    """

    def work(cursor: Any) -> Dict[str, Any]:
        locked = _lock(cursor, tenant_id, agreement_id)
        if locked["status"] != "in_review":
            raise AgreementConflictError(
                f"Only an agreement in review can be signed; this one is {locked['status']}.",
                code=CODE_NOT_IN_REVIEW,
                status=locked["status"],
            )
        current = int(locked["current_version"])
        if signature.version != current:
            raise AgreementPreconditionError(current)
        query = _cursor_query(cursor)
        state = read_signatures(query, tenant_id, agreement_id)
        if not state["can_sign"]:
            missing = state["approvals_missing"]
            raise AgreementConflictError(
                f"Version {current} is not approved by every required party; waiting for "
                f"{', '.join(missing)}. An agreement is signed once it is approved.",
                code=CODE_APPROVALS_INCOMPLETE,
                status=locked["status"],
                details={"missing": missing, "version": current},
            )
        agreement = read_agreement(query, tenant_id, agreement_id)
        found = find_party(agreement["parties"], signature.party)
        if found is None:
            raise AgreementNegotiationError(
                f"The agreement has no party named {signature.party!r}.", code=CODE_UNKNOWN_PARTY
            )
        if found.get("role") not in REQUIRED_ROLES:
            raise AgreementNegotiationError(
                f"{found['name']} is an observer; only providers and consumers sign.",
                code=CODE_PARTY_DOES_NOT_SIGN,
            )
        cursor.execute(
            """
            INSERT INTO apiome.agreement_signature
              (tenant_id, agreement_id, party, version, signer_user_id, signer_name, signer_title,
               signer_label, ip_address, acknowledgment_text)
            VALUES (%s::uuid, %s::uuid, %s, %s, %s::uuid, %s, %s, %s, %s::inet, %s)
            ON CONFLICT ON CONSTRAINT agreement_signature_once_key DO NOTHING
            RETURNING id
            """,
            (
                tenant_id,
                agreement_id,
                found["name"],
                current,
                _user_id(actor),
                signature.signer_name.strip(),
                (signature.signer_title or "").strip() or None,
                _label(actor),
                normalize_ip(ip_address),
                ACKNOWLEDGMENT_TEXT,
            ),
        )
        if cursor.fetchone() is None:
            raise AgreementConflictError(
                f"{found['name']} has already signed version {current}.",
                code=CODE_ALREADY_SIGNED,
                status=locked["status"],
            )
        _insert_event(
            cursor, tenant_id, agreement_id, "sign", "in_review", "in_review", current, actor, None, found["name"]
        )
        if read_signatures(query, tenant_id, agreement_id)["complete"]:
            _set_status(
                cursor,
                tenant_id,
                agreement_id,
                "activate",
                current,
                actor,
                f"Every required party signed version {current}.",
            )
            _store_signed_document(cursor, tenant_id, agreement_id, current)
        return read_signatures(query, tenant_id, agreement_id)

    return db._guarded_tx(work)


def read_signed_document(execute_query: ExecuteQuery, tenant_id: str, agreement_id: str) -> Dict[str, Any]:
    """The stored signed PDF of an agreement.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.

    Returns:
        ``{title, version, content, sha256, created_at}`` — ``content`` is the PDF's bytes.

    Raises:
        AgreementNotFoundError: No such agreement, or it has no signed document
            (``signed_document_not_found``): it was never activated by signatures.
    """
    agreement = read_agreement(execute_query, tenant_id, agreement_id)
    rows = execute_query(
        "SELECT d.version, d.content, d.sha256, d.created_at FROM apiome.agreement_signed_document d "
        "WHERE d.tenant_id = %s::uuid AND d.agreement_id = %s::uuid",
        (tenant_id, agreement_id),
    )
    if not rows:
        raise AgreementNotFoundError(
            "This agreement has no signed document; one is stored when every required party has signed.",
            code=CODE_SIGNED_DOCUMENT_NOT_FOUND,
        )
    row = dict(rows[0])
    return {
        "title": agreement["title"],
        "version": int(row["version"]),
        "content": bytes(row["content"]),
        "sha256": row["sha256"],
        "created_at": row["created_at"],
    }
