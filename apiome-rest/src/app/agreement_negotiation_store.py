"""The agreement negotiation store — CAG-1.4 (#6978).

Reads and writes ``apiome.agreement_comment`` and ``agreement_approval`` (V483) and writes a proposed
revision as the next ``agreement_version``.

* **Only an agreement in review is negotiated.** Commenting, proposing and approving are refused
  with ``409 agreement_not_in_review`` in any other status; the reads work in every status, so the
  history stays readable after the agreement is activated.
* **Comments** are append-only. A comment names a clause by a term ``id`` of the current version
  (``422 unknown_term`` otherwise), or nothing for the agreement as a whole. A reply answers the
  comment that opened a thread (``422 reply_to_reply`` for a reply to a reply) and is on that
  thread's clause.
* **A proposal** is the next version (``propose`` event, ``in_review`` → ``in_review``). A proposal
  that changes nothing is ``422 no_changes``. Approvals name a version, so the new version starts
  with none — every party approves again.
* **An approval** records that a party approves the current version, and who recorded it: any
  workspace member who may edit agreements approves on a party's behalf. Only a provider or a
  consumer approves (``422 party_does_not_approve`` for an observer, ``422 unknown_party`` for a name
  the agreement does not have); a party approves a version once (``409 already_approved``).
* **Every write is one transaction** that locks the agreement row first, so a comment or an approval
  never lands on a version that a concurrent proposal has just replaced without the caller knowing:
  an approval may name the version it is for and is :class:`AgreementPreconditionError` when the
  agreement moved on.

The activation gate itself is :func:`app.agreement_store.transition_agreement`.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from pydantic import ValidationError

from .agreement_model import AgreementContent
from .agreement_negotiation_model import REQUIRED_ROLES, AgreementCommentBody, approval_status, find_party
from .agreement_store import (
    AgreementConflictError,
    AgreementNotFoundError,
    AgreementPreconditionError,
    ExecuteQuery,
    _cursor_query,
    _insert_event,
    _label,
    _lock,
    _user_id,
    _write_content,
    read_agreement,
)
from .consumer_contract_store import ConsumerActor
from .revision_deprecation import is_uuid_string

__all__ = [
    "APPROVAL_HISTORY_LIMIT",
    "CODE_ALREADY_APPROVED",
    "CODE_COMMENT_NOT_FOUND",
    "CODE_NOT_IN_REVIEW",
    "CODE_NO_CHANGES",
    "CODE_PARTY_DOES_NOT_APPROVE",
    "CODE_REPLY_TO_REPLY",
    "CODE_UNKNOWN_PARTY",
    "CODE_UNKNOWN_TERM",
    "AgreementNegotiationError",
    "add_comment",
    "approve_agreement",
    "list_comments",
    "participant_user_ids",
    "propose_revision",
    "read_approvals",
]

CODE_NOT_IN_REVIEW = "agreement_not_in_review"
CODE_COMMENT_NOT_FOUND = "agreement_comment_not_found"
CODE_UNKNOWN_TERM = "unknown_term"
CODE_REPLY_TO_REPLY = "reply_to_reply"
CODE_NO_CHANGES = "no_changes"
CODE_UNKNOWN_PARTY = "unknown_party"
CODE_PARTY_DOES_NOT_APPROVE = "party_does_not_approve"
CODE_ALREADY_APPROVED = "already_approved"

#: The most approvals one read of the approval state answers, newest first (a fixed cap in SQL).
APPROVAL_HISTORY_LIMIT = 1000


class AgreementNegotiationError(ValueError):
    """A negotiation request names something the agreement does not have, or changes nothing.

    Attributes:
        code: ``unknown_term``, ``reply_to_reply``, ``no_changes``, ``unknown_party`` or
            ``party_does_not_approve``.
    """

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


def _require_in_review(locked: Dict[str, Any], doing: str) -> None:
    """Refuse a negotiation write on an agreement that is not in review."""
    if locked["status"] != "in_review":
        raise AgreementConflictError(
            f"Only an agreement in review can be {doing}; this one is {locked['status']}.",
            code=CODE_NOT_IN_REVIEW,
            status=locked["status"],
        )


# -------------------------------------------------------------------------------------- comments

_COMMENT_COLUMNS = """
    c.id::text AS id, c.term_id, c.parent_id::text AS parent_id, c.version, c.body,
    c.author_label AS author, c.created_at
