"""The shape of an agreement's negotiation — CAG-1.4 (#6978).

While an agreement is ``in_review`` its parties negotiate it:

* **Comments** — a comment is on one clause (``term_id``, a term's ``id``) or on the agreement as a
  whole, and may be answered (``parent_id``); a reply answers the comment that opened the thread, so
  threads are one level deep. Comments are append-only.
* **Proposals** — a proposed revision changes some fields of the agreement (the body is a ``PATCH``
  body plus a ``summary``) and is written as the next version. Approvals name a version, so a
  proposal resets them: nobody has approved the new version yet.
* **Approvals** — a workspace member records that a party approves the current version. The
  **required** parties are every provider and every consumer; an observer follows the agreement
  without obligations and does not approve. :func:`approval_status` says who has approved the
  current version and whether the agreement can be activated (every required party has).

This module holds the request bodies and the pure rules; :mod:`app.agreement_negotiation_store`
keeps the rows (apiome-db V483).
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence

from pydantic import Field, model_validator

from .agreement_model import AgreementPatchBody, _Strict

__all__ = [
    "MAX_COMMENT_BODY",
    "REQUIRED_ROLES",
    "AgreementApproveBody",
    "AgreementCommentBody",
    "AgreementProposeBody",
    "approval_status",
    "find_party",
    "required_parties",
]

#: The longest comment, in characters (V483 checks the same number).
MAX_COMMENT_BODY = 4000

#: The roles whose approval an activation needs.
REQUIRED_ROLES = ("provider", "consumer")


class AgreementCommentBody(_Strict):
    """The body of ``POST …/agreements/{id}/comments``."""

    body: str = Field(
        min_length=1,
        max_length=MAX_COMMENT_BODY,
        description="The comment, as plain text.",
        examples=["Can we raise the uptime target to 99.95%?"],
    )
    term_id: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=100,
        description="The `id` of the clause the comment is on; leave out to comment on the agreement as a whole.",
        examples=["term-1"],
    )
    parent_id: Optional[str] = Field(
        default=None,
        pattern=r"^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$",
        description="The comment this one answers (the one that opened the thread). A reply is on its thread's clause.",
        examples=["7f3f0c06-51a5-4d8c-9d3c-0d0a3e6f1b11"],
    )

    @model_validator(mode="after")
    def _check(self) -> "AgreementCommentBody":
        """Refuse a blank comment, and a reply that names a clause of its own."""
        if not self.body.strip():
            raise ValueError("body must not be blank")
        if self.parent_id and self.term_id:
            raise ValueError("a reply is on its thread's clause; send parent_id without term_id")
        return self


class AgreementProposeBody(AgreementPatchBody):
    """The body of ``POST …/agreements/{id}/propose``: the fields to change, and why.

    The fields are those of ``PATCH …/agreements/{id}``; only the ones sent change. ``terms`` is the
    whole new list.
    """

    summary: Optional[str] = Field(
        default=None,
        max_length=1000,
        description="What the proposal changes and why, kept on the `propose` event.",
        examples=["Raise the uptime target to 99.95% as discussed."],
    )

    @model_validator(mode="after")
    def _a_change(self) -> "AgreementProposeBody":
        """Refuse a proposal that carries a summary and nothing to change."""
        if not (self.model_fields_set - {"summary"}):
            raise ValueError("send at least one field to change")
        return self


class AgreementApproveBody(_Strict):
    """The body of ``POST …/agreements/{id}/approve``."""

    party: str = Field(
        min_length=1,
        max_length=200,
        description="The name of the party the approval is for: a provider or a consumer of the agreement.",
        examples=["Globex"],
    )
    version: Optional[int] = Field(
        default=None,
        ge=1,
        description=(
            "The version being approved. When it is no longer the current one the call is `412`, so nobody "
            "approves terms they have not read."
        ),
        examples=[3],
    )
    note: Optional[str] = Field(
        default=None, max_length=1000, description="A note kept with the approval.", examples=["Signed off by legal."]
    )


def _key(name: Any) -> str:
    """A party name as it is compared: trimmed, case-insensitive."""
    return str(name or "").strip().casefold()


def find_party(parties: Sequence[Mapping[str, Any]], name: str) -> Optional[Mapping[str, Any]]:
    """The party of this name (trimmed, case-insensitive), or ``None``.

    Args:
        parties: The agreement's parties.
        name: The name to look for.

    Returns:
        The party as the agreement holds it.
    """
    wanted = _key(name)
    for party in parties:
        if _key(party.get("name")) == wanted:
            return party
    return None


def required_parties(parties: Sequence[Mapping[str, Any]]) -> List[str]:
    """The names of the parties whose approval an activation needs, in the agreement's order.

    Args:
        parties: The agreement's parties.

    Returns:
        Every provider and consumer; observers are left out.
    """
    return [str(party["name"]) for party in parties if party.get("role") in REQUIRED_ROLES]


def approval_status(
    parties: Sequence[Mapping[str, Any]],
    approvals: Sequence[Mapping[str, Any]],
    version: int,
) -> Dict[str, Any]:
    """Who has approved the current version, and whether every required party has.

    Args:
        parties: The agreement's parties (``{name, role, …}``).
        approvals: Every approval of the agreement (``{party, version, note, actor, at}``), any order.
        version: The agreement's current version.

    Returns:
        ``{version, complete, missing, parties}`` — ``parties`` has one row per party, in the
        agreement's order: ``{party, role, required, approved, approved_by, approved_at, note,
        last_approved_version}``. ``approved`` is about the current version only;
        ``last_approved_version`` is the newest version the party ever approved (``None`` for
        never), so a row can say "approved version 2" after a proposal moved the agreement to 3.
        ``missing`` names the required parties that have not approved the current version, and
        ``complete`` is true when there are none.
    """
    current: Dict[str, Mapping[str, Any]] = {}
    last: Dict[str, int] = {}
    for approval in approvals:
        key = _key(approval.get("party"))
        number = int(approval["version"])
        if number == version:
            current[key] = approval
        if number > last.get(key, 0):
            last[key] = number
    rows: List[Dict[str, Any]] = []
    missing: List[str] = []
    for party in parties:
        key = _key(party.get("name"))
        required = party.get("role") in REQUIRED_ROLES
        approval = current.get(key)
        if required and approval is None:
            missing.append(str(party["name"]))
        rows.append(
            {
                "party": party["name"],
                "role": party.get("role"),
                "required": required,
                "approved": approval is not None,
                "approved_by": approval.get("actor") if approval else None,
                "approved_at": approval.get("at") if approval else None,
                "note": approval.get("note") if approval else None,
                "last_approved_version": last.get(key),
            }
        )
    return {"version": version, "complete": not missing, "missing": missing, "parties": rows}
