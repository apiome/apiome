"""The shape of an agreement's signing — CAG-1.5 (#6979).

Once every required party has approved the current version of an agreement in review (CAG-1.4),
each of them signs it:

* **Click-to-sign.** A signed-in workspace member signs on a party's behalf: they give their name
  and title, tick the legal acknowledgment (:data:`ACKNOWLEDGMENT_TEXT`) and sign. This is consent
  capture, not a cryptographic signature.
* **Who signs.** The **required** parties are those whose approval is required: every provider and
  every consumer (:data:`app.agreement_negotiation_model.REQUIRED_ROLES`). An observer does not sign.
* **Signatures name a version.** A proposal writes the next version, which nobody has signed — as
  nobody has approved it. :func:`signature_status` says who has signed the current version and
  whether every required party has, which is when the agreement is activated.

This module holds the request body and the pure rules; :mod:`app.agreement_signing_store` keeps the
rows (apiome-db V484) and :mod:`app.agreement_signed_pdf` renders the signed document.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence

from pydantic import Field, model_validator

from .agreement_model import _Strict
from .agreement_negotiation_model import REQUIRED_ROLES, _key

__all__ = ["ACKNOWLEDGMENT_TEXT", "AgreementSignBody", "signature_status"]

#: The legal acknowledgment a signer ticks. It is stored with every signature, word for word, so a
#: later change of this text never rewrites what an earlier signer agreed to.
ACKNOWLEDGMENT_TEXT = (
    "I confirm that I have read this agreement, that I am authorized to sign it on behalf of the party "
    "named, and that selecting Sign agreement is my electronic signature, binding that party to its terms."
)


class AgreementSignBody(_Strict):
    """The body of ``POST …/agreements/{id}/sign``."""

    party: str = Field(
        min_length=1,
        max_length=200,
        description="The name of the party the signature is for: a provider or a consumer of the agreement.",
        examples=["Globex"],
    )
    version: int = Field(
        ge=1,
        description=(
            "The version being signed — the one the signer read. When it is no longer the current one the "
            "call is `412`, so nobody signs terms they have not read."
        ),
        examples=[3],
    )
    signer_name: str = Field(
        min_length=1,
        max_length=200,
        description="The signer's full name, as it appears in the signature block.",
        examples=["Ada Lovelace"],
    )
    signer_title: Optional[str] = Field(
        default=None,
        max_length=200,
        description="The signer's title at the party, e.g. `VP Engineering`.",
        examples=["VP Engineering"],
    )
    acknowledged: bool = Field(
        description=(
            "Must be `true`: the signer ticked the legal acknowledgment (`acknowledgment_text` of "
            "`GET …/signatures`). Anything else is `422`."
        ),
        examples=[True],
    )

    @model_validator(mode="after")
    def _check(self) -> "AgreementSignBody":
        """Refuse a blank name and a signature without the acknowledgment."""
        if not self.signer_name.strip():
            raise ValueError("signer_name must not be blank")
        if self.acknowledged is not True:
            raise ValueError("the legal acknowledgment must be accepted before signing")
        return self


def signature_status(
    parties: Sequence[Mapping[str, Any]],
    signatures: Sequence[Mapping[str, Any]],
    version: int,
) -> Dict[str, Any]:
    """Who has signed the current version, and whether every required party has.

    Args:
        parties: The agreement's parties (``{name, role, …}``).
        signatures: Signatures of the agreement (``{party, version, signer_name, signer_title,
            signed_at, …}``), any order; those of other versions are ignored.
        version: The agreement's current version.

    Returns:
        ``{version, complete, missing, parties}`` — ``parties`` has one row per party, in the
        agreement's order: ``{party, role, required, signed, signer_name, signer_title, signed_at}``.
        ``missing`` names the required parties that have not signed the current version, and
        ``complete`` is true when there are none.
    """
    current: Dict[str, Mapping[str, Any]] = {}
    for signature in signatures:
        if int(signature["version"]) == version:
            current[_key(signature.get("party"))] = signature
    rows: List[Dict[str, Any]] = []
    missing: List[str] = []
    for party in parties:
        required = party.get("role") in REQUIRED_ROLES
        signature = current.get(_key(party.get("name")))
        if required and signature is None:
            missing.append(str(party["name"]))
        rows.append(
            {
                "party": party["name"],
                "role": party.get("role"),
                "required": required,
                "signed": signature is not None,
                "signer_name": signature.get("signer_name") if signature else None,
                "signer_title": signature.get("signer_title") if signature else None,
                "signed_at": signature.get("signed_at") if signature else None,
            }
        )
    return {"version": version, "complete": not missing, "missing": missing, "parties": rows}