"""


def list_comments(
    execute_query: ExecuteQuery,
    tenant_id: str,
    agreement_id: str,
    *,
    limit: int,
    after: Optional[Tuple[Any, str]] = None,
    term_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """One page of an agreement's comments, oldest first (the order a discussion is read in).

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        limit: How many rows to read.
        after: ``(created_at, id)`` of the previous page's last comment.
        term_id: Keep only the comments on this clause (replies included).

    Returns:
        ``{id, term_id, parent_id, version, body, author, created_at}`` rows.

    Raises:
        AgreementNotFoundError: No such agreement.
    """
    read_agreement(execute_query, tenant_id, agreement_id)
    clauses = "c.tenant_id = %s::uuid AND c.agreement_id = %s::uuid"
    params: List[Any] = [tenant_id, agreement_id]
    if term_id is not None:
        clauses += " AND c.term_id = %s"
        params.append(term_id)
    if after is not None:
        clauses += " AND (c.created_at, c.id) > (%s, %s::uuid)"
        params.extend(after)
    params.append(limit)
    rows = execute_query(
        f"SELECT {_COMMENT_COLUMNS} FROM apiome.agreement_comment c WHERE {clauses} "
        "ORDER BY c.created_at, c.id LIMIT %s",
        tuple(params),
    )
    return [dict(row) for row in rows]


def add_comment(
    db: Any, tenant_id: str, agreement_id: str, comment: AgreementCommentBody, *, actor: ConsumerActor
) -> Dict[str, Any]:
    """Add a comment on a clause or the agreement, or a reply to a comment.

    Args:
        db: The database (``_guarded_tx``).
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        comment: The validated comment.
        actor: Who writes it.

    Returns:
        The comment (see :func:`list_comments`).

    Raises:
        AgreementNotFoundError: No such agreement, or no such comment to reply to
            (``agreement_comment_not_found``).
        AgreementConflictError: The agreement is not in review (``agreement_not_in_review``).
        AgreementNegotiationError: The clause is not one of the agreement's (``unknown_term``), or
            the comment replied to is itself a reply (``reply_to_reply``).
    """

    def work(cursor: Any) -> Dict[str, Any]:
        locked = _lock(cursor, tenant_id, agreement_id)
        _require_in_review(locked, "commented on")
        term_id = comment.term_id
        parent_id: Optional[str] = None
        if comment.parent_id:
            if not is_uuid_string(comment.parent_id):
                raise AgreementNotFoundError("Comment not found.", code=CODE_COMMENT_NOT_FOUND)
            cursor.execute(
                "SELECT id::text AS id, term_id, parent_id FROM apiome.agreement_comment "
                "WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid AND id = %s::uuid",
                (tenant_id, agreement_id, comment.parent_id),
            )
            parent = cursor.fetchone()
            if parent is None:
                raise AgreementNotFoundError("Comment not found.", code=CODE_COMMENT_NOT_FOUND)
            parent = dict(parent)
            if parent["parent_id"] is not None:
                raise AgreementNegotiationError(
                    "Reply to the comment that opened the thread, not to a reply.", code=CODE_REPLY_TO_REPLY
                )
            parent_id = parent["id"]
            term_id = parent["term_id"]
        elif term_id is not None:
            cursor.execute(
                "SELECT terms FROM apiome.agreement WHERE tenant_id = %s::uuid AND id = %s::uuid",
                (tenant_id, agreement_id),
            )
            terms = dict(cursor.fetchone())["terms"] or []
            if not any(term.get("id") == term_id for term in terms):
                raise AgreementNegotiationError(
                    f"The agreement has no clause with the id {term_id!r}.", code=CODE_UNKNOWN_TERM
                )
        cursor.execute(
            f"""
            INSERT INTO apiome.agreement_comment AS c
              (tenant_id, agreement_id, term_id, parent_id, version, body, author_id, author_label)
            VALUES (%s::uuid, %s::uuid, %s, %s::uuid, %s, %s, %s::uuid, %s)
            RETURNING {_COMMENT_COLUMNS}
            """,
            (
                tenant_id,
                agreement_id,
                term_id,
                parent_id,
                int(locked["current_version"]),
                comment.body.strip(),
                _user_id(actor),
                _label(actor),
            ),
        )
        return dict(cursor.fetchone())

    return db._guarded_tx(work)


# ------------------------------------------------------------------------------------- proposals


def _same_content(current: Dict[str, Any], content: AgreementContent) -> bool:
    """Whether ``content`` is the agreement's current content (so a proposal changes nothing).

    Both sides go through :meth:`AgreementContent.snapshot`, so a difference of form only (an unset
    optional field, a date as text) is not a change. Content stored before the current rules that no
    longer validates counts as different.
    """
    try:
        before = AgreementContent.model_validate(
            {
                "title": current["title"],
                "description": current.get("description"),
                "parties": current["parties"],
                "terms": current["terms"],
                "effective_start": current.get("effective_start"),
                "effective_end": current.get("effective_end"),
                "renewal_date": current.get("renewal_date"),
                "legal_text": current.get("legal_text"),
            }
        )
    except ValidationError:
        return False
    return before.snapshot() == content.snapshot()


def propose_revision(
    db: Any,
    tenant_id: str,
    agreement_id: str,
    content: AgreementContent,
    *,
    actor: ConsumerActor,
    expected_version: Optional[int] = None,
    summary: Optional[str] = None,
) -> Dict[str, Any]:
    """Write a proposed revision of an agreement in review as its next version.

    Approvals name the version they are for, so the new version has none: every required party
    approves again.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        content: The whole proposed content.
        actor: Who proposes it.
        expected_version: The version the proposal was based on; ``None`` skips the check.
        summary: What changes and why, kept on the ``propose`` event.

    Returns:
        The agreement at its new version.

    Raises:
        AgreementNotFoundError: No such agreement.
        AgreementConflictError: It is not in review (``agreement_not_in_review``).
        AgreementPreconditionError: ``expected_version`` is not the current version.
        AgreementNegotiationError: The proposal is the current content (``no_changes``).
    """

    def work(cursor: Any) -> Dict[str, Any]:
        locked = _lock(cursor, tenant_id, agreement_id)
        _require_in_review(locked, "revised by a proposal")
        current = int(locked["current_version"])
        if expected_version is not None and expected_version != current:
            raise AgreementPreconditionError(current)
        query = _cursor_query(cursor)
        if _same_content(read_agreement(query, tenant_id, agreement_id), content):
            raise AgreementNegotiationError("The proposal changes nothing.", code=CODE_NO_CHANGES)
        number = current + 1
        _write_content(cursor, tenant_id, agreement_id, number, content, actor)
        _insert_event(cursor, tenant_id, agreement_id, "propose", "in_review", "in_review", number, actor, summary)
        return read_agreement(query, tenant_id, agreement_id)

    return db._guarded_tx(work)


# ------------------------------------------------------------------------------------- approvals


def _approvals(execute_query: ExecuteQuery, tenant_id: str, agreement_id: str) -> List[Dict[str, Any]]:
    """The agreement's approvals, newest first, up to :data:`APPROVAL_HISTORY_LIMIT`."""
    rows = execute_query(
        "SELECT p.id::text AS id, p.party, p.version, p.note, p.actor_label AS actor, p.at "
        "FROM apiome.agreement_approval p WHERE p.tenant_id = %s::uuid AND p.agreement_id = %s::uuid "
        "ORDER BY p.version DESC, p.at DESC, p.id DESC LIMIT %s",
        (tenant_id, agreement_id, APPROVAL_HISTORY_LIMIT),
    )
    return [dict(row) for row in rows]


