"""Check one payload against a published, public version, anonymously — SCT-7.5 (#7416).

The public variant of SCT-2.5 (:mod:`app.contract_check_service`), behind Browse's **Check a
payload**. The engine is the same; what may be checked, and what the answer says, is narrower:

* **The version** is found by its slugs and must be published and public
  (:meth:`app.database.Database.get_public_version_source_projection`). Draft, private, deleted and
  unknown are one ``404``, so the route never confirms that a hidden version exists.
* **The document** is the one ``GET /v1/schema`` serves anonymously — *not* the members' document a
  workspace check reads, which also holds the operations marked ``x-private``.
* **The project's switch** (``projects.public_payload_check``): off is ``403``.
* **One exchange.** No batch, HAR, curl text, spec upload, ignore rules or base path. The profile is
  ``balanced`` and the reading ``provider``. The workspace's own ignore rules are not applied: their
  reasons are internal notes, and the reader asked about the published spec.
* **A hard time budget** (:mod:`app.bounded_validation`): out of time is ``413``, never part of an answer.
* **XML Schema** is not run (it starts a process); XML bodies are read through the OpenAPI ``xml`` object.

Nothing is stored. The report carries no id, coverage or other operation of the version.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Mapping, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .bounded_validation import ValidationBudgetError, bounded_validation
from .contract_check_service import (
    CODE_INPUT_UNREADABLE,
    CODE_LIMIT_EXCEEDED,
    CODE_OVER_TIME_BUDGET,
    CODE_REFERENCE_NOT_FOUND,
    CODE_REQUEST_INVALID,
    CODE_SPEC_UNREADABLE,
    CheckError,
    CheckSpec,
    check_exchanges,
)
from .contract_exchange import ExchangeParseError, parse_exchange_json
from .rendered_documents import KIND_OPENAPI, rendered_document

__all__ = [
    "CODE_PUBLIC_CHECK_DISABLED",
    "PublicCheckBody",
    "check_public_exchange",
    "find_public_version",
    "public_spec",
    "read_public_exchange",
]

#: The project's owner turned the check off.
CODE_PUBLIC_CHECK_DISABLED = "contracts-public-check-disabled"


class PublicCheckBody(BaseModel):
    """The body of the public check: one exchange."""

    model_config = ConfigDict(extra="forbid")

    exchange: Dict[str, Any] = Field(
        description=(
            "One exchange, as in an `apiome.contract.exchange/v1` document: a `request`, a `response` or both. "
            "`operation` (`operationId`, or `method` and `path`) names the operation when the request does not."
        )
    )


def find_public_version(database: Any, tenant_slug: str, project_slug: str, version_slug: str) -> Mapping[str, Any]:
    """Find the published, public version the URL names.

    Args:
        database: The database layer.
        tenant_slug: The organization's slug.
        project_slug: The project's slug.
        version_slug: The version's label.

    Returns:
        The version's public projection.

    Raises:
        CheckError: 404 when no published, public version matches; 403
            ``contracts-public-check-disabled`` when the project's switch is off.
    """
    row: Optional[Mapping[str, Any]] = database.get_public_version_source_projection(
        tenant_slug, project_slug, version_slug
    )
    if row is None:
        raise CheckError(404, CODE_REFERENCE_NOT_FOUND, "No published public version matches this address.")
    # Anything but an explicit `true` is off, so a row without the column never opens the check.
    if row.get("public_payload_check") is not True:
        raise CheckError(403, CODE_PUBLIC_CHECK_DISABLED, "The publisher of this API has turned off Check a payload.")
    return row


def public_spec(database: Any, row: Mapping[str, Any], tenant_slug: str) -> CheckSpec:
    """The published document of a public version, as anonymous readers see it.

    Args:
        database: The database layer.
        row: The version, from :func:`find_public_version`.
        tenant_slug: The organization's slug, for the report's reference.

    Returns:
        The spec; its coordinates hold slugs only.

    Raises:
        CheckError: 422 ``contracts-check-spec-unreadable`` when the version has no HTTP operations.
    """
    rendered = rendered_document(
        str(row["version_record_id"]), KIND_OPENAPI, tenant_id=str(row["tenant_id"]), database=database
    )
    document = rendered.json() if rendered is not None else None
    if not isinstance(document, Mapping) or not isinstance(document.get("paths"), Mapping) or not document["paths"]:
        raise CheckError(
            422,
            CODE_SPEC_UNREADABLE,
            "This version declares no HTTP operations, so there is nothing to check a payload against.",
        )
    project, label = row.get("project_slug"), row.get("version_label")
    return CheckSpec(
        ref=f"project/{project}/{label}",
        document=document,
        coordinates={"kind": "project", "tenantSlug": tenant_slug, "artifactSlug": project, "versionLabel": label},
    )


def read_public_exchange(data: bytes) -> Dict[str, Any]:
    """Read the request body into one canonical exchange.

    Args:
        data: The body bytes (already within the public limit).

    Returns:
        The exchange.

    Raises:
        CheckError: 422 ``contracts-check-request-invalid`` for a body of another shape (a batch
            included) or ``contracts-check-input-unreadable`` for an exchange the reader refuses; 413
            ``contracts-check-limit-exceeded`` for a body inside it that is too large.
    """
    try:
        body = PublicCheckBody.model_validate(json.loads(data.decode("utf-8")))
        document = parse_exchange_json(json.dumps([body.exchange]))
    except ValidationError as exc:
        first = exc.errors()[0]
        location = ".".join(str(part) for part in first.get("loc", ())) or "body"
        raise CheckError(
            422, CODE_REQUEST_INVALID, f"{location}: {first.get('msg', 'invalid')}", location=location
        ) from exc
    except ExchangeParseError as exc:
        status, code = (413, CODE_LIMIT_EXCEEDED) if exc.code == "LIMIT_EXCEEDED" else (422, CODE_INPUT_UNREADABLE)
        raise CheckError(status, code, str(exc), reason=exc.code, location=exc.location) from exc
    except RecursionError as exc:
        raise CheckError(422, CODE_REQUEST_INVALID, "The request body is nested too deeply.") from exc
    except ValueError as exc:  # not UTF-8, or not JSON
        raise CheckError(422, CODE_REQUEST_INVALID, "The request body is not JSON.") from exc
    return dict(document["exchanges"][0])


def check_public_exchange(
    spec: CheckSpec, exchange: Mapping[str, Any], *, time_budget_seconds: float
) -> Dict[str, Any]:
    """Check one exchange and answer the public part of the report.

    Args:
        spec: The published document, from :func:`public_spec`.
        exchange: The exchange, from :func:`read_public_exchange`.
        time_budget_seconds: How long schema validation may take.

    Returns:
        The report of SCT-2.5 without ``summary``, ``coverage``, ``expiredIgnores`` and ``basePath``.

    Raises:
        CheckError: 413 ``contracts-check-over-time-budget`` when the budget ran out; 422 for a
            payload nested too deeply to check.
    """
    over_time = CheckError(
        413,
        CODE_OVER_TIME_BUDGET,
        f"This payload was not checked within {time_budget_seconds:g} seconds; try a smaller one.",
    )
    with bounded_validation(time_budget_seconds) as budget:
        try:
            report = check_exchanges(spec, [exchange])
        except ValidationBudgetError as exc:
            raise over_time from exc
        except RecursionError as exc:
            raise CheckError(422, CODE_REQUEST_INVALID, "The payload is nested too deeply to check.") from exc
    if budget.expired:
        raise over_time
    return {key: report[key] for key in ("format", "spec", "profile", "mode", "verdict", "exchanges")}
