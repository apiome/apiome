"""Check one payload against a published, public version, anonymously — SCT-7.5 (#7416).

The public variant of SCT-2.5 (:mod:`app.contract_check_service`), behind Browse's **Check a
payload**. The engine is the same; what may be checked, and what the answer says, is narrower:

* **The version** is found by its slugs and must be published and public
  (:meth:`app.database.Database.get_public_version_source_projection`). Draft, private, deleted and
  unknown are one ``404``, so the route never confirms that a hidden version exists.
* **The document** is the one ``GET /v1/schema`` serves anonymously — *not* the members' document a
  workspace check reads, which also holds the operations marked ``x-private``.
* **The project's switch** (``projects.public_payload_check``): off is ``403``.
* **One exchange, or one payload for a schema** (SCT-9.11, #7486). No batch, HAR, curl text, spec upload,
  ignore rules or base path. The profile is ``balanced`` and the reading ``provider``. The workspace's own
  ignore rules are not applied: their reasons are internal notes, and the reader asked about the published
  spec. A payload is checked against a schema of an OpenAPI version only: the document a version of another
  format is shown as can drop what its author wrote, and an answer from it could read passed when it is not.
* **A hard time budget** (:mod:`app.bounded_validation`): out of time is ``413``, never part of an answer.
* **XML Schema** is not run (it starts a process); XML bodies are read through the OpenAPI ``xml`` object.

Nothing is stored. The report carries no id, coverage or other operation of the version.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Mapping, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .bounded_validation import ValidationBudgetError, bounded_validation
from .contract_check_policy import CheckPolicy
from .contract_check_response import PROVIDER
from .contract_check_schema import SchemaChecker
from .contract_check_service import (
    CODE_INPUT_UNREADABLE,
    CODE_LIMIT_EXCEEDED,
    CODE_OVER_TIME_BUDGET,
    CODE_REFERENCE_NOT_FOUND,
    CODE_REQUEST_INVALID,
    CODE_SPEC_UNREADABLE,
    REPORT_FORMAT,
    CheckError,
    CheckSpec,
    check_exchanges,
)
from .contract_exchange import ExchangeParseError, parse_exchange_json
from .contract_payload import is_payload, parse_payload
from .export_source import is_decomposed_openapi
from .openapi_spec_schema import is_openapi_document
from .rendered_documents import KIND_OPENAPI, rendered_document
from .schema_check_service import payload_entry

__all__ = [
    "CODE_PUBLIC_CHECK_DISABLED",
    "PublicCheckBody",
    "check_public_input",
    "find_public_version",
    "public_spec",
    "read_public_input",
]

#: The project's owner turned the check off.
CODE_PUBLIC_CHECK_DISABLED = "contracts-public-check-disabled"


class PublicCheckBody(BaseModel):
    """The body of the public check: one exchange, or one payload for a schema."""

    model_config = ConfigDict(extra="forbid")

    exchange: Optional[Dict[str, Any]] = Field(
        default=None,
        description=(
            "One exchange, as in an `apiome.contract.exchange/v1` document: a `request`, a `response` or both. "
            "`operation` (`operationId`, or `method` and `path`) names the operation when the request does not."
        ),
    )
    payload: Optional[Dict[str, Any]] = Field(
        default=None,
        description=(
            "Instead of `exchange`, one `apiome.contract.payload/v1` document: a payload and the schema it is "
            "checked against. `schema` is a component schema's name, or the JSON Pointer of a schema in the "
            "document; `body` holds the payload as `json`, `text` or `base64`."
        ),
    )

    @model_validator(mode="after")
    def _exactly_one(self) -> "PublicCheckBody":
        """Refuse a body with both inputs, or neither."""
        if (self.exchange is None) == (self.payload is None):
            raise ValueError("send exactly one of exchange and payload")
        return self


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


def public_spec(database: Any, row: Mapping[str, Any], tenant_slug: str, *, for_payload: bool = False) -> CheckSpec:
    """The published document of a public version, as anonymous readers see it.

    Args:
        database: The database layer.
        row: The version, from :func:`find_public_version`.
        tenant_slug: The organization's slug, for the report's reference.
        for_payload: Whether a payload is checked against a schema: the version then needs to be OpenAPI,
            and needs no operations.

    Returns:
        The spec; its coordinates hold slugs only.

    Raises:
        CheckError: 422 ``contracts-check-spec-unreadable`` when the version has no HTTP operations or,
            with ``for_payload``, is not OpenAPI.
    """
    rendered = rendered_document(
        str(row["version_record_id"]), KIND_OPENAPI, tenant_id=str(row["tenant_id"]), database=database
    )
    document = rendered.json() if rendered is not None else None
    if for_payload:
        if not is_decomposed_openapi(row.get("source_format")) or not is_openapi_document(document):
            raise CheckError(
                422,
                CODE_SPEC_UNREADABLE,
                "This version is not an OpenAPI document, so a payload cannot be checked against its schemas here.",
            )
    elif not isinstance(document, Mapping) or not isinstance(document.get("paths"), Mapping) or not document["paths"]:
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


def read_public_input(data: bytes) -> Dict[str, Any]:
    """Read the request body into one canonical exchange or payload document.

    Args:
        data: The body bytes (already within the public limit).

    Returns:
        The exchange, or the payload document (:func:`app.contract_payload.is_payload` tells them apart).

    Raises:
        CheckError: 422 ``contracts-check-request-invalid`` for a body of another shape (a batch
            included) or ``contracts-check-input-unreadable`` for an exchange or payload the reader
            refuses; 413 ``contracts-check-limit-exceeded`` for a body inside it that is too large.
    """
    try:
        body = PublicCheckBody.model_validate(json.loads(data.decode("utf-8")))
        if body.payload is not None:
            return parse_payload(body.payload)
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


def _payload_report(spec: CheckSpec, payload: Mapping[str, Any]) -> Dict[str, Any]:
    """The report of one payload checked against a schema of the published document.

    Args:
        spec: The published document.
        payload: The canonical payload document.

    Returns:
        The same fields an exchange's report has.
    """
    policy = CheckPolicy()
    entry = payload_entry(SchemaChecker(spec.document), spec.document, payload, policy=policy, mode=PROVIDER)
    return {
        "format": REPORT_FORMAT,
        "spec": {"ref": spec.ref, **spec.coordinates},
        "profile": policy.profile,
        "mode": PROVIDER,
        "verdict": entry["verdict"],
        "exchanges": [entry],
    }


def check_public_input(spec: CheckSpec, checked: Mapping[str, Any], *, time_budget_seconds: float) -> Dict[str, Any]:
    """Check one exchange or payload and answer the public part of the report.

    Args:
        spec: The published document, from :func:`public_spec`.
        checked: The exchange or the payload document, from :func:`read_public_input`.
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
            report = _payload_report(spec, checked) if is_payload(checked) else check_exchanges(spec, [checked])
        except ValidationBudgetError as exc:
            raise over_time from exc
        except RecursionError as exc:
            raise CheckError(422, CODE_REQUEST_INVALID, "The payload is nested too deeply to check.") from exc
    if budget.expired:
        raise over_time
    return {key: report[key] for key in ("format", "spec", "profile", "mode", "verdict", "exchanges")}