def read_approvals(execute_query: ExecuteQuery, tenant_id: str, agreement_id: str) -> Dict[str, Any]:
    """An agreement's approval state: who approved the current version, and every approval so far.

    Args:
        execute_query: ``db.execute_query`` or a transaction twin.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.

    Returns:
        ``{status, version, complete, missing, parties, history}`` — the agreement's status, then
        :func:`app.agreement_negotiation_model.approval_status`, then ``history``: every approval
        (``{id, party, version, note, actor, at}``), newest version first.

    Raises:
        AgreementNotFoundError: No such agreement.
    """
    agreement = read_agreement(execute_query, tenant_id, agreement_id)
    history = _approvals(execute_query, tenant_id, agreement_id)
    state = approval_status(agreement["parties"], history, int(agreement["version"]))
    return {"status": agreement["status"], **state, "history": history}


def approve_agreement(
    db: Any,
    tenant_id: str,
    agreement_id: str,
    party: str,
    *,
    actor: ConsumerActor,
    expected_version: Optional[int] = None,
    note: Optional[str] = None,
) -> Dict[str, Any]:
    """Record that a party approves the current version of an agreement in review.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        party: The approving party's name (trimmed, case-insensitive).
        actor: Who records the approval on the party's behalf.
        expected_version: The version being approved; ``None`` approves whatever is current.
        note: A note kept with the approval.

    Returns:
        The approval state after the approval (see :func:`read_approvals`).

    Raises:
        AgreementNotFoundError: No such agreement.
        AgreementConflictError: It is not in review (``agreement_not_in_review``), or the party has
            approved this version already (``already_approved``).
        AgreementPreconditionError: ``expected_version`` is not the current version.
        AgreementNegotiationError: No party of that name (``unknown_party``), or it is an observer
            (``party_does_not_approve``).
    """

    def work(cursor: Any) -> Dict[str, Any]:
        locked = _lock(cursor, tenant_id, agreement_id)
        _require_in_review(locked, "approved")
        current = int(locked["current_version"])
        if expected_version is not None and expected_version != current:
            raise AgreementPreconditionError(current)
        query = _cursor_query(cursor)
        agreement = read_agreement(query, tenant_id, agreement_id)
        found = find_party(agreement["parties"], party)
        if found is None:
            raise AgreementNegotiationError(f"The agreement has no party named {party!r}.", code=CODE_UNKNOWN_PARTY)
        if found.get("role") not in REQUIRED_ROLES:
            raise AgreementNegotiationError(
                f"{found['name']} is an observer; only providers and consumers approve.",
                code=CODE_PARTY_DOES_NOT_APPROVE,
            )
        cursor.execute(
            """
            INSERT INTO apiome.agreement_approval
              (tenant_id, agreement_id, party, version, note, actor_id, actor_label)
            VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s::uuid, %s)
            ON CONFLICT ON CONSTRAINT agreement_approval_once_key DO NOTHING
            RETURNING id
            """,
            (
                tenant_id,
                agreement_id,
                found["name"],
                current,
                (note or "").strip() or None,
                _user_id(actor),
                _label(actor),
            ),
        )
        if cursor.fetchone() is None:
            raise AgreementConflictError(
                f"{found['name']} has already approved version {current}.",
                code=CODE_ALREADY_APPROVED,
                status=locked["status"],
            )
        _insert_event(
            cursor, tenant_id, agreement_id, "approve", "in_review", "in_review", current, actor, note, found["name"]
        )
        return read_approvals(query, tenant_id, agreement_id)

    return db._guarded_tx(work)


