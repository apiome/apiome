"""Contract files over REST — SCT-3.5 (#7389).

* ``GET /v1/tenants/{t}/contracts/{slug}/file`` exports a saved contract as an ``apiome.contract/v1``
  file: YAML (default) or JSON with every case inline, or a zip holding the contract file and one
  exchange file per case (``$file`` references). The same contract always exports the same bytes.
* ``PUT /v1/tenants/{t}/contracts/{slug}/file`` imports one — a YAML or JSON file, or a zip of a
  contract file and the ``.json`` / ``.har`` / ``.http`` files its ``$file`` cases name. The file
  states the whole contract: its settings replace the stored ones and its cases become a new
  revision (none when they are the latest revision's), in one transaction. ``commit`` names the
  commit the file comes from in the revision's message.
* ``GET /v1/contracts/file-schema`` publishes the format's JSON Schema for editors (no credential).

Permissions and scopes are the ``file.export`` / ``file.import`` rows of
``docs/contracts-permission-matrix.json``: ``contracts:view`` (key scope ``contracts:read``) to
export, ``contracts:edit`` (``contracts:write``) to import. An import that changes anything is
audited as ``contracts.contract.update`` with ``change: file-import``.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from .auth import validate_authentication
from .consumer_contract_store import actor_from_auth
from .contract_file import ContractFileError
from .contract_file_schema import file_schema
from .contract_file_service import (
    MAX_UPLOAD_BYTES,
    MEDIA_TYPES,
    commit_message,
    contract_document,
    error_pointer,
    export_contract,
    match_previous,
    read_upload,
    settings_changes,
)
from .contract_model import ContractInvalidError, ContractTooLargeError
from .contract_routes import (
    _ERRORS,
    _IF_MATCH,
    _SLUG_PATH,
    ContractWriteOut,
    _entropy,
    _http_error,
    _live,
    _out,
    _precondition_failed,
    _project_stub,
    _set_etag,
    _tenant_id,
)
from .contract_service import build_case_redactor, case_advice, load_bound_version, parse_if_match
from .contract_store import ContractConflictError, import_contract, list_cases, read_contract
from .contracts_audit import record_contract_audit
from .database import db
from .permissions import Action, Resource, enforce_permission

__all__ = ["router", "schema_router"]

router = APIRouter(prefix="/v1/tenants", tags=["contracts"])
schema_router = APIRouter(prefix="/v1/contracts", tags=["contracts"])

#: ``contracts-file-too-large``: the upload is over :data:`MAX_UPLOAD_BYTES`.
CODE_FILE_TOO_LARGE = "contracts-file-too-large"

#: JSON Schema's own media type; generic JSON clients still parse it.
SCHEMA_MEDIA_TYPE = "application/schema+json"

#: The schema changes only with a release, so clients and proxies may cache it for an hour.
CACHE_CONTROL = "public, max-age=3600"

_FILE_NAMES = {"yaml": "{slug}.contract.yaml", "json": "{slug}.contract.json", "zip": "{slug}.contract.zip"}


async def read_upload_body(request: Request) -> bytes:
    """Read a ``PUT …/file`` body, refusing it at :data:`MAX_UPLOAD_BYTES`.

    A declared ``Content-Length`` over the limit is refused before anything is read; otherwise the
    stream is read chunk by chunk and abandoned at the limit.

    Args:
        request: The incoming request.

    Returns:
        The body bytes.

    Raises:
        HTTPException: 413 ``contracts-file-too-large`` naming the limit.
    """
    too_large = HTTPException(
        status_code=413,
        detail={"code": CODE_FILE_TOO_LARGE, "message": f"the upload is over the limit of {MAX_UPLOAD_BYTES} bytes"},
    )
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_UPLOAD_BYTES:
        raise too_large
    chunks: List[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_UPLOAD_BYTES:
            raise too_large
        chunks.append(chunk)
    return b"".join(chunks)


def _file_error(exc: ContractFileError) -> HTTPException:
    """``422``: the file cannot be read, with the pointer (and the file) of the problem."""
    return HTTPException(status_code=422, detail=exc.as_dict())


def _model_error(exc: ContractInvalidError, origins: List[int]) -> HTTPException:
    """``422`` / ``413``: a setting or a case the store refuses, with its pointer in the file."""
    status = 413 if isinstance(exc, ContractTooLargeError) else 422
    return HTTPException(
        status_code=status,
        detail={
            "code": exc.code,
            "message": str(exc),
            "location": exc.location,
            "pointer": error_pointer(exc, origins),
        },
    )


@router.get(
    "/{tenant_slug}/contracts/{contract_slug}/file",
    summary="Export a contract file",
    description=(
        "The contract as an `apiome.contract/v1` file, ready to commit next to the consumer's code: `format=yaml` "
        "(default) or `json` with every case inline, or `zip` — the contract file plus one exchange file per case, "
        "named by `$file`. The output is canonical (keys in a fixed order, defaults left out), so the same "
        "contract always exports the same bytes and a diff shows only what changed. Stored bodies are the "
        "redacted ones. `ETag` is the latest revision's content hash.\n\n"
        "Requires `contracts:view`; API keys need `contracts:read`."
    ),
    response_class=Response,
    responses={
        200: {
            "description": "The contract file (or zip).",
            "content": {"application/yaml": {}, "application/json": {}, "application/zip": {}},
        }
    },
)
def export_contract_file(
    tenant_slug: str,
    contract_slug: str = _SLUG_PATH,
    format: Literal["yaml", "json", "zip"] = Query(
        default="yaml", description="`yaml` (default), `json`, or `zip` (one file per case)."
    ),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Response:
    """Export a contract as a file.

    Args:
        tenant_slug: The tenant in the URL (the credential's tenant scopes every lookup).
        contract_slug: The handle.
        format: ``yaml``, ``json`` or ``zip``.
        auth_data: The authenticated principal.

    Returns:
        The file, as an attachment named ``<slug>.contract.<yaml|json|zip>``.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW)
    tenant_id = _tenant_id(auth_data)
    contract = _live(tenant_id, contract_slug)
    document = contract_document(contract, list_cases(db.execute_query, tenant_id, contract["id"]))
    response = Response(
        content=export_contract(contract["slug"], document, format),
        media_type=MEDIA_TYPES[format],
        headers={"Content-Disposition": f'attachment; filename="{_FILE_NAMES[format].format(slug=contract["slug"])}"'},
    )
    _set_etag(response, contract)
    return response


