"""Check against a spec file that is not imported — SCT-5.7 (#7402).

A check names its spec by reference (``project/petstore/1.0.0``) and reads the document Apiome
renders for that version. A developer working on the spec has it in the working tree instead, not
imported yet. A request may therefore carry the document itself (:class:`LocalDocument`):

* :func:`load_local_spec` reads an OpenAPI 3.x or Swagger 2.0 (or 1.2) document through the
  import's own adapter — :class:`app.openapi_import_source.OpenApiImportSource` (parse, overlays,
  split-file bundling, normalization onto the canonical model) — and renders it with
  :class:`app.openapi_emitter.OpenApiEmitter` as OpenAPI 3.2, the dialect of the document a
  workspace member reads. A Swagger 2.0 document is first rewritten to OpenAPI 3.0 by the check
  engine's own upgrade (:func:`app.contract_check_swagger.upgrade_for_check`), as a check of a
  Swagger document always is, so body parameters, ``collectionFormat``, ``x-nullable`` and
  security keep their meaning.
* :func:`load_local_workflow` reads an Arazzo document through
  :class:`app.arazzo_import_source.ArazzoImportSource` and maps it onto the workflow rows a stored
  version holds (:func:`app.arazzo_workflow_persistence.build_workflow_rows`).

**Nothing is persisted.** Both functions are pure: no database, no document store, no audit. The
check engine then runs exactly as it does for a stored version, so a file and the same file
imported as a version give the same findings (``tests/test_contract_local_spec.py`` proves it
over the SCT-2.7 conformance corpus).

**Limits.** The document (``content``, or the decoded ``archive``) may be at most
``contracts_check_spec_max_bytes`` (``413 contracts-check-spec-too-large``); an archive is
unpacked under the import's sandbox (entry count, sizes, depth, compression ratio). The request
still counts once against the workspace's check budget and body limit.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from typing import Any, Dict, Mapping, Optional

from .arazzo_import_source import ArazzoImportSource
from .arazzo_workflow_persistence import build_workflow_rows
from .archive_intake import ArchiveIntakeError, unpack_archive
from .config import settings
from .contract_check_service import CODE_SPEC_UNREADABLE, CheckError, CheckSpec
from .contract_check_swagger import is_swagger2, upgrade_for_check
from .contract_local_document import LocalDocument
from .fileset import IntakeFileset
from .import_source import ImportSourceError
from .openapi_emitter import OpenApiEmitOptions, OpenApiEmitter
from .openapi_import_source import OpenApiImportSource

__all__ = [
    "CODE_SPEC_DOCUMENT_INVALID",
    "CODE_SPEC_TOO_LARGE",
    "LOCAL_KIND",
    "LocalDocument",
    "LocalWorkflow",
    "load_local_spec",
    "load_local_workflow",
    "local_reference",
]

#: The document sent is not a readable spec (or workflow) of the kind asked for.
CODE_SPEC_DOCUMENT_INVALID = "contracts-check-spec-document-invalid"
#: The document sent is larger than ``contracts_check_spec_max_bytes``.
CODE_SPEC_TOO_LARGE = "contracts-check-spec-too-large"
#: ``spec.kind`` of a report checked against a document sent with the request.
LOCAL_KIND = "local"
#: The OpenAPI dialect a local document is rendered in: that of the members' document.
_OPENAPI_VERSION = "3.2"


def local_reference(document: LocalDocument) -> str:
    """The reference a report names a local document by: ``local/{name}``.

    Args:
        document: The document sent.

    Returns:
        ``local/openapi.yaml``.
    """
    return f"{LOCAL_KIND}/{document.name}"


def _invalid(document: LocalDocument, what: str, why: str, location: str) -> CheckError:
    """A 422 refusal of an unreadable document, naming the file and the reason."""
    return CheckError(422, CODE_SPEC_DOCUMENT_INVALID, f"{document.name} is not {what}: {why}", location=location)


def _size_limit() -> int:
    """The largest document accepted, in bytes."""
    return max(1, int(settings.contracts_check_spec_max_bytes))


def _too_large(document: LocalDocument, size: int, location: str) -> CheckError:
    """A 413 refusal of a document over :func:`_size_limit`."""
    return CheckError(
        413,
        CODE_SPEC_TOO_LARGE,
        f"{document.name} is {size} bytes; a document sent with a check may be at most {_size_limit()} bytes. "
        "Import it as a version and check against that instead.",
        location=location,
    )


def _read(document: LocalDocument, adapter: Any, what: str, location: str) -> Any:
    """Parse a document (one file, or an archive) with an import adapter.

    Args:
        document: The document sent.
        adapter: The import source (:class:`OpenApiImportSource`, :class:`ArazzoImportSource`).
        what: What the document must be, for messages (``an OpenAPI or Swagger document``).
        location: The body field, for the refusal's ``location``.

    Returns:
        The adapter's parsed document.

    Raises:
        CheckError: 413 over the size limit; 422 for undecodable base64, an archive the intake
            refuses, or text the adapter cannot parse.
    """
    try:
        if document.content is not None:
            size = len(document.content.encode("utf-8"))
            if size > _size_limit():
                raise _too_large(document, size, location)
            return adapter.parse(document.content, source_label=document.name)
        try:
            raw = base64.b64decode(document.archive or "", validate=True)
        except (binascii.Error, ValueError) as exc:
            raise _invalid(document, what, "`archive` is not base64", f"{location}.archive") from exc
        if len(raw) > _size_limit():
            raise _too_large(document, len(raw), location)
        unpacked = unpack_archive(raw, source_label=document.name, root_path=document.root)
        fileset = IntakeFileset.from_members(
            unpacked.members, root=unpacked.root_path, binary_members=unpacked.binary_members
        )
        return adapter.parse_fileset(fileset, source_label=document.name)
    except CheckError:
        raise
    except ArchiveIntakeError as exc:
        raise _invalid(document, what, str(exc), f"{location}.archive") from exc
    except ImportSourceError as exc:
        raise _invalid(document, what, str(exc), location) from exc


def load_local_spec(document: LocalDocument, *, location: str = "spec_document") -> CheckSpec:
    """Normalize a spec sent with the request, in memory, into the document a check reads.

    Args:
        document: The OpenAPI 3.x / Swagger document (one file or an archive).
        location: The body field it came in, for refusals.

    Returns:
        The spec: ``ref`` ``local/{name}``, the OpenAPI 3.2 rendering of the canonical model, and
        coordinates ``kind: local``, ``name``, ``root`` (an archive's) and ``sha256`` (of the
        rendering).

    Raises:
        CheckError: 413 ``contracts-check-spec-too-large``; 422
            ``contracts-check-spec-document-invalid`` for a document that is not OpenAPI or
            Swagger or cannot be read; 422 ``contracts-check-spec-unreadable`` when it declares no
            HTTP operations.
    """
    what = "an OpenAPI or Swagger document"
    adapter = OpenApiImportSource()
    parsed = _read(document, adapter, what, location)
    if not isinstance(parsed, Mapping) or not ("openapi" in parsed or "swagger" in parsed):
        raise _invalid(document, what, "it has no `openapi` or `swagger` version marker", location)
    if is_swagger2(parsed):
        parsed = upgrade_for_check(parsed)
    try:
        model = adapter.normalize(parsed)
        emitted = OpenApiEmitter().emit(model, opts=OpenApiEmitOptions(openapi_version=_OPENAPI_VERSION))
    except ImportSourceError as exc:
        raise _invalid(document, what, str(exc), location) from exc
    content = emitted.files[0].content if emitted.files else None
    rendered = json.loads(content) if isinstance(content, (str, bytes)) else content
    if not isinstance(rendered, Mapping) or not isinstance(rendered.get("paths"), Mapping) or not rendered["paths"]:
        raise CheckError(
            422,
            CODE_SPEC_UNREADABLE,
            f"{document.name} declares no HTTP operations, so there is nothing to check an exchange against.",
            location=location,
        )
    stamp = hashlib.sha256(
        json.dumps(rendered, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    coordinates: Dict[str, Any] = {"kind": LOCAL_KIND, "name": document.name, "sha256": stamp}
    if document.root:
        coordinates["root"] = document.root
    return CheckSpec(ref=local_reference(document), document=dict(rendered), coordinates=coordinates)


class LocalWorkflow:
    """An Arazzo document sent with a trace check, read in memory.

    Attributes:
        ref: ``local/{name}``.
        workflows: The document's workflows as stored versions hold them (``WorkflowRow``).
        components: The document's ``components``.
    """

    def __init__(self, ref: str, workflows: list, components: Dict[str, Any]) -> None:
        """Hold what :func:`load_local_workflow` read."""
        self.ref = ref
        self.workflows = workflows
        self.components = components


def load_local_workflow(document: LocalDocument, *, location: str = "workflow_document") -> LocalWorkflow:
    """Read an Arazzo document sent with the request, in memory.

    Args:
        document: The Arazzo document (one file, or an archive with the documents it names).
        location: The body field it came in, for refusals.

    Returns:
        Its workflows (steps unresolved, as the trace engine maps calls itself) and components.

    Raises:
        CheckError: 413 ``contracts-check-spec-too-large``; 422
            ``contracts-check-spec-document-invalid`` for a document that is not Arazzo, cannot be
            read, or holds no workflow.
    """
    what = "an Arazzo document"
    adapter = ArazzoImportSource()
    parsed = _read(document, adapter, what, location)
    if not isinstance(parsed, Mapping) or "arazzo" not in parsed:
        raise _invalid(document, what, "it has no `arazzo` version marker", location)
    try:
        model = adapter.normalize(parsed)
    except ImportSourceError as exc:
        raise _invalid(document, what, str(exc), location) from exc
    workflows = build_workflow_rows(model).workflows
    if not workflows:
        raise _invalid(document, what, "it declares no workflow", location)
    components = (model.extras or {}).get("components") if isinstance(model.extras, Mapping) else None
    return LocalWorkflow(local_reference(document), workflows, dict(components or {}))


def find_local_workflow(local: LocalWorkflow, workflow_id: str) -> Optional[Any]:
    """The workflow with ``workflow_id``, or ``None``.

    Args:
        local: The document read by :func:`load_local_workflow`.
        workflow_id: The ``workflowId`` the trace ran.

    Returns:
        The ``WorkflowRow``.
    """
    return next((item for item in local.workflows if item.workflow_id == workflow_id), None)