# ---------------------------------------------------------------------------------- participants


def participant_user_ids(execute_query: ExecuteQuery, tenant_id: str, agreement_id: str) -> List[str]:
    """The workspace members who took part in an agreement — the people a negotiation email goes to.

    Whoever created or last edited it, wrote one of its versions, moved, approved or signed it
    (CAG-1.5), commented on it, recorded or revoked consent for it (CAG-2.2), or set its renewal,
    renewed it or opted out of its renewal (CAG-2.3), set how long its usage log is kept (CAG-2.4), or
    acknowledged a data recall or confirmed a deletion (CAG-2.5) — and is still an active member of the
    workspace.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The agreement's tenant.
        agreement_id: The agreement's id.

    Returns:
        Their user ids, sorted; empty for a malformed id.
    """
    if not is_uuid_string(str(agreement_id)):
        return []
    key = (tenant_id, agreement_id)
    rows = execute_query(
        """
        SELECT DISTINCT u.user_id::text AS user_id
        FROM (
            SELECT created_by AS user_id FROM apiome.agreement WHERE tenant_id = %s::uuid AND id = %s::uuid
            UNION
            SELECT updated_by FROM apiome.agreement WHERE tenant_id = %s::uuid AND id = %s::uuid
            UNION
            SELECT author_id FROM apiome.agreement_version WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid
            UNION
            SELECT actor_id FROM apiome.agreement_event WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid
            UNION
            SELECT author_id FROM apiome.agreement_comment WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid
            UNION
            SELECT actor_id FROM apiome.agreement_approval WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid
            UNION
            SELECT signer_user_id FROM apiome.agreement_signature
             WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid
            UNION
            SELECT actor_id FROM apiome.agreement_consent WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid
            UNION
            SELECT updated_by FROM apiome.agreement_renewal_config
             WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid
            UNION
            SELECT requested_by FROM apiome.agreement_renewal WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid
            UNION
            SELECT decided_by FROM apiome.agreement_renewal WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid
            UNION
            SELECT updated_by FROM apiome.agreement_usage_config
             WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid
            UNION
            SELECT acknowledged_by FROM apiome.agreement_recall_notice
             WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid
            UNION
            SELECT deletion_confirmed_by FROM apiome.agreement_recall_notice
             WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid
        ) AS u
        JOIN apiome.tenant_users tu
          ON tu.user_id = u.user_id AND tu.tenant_id = %s::uuid AND tu.status = 'active'
        WHERE u.user_id IS NOT NULL
        ORDER BY 1
        """,
        key * 14 + (tenant_id,),
    )
    return [str(row["user_id"]) for row in rows]