@router.put(
    "/{tenant_slug}/contracts/{contract_slug}/file",
    summary="Import a contract file",
    description=(
        "Make the contract what an `apiome.contract/v1` file says. Send the file as YAML or JSON, or a zip of the "
        "contract file and the `.json`, `.har` and `.http` files its `$file` cases name (paths relative to the "
        "contract file, never outside the zip). The file states the whole contract: its settings replace the stored "
        "ones (a key it leaves out is cleared or set to its default) and its cases become a new revision — none when "
        "they equal the latest revision's, so importing an export changes nothing. A case keeps its id when its name "
        "matches a stored case. Every exchange is redacted before it is stored and resolved against the bound "
        "version (`advice`).\n\n"
        "`commit` names the commit the file comes from in the revision's message. Send the `ETag` of a read as "
        "`If-Match` to be refused (`412`) when the cases changed since. A file that cannot be read (an unknown key, "
        "a `$file` that leaves the suite) is `422` with the JSON `pointer` of the problem; over 32 MiB or 500 cases "
        "is `413`.\n\n"
        "Requires `contracts:edit`; API keys need `contracts:write`."
    ),
    response_model=ContractWriteOut,
    openapi_extra={
        "requestBody": {
            "required": True,
            "description": "A contract file (YAML or JSON), or a zip of one and the files it names.",
            "content": {
                "application/yaml": {"schema": {"type": "string"}},
                "application/json": {
                    "schema": {
                        "type": "object",
                        "description": "An `apiome.contract/v1` document (schema: `GET /v1/contracts/file-schema`).",
                    }
                },
                "application/zip": {"schema": {"type": "string", "format": "binary"}},
            },
        }
    },
)
def import_contract_file(
    tenant_slug: str,
    response: Response,
    contract_slug: str = _SLUG_PATH,
    commit: Optional[str] = Query(
        default=None, max_length=64, description="The commit the file comes from (its SHA); named in the message."
    ),
    message: Optional[str] = Query(default=None, max_length=900, description="The revision's message."),
    if_match: Optional[str] = _IF_MATCH,
    body: bytes = Depends(read_upload_body),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Import a contract file into a saved contract.

    Args:
        tenant_slug: The tenant in the URL.
        response: The response (its ``ETag`` is set).
        contract_slug: The handle of the live contract to import into.
        commit: The commit SHA the file comes from.
        message: The revision's message.
        if_match: The revision hash the caller read.
        body: The upload.
        auth_data: The authenticated principal.

    Returns:
        ``{contract, cases, advice, revision_created}``.

    Raises:
        HTTPException: 404, 409, 412, 413 or 422.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.CONTRACTS, Action.EDIT)
    tenant_id = _tenant_id(auth_data)
    origins: List[int] = []
    try:
        note = commit_message(message, commit)
        upload = read_upload(body)
        origins = upload.origins
        expected = parse_if_match(if_match)
        contract = read_contract(db.execute_query, tenant_id, slug=contract_slug)
        head = contract["revision"]["content_hash"]
        if expected is not None and expected != head:
            raise _precondition_failed(head)
        changes = settings_changes(db.execute_query, tenant_id, upload.document, contract)
        current = list_cases(db.execute_query, tenant_id, contract["id"])
        cases, previous = match_previous(current, upload.cases)
        rebound = (changes["project_id"], changes["version_policy"]) != (
            (contract.get("project") or {}).get("id"),
            contract.get("version_policy"),
        )
        # The cases are redacted and advised against the version the file binds, not the old one.
        binding = _project_stub(tenant_id, changes["project_id"], changes["version_policy"]) if rebound else contract
        bound = load_bound_version(binding, tenant_id, db)
        redact = build_case_redactor(bound, entropy_detection=_entropy(tenant_id), previous=previous)
        saved, changed, created = import_contract(
            db,
            tenant_id,
            contract_slug,
            changes,
            cases,
            actor=actor_from_auth(auth_data, user_id),
            redact=redact,
            message=note,
            expected_hash=head,
        )
    except ContractFileError as exc:
        raise _file_error(exc) from exc
    except ContractConflictError as exc:
        if parse_if_match(if_match) is not None:
            raise _precondition_failed(exc.current_hash) from exc
        raise _http_error(exc) from exc
    except ContractInvalidError as exc:
        raise _model_error(exc, origins) from exc
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    stored = list_cases(db.execute_query, tenant_id, saved["id"])
    if changed or created:
        detail: Dict[str, Any] = {
            "slug": saved["slug"],
            "change": "file-import",
            "case_count": len(stored),
            "route": "contracts",
        }
        if created:
            detail["revision_id"] = str(saved["revision"]["number"])
        record_contract_audit(db, auth_data, "contracts.contract.update", contract_id=saved["id"], detail=detail)
    _set_etag(response, saved)
    return {
        "contract": _out(saved),
        "cases": stored,
        "advice": case_advice(bound, stored),
        "revision_created": created,
    }


@schema_router.get(
    "/file-schema",
    summary="Get the contract file JSON Schema",
    description=(
        "The JSON Schema (2020-12) of `apiome.contract/v1`, the contract file: name, project, version policy, "
        "profile, mode, owner, labels, ignore rules and cases (inline exchanges or `$file` references). Point an "
        "editor at it — in YAML, a first line `# yaml-language-server: $schema=<this URL>`. No credential is needed. "
        "The CLI embeds the same schema."
    ),
    response_class=Response,
    responses={200: {"content": {SCHEMA_MEDIA_TYPE: {}}, "description": "The schema document."}},
)
def get_contract_file_schema() -> Response:
    """Serve the contract file schema.

    Returns:
        The schema as ``application/schema+json``, cacheable for an hour.
    """
    return Response(
        content=json.dumps(file_schema(), indent=2),
        media_type=SCHEMA_MEDIA_TYPE,
        headers={"Cache-Control": CACHE_CONTROL},
    )
