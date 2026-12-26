"""OpenAPI document parsing and structural validation.

Supports loading OpenAPI documents from:
- Local files with ``.yaml``, ``.yml``, or ``.json`` extensions.
- HTTP or HTTPS URLs (format from path suffix or ``Content-Type``).
- Standard input when the path argument is ``-``.

The module detects the format automatically (YAML vs JSON) based on the
file extension for named files, and attempts both parsers for stdin.

Structural validation uses ``openapi-spec-validator`` and supports OpenAPI
2.0 (Swagger), 3.0.x, 3.1.x, and 3.2.x.  Callers should map
:class:`OpenApiStructureError` to CLI exit code 2 (``EXIT_USAGE``).

Validation is **read-only** (#7685): this module never changes the document it is
given, so the CLI uploads a document as it was written. The import pipeline on the
server normalises documents, the same way for every import path, and reports each
change as a warning; the CLI only shows those warnings.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

from openapi_spec_validator import validate as validate_openapi_spec
from openapi_spec_validator.validation.exceptions import (
    OpenAPIValidationError,
    ValidatorDetectError,
)
from referencing.exceptions import Unresolvable
from openapi_spec_validator.versions.consts import (
    OPENAPIV2,
    OPENAPIV30,
    OPENAPIV31,
    OPENAPIV32,
)
from openapi_spec_validator.versions.datatypes import SpecVersion
from openapi_spec_validator.versions.exceptions import OpenAPIVersionNotFound
from openapi_spec_validator.versions.shortcuts import get_spec_version

from apiome_cli.exit_codes import EXIT_USAGE
from apiome_cli.import_.openapi_validators import spec_validator_for
from apiome_cli.import_.source import (
    is_local_file_source,
    is_remote_source,
    parse_mapping_document,
    read_document_text,
    suffix_from_source,
)

_CODE_EXTERNAL_REF_NOT_FOLLOWED = "external_ref_not_followed"
_CODE_LOCAL_VALIDATION_FAILED = "local_validation_failed"


@dataclasses.dataclass(frozen=True, slots=True)
class ImportNotice:
    """Something the CLI found while checking a document, shown with the import's warnings.

    Attributes:
        code: Stable machine code, e.g. ``local_validation_failed``.
        message: What was found.
        path: Where: a JSON Pointer into the document, or the ``$ref`` concerned.
    """

    code: str
    message: str
    path: str

# Supported OpenAPI / Swagger families for detection reporting.
_SUPPORTED_SPEC_VERSIONS: tuple[SpecVersion, ...] = (
    OPENAPIV2,
    OPENAPIV30,
    OPENAPIV31,
    OPENAPIV32,
)
_SUPPORTED_VERSION_KEYWORDS: tuple[str, ...] = tuple(
    dict.fromkeys(spec_version.keyword for spec_version in _SUPPORTED_SPEC_VERSIONS)
)


@dataclasses.dataclass(frozen=True)
class OpenApiVersionInfo:
    """Detected OpenAPI or Swagger version for a parsed document.

    Attributes:
        keyword: Top-level version field name (``openapi`` or ``swagger``).
        version: Raw version string from the document (e.g. ``3.1.0``).
        family: Normalised family label (e.g. ``3.1.x``, ``2.0``).
    """

    keyword: str
    version: str
    family: str


def validation_base_uri(source: str | None) -> str:
    """Return the document base URI for resolving relative ``$ref`` values."""
    if not source or source == "-":
        return ""
    if is_remote_source(source):
        return source
    if is_local_file_source(source):
        return Path(source).resolve().as_uri()
    return ""


def _is_external_file_ref(ref: str) -> bool:
    """Return whether *ref* points outside the current document (file or URL)."""
    if not ref or ref.startswith("#"):
        return False
    if ref.startswith(("http://", "https://")):
        return True
    path_part = ref.split("#", 1)[0]
    if not path_part:
        return False
    if path_part.startswith(("./", "../")):
        return True
    lower = path_part.lower()
    return lower.endswith((".json", ".yaml", ".yml"))


def _unresolved_ref_message(ref: str) -> str:
    return (
        f"Unresolved $ref {ref!r}: reference target could not be loaded. "
        "For file imports, ensure sibling files exist next to the spec."
    )


def _handle_unresolvable_ref(
    exc: Unresolvable,
    *,
    version_info: OpenApiVersionInfo,
    notices: list[ImportNotice] | None,
) -> OpenApiVersionInfo:
    ref = getattr(exc, "ref", None)
    ref_str = ref if isinstance(ref, str) else str(ref) if ref is not None else ""
    message = (
        _unresolved_ref_message(ref_str)
        if ref_str
        else "Unresolved $ref: reference target could not be loaded."
    )
    if ref_str and _is_external_file_ref(ref_str) and notices is not None:
        notices.append(
            ImportNotice(
                code=_CODE_EXTERNAL_REF_NOT_FOLLOWED,
                message=(
                    f"External $ref {ref_str!r} was not resolved during validation; "
                    "import will not follow this reference."
                ),
                path=ref_str,
            )
        )
        return version_info
    raise OpenApiStructureError(message) from exc


class OpenApiStructureError(ValueError):
    """Raised when an OpenAPI document fails structural validation.

    CLI commands should exit with :data:`~apiome_cli.exit_codes.EXIT_USAGE`
    (2) and print :attr:`message` to stderr.
    """

    exit_code: int = EXIT_USAGE

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def load_openapi_file(
    path: str,
    *,
    timeout: float = 30.0,
    verify: bool = True,
) -> dict[str, Any]:
    """Load and parse an OpenAPI document from *path*, a URL, or stdin.

    The format is determined as follows:

    * ``-`` — read from stdin; try JSON first, then YAML on failure.
    * ``*.json`` — parse as JSON.
    * ``*.yaml`` / ``.yml`` — parse as YAML.
    * ``http://`` / ``https://`` URL — fetch the body; use the URL path suffix
      or ``Content-Type`` when present, otherwise try JSON then YAML.

    Args:
        path: File system path, HTTP(S) URL, or ``"-"`` for stdin.
        timeout: HTTP connect + read timeout when fetching a URL.
        verify: Whether to verify TLS certificates for URL fetches.

    Returns:
        The parsed OpenAPI document as a plain Python dict.

    Raises:
        ValueError: If the file extension is not supported, if the document
                    cannot be parsed, or if the top-level value is not a
                    mapping/object.
        OSError: If the file cannot be opened or read, or the URL fetch fails.
    """
    if not is_remote_source(path) and path != "-":
        suffix = suffix_from_source(path)
        if suffix is None:
            raise ValueError(
                f"Unsupported file extension '{Path(path).suffix.lower()}'. "
                "Accepted extensions are: .json, .yaml, .yml"
            )

    text, suffix = read_document_text(path, timeout=timeout, verify=verify)
    return parse_mapping_document(text, source=path, suffix=suffix)


def _spec_version_family(spec_version: SpecVersion) -> str:
    """Return a human-readable family label for *spec_version*."""
    if spec_version == OPENAPIV2:
        return "2.0"
    return f"{spec_version.major}.{spec_version.minor}.x"


def detect_openapi_version(spec: dict[str, Any]) -> OpenApiVersionInfo:
    """Detect the OpenAPI or Swagger version of a parsed document.

    Supports Swagger 2.0 and OpenAPI 3.0.x, 3.1.x, and 3.2.x per
    ``openapi-spec-validator`` version tables.

    Args:
        spec: Parsed top-level OpenAPI document mapping.

    Returns:
        :class:`OpenApiVersionInfo` with the version field keyword, raw
        version string, and normalised family label.

    Raises:
        OpenApiStructureError: If no supported ``openapi`` / ``swagger`` version
            field is present or the version is not recognised.
    """
    for keyword in _SUPPORTED_VERSION_KEYWORDS:
        raw = spec.get(keyword)
        if isinstance(raw, str) and raw.strip():
            try:
                detected = get_spec_version(spec)
            except OpenAPIVersionNotFound as exc:
                supported = ", ".join(_spec_version_family(v) for v in _SUPPORTED_SPEC_VERSIONS)
                raise OpenApiStructureError(
                    f"Unsupported {keyword} version {raw!r}. "
                    f"Supported families: {supported}."
                ) from exc
            return OpenApiVersionInfo(
                keyword=detected.keyword,
                version=raw.strip(),
                family=_spec_version_family(detected),
            )

    supported = ", ".join(_spec_version_family(v) for v in _SUPPORTED_SPEC_VERSIONS)
    raise OpenApiStructureError(
        "OpenAPI document must include a supported top-level version field "
        f"({supported})."
    )


def _json_pointer(tokens: Any) -> str:
    """Return the RFC 6901 JSON Pointer for a validator error's path *tokens*."""
    return "".join(
        "/" + str(token).replace("~", "~0").replace("/", "~1") for token in tokens
    )


def _one_line(text: str, limit: int = 300) -> str:
    """Return *text* on one line, cut to *limit* characters (validator messages can be long)."""
    flat = " ".join(str(text).split()).rstrip(".")
    return flat if len(flat) <= limit else f"{flat[: limit - 1]}…"


def validate_openapi_structure(
    spec: dict[str, Any],
    *,
    source: str | None = None,
    notices: list[ImportNotice] | None = None,
) -> OpenApiVersionInfo:
    """Validate *spec* against the OpenAPI JSON Schema for its detected version.

    Runs ``openapi-spec-validator`` locally. *spec* is only read, never changed: a
    document is uploaded as it was written, and the server's import pipeline is what
    normalises it (the same way for every import path). A ``pattern`` is read as
    ECMAScript, and a ``default`` whose pattern cannot be checked here is not reported
    (:mod:`apiome_cli.import_.openapi_validators`).

    Args:
        spec: Parsed top-level OpenAPI document mapping. Not modified.
        source: Import path, URL, or ``"-"`` for stdin. When set, relative
            file ``$ref`` values are resolved from the document location.
        notices: ``None`` (the default) makes every validation failure an
            :class:`OpenApiStructureError`. A list makes two findings advisory,
            appended to it instead of raised: a document that does not satisfy the
            OpenAPI schema (``local_validation_failed``; the server may still
            accept it, normalising what it can) and an external file ``$ref`` that
            could not be loaded (``external_ref_not_followed``).

    Returns:
        Version metadata for the document.

    Raises:
        OpenApiStructureError: If the version field is missing or unsupported, a
            ``$ref`` inside the document points nowhere, or, with ``notices``
            unset, the document does not satisfy the OpenAPI schema.
    """
    version_info = detect_openapi_version(spec)
    base_uri = validation_base_uri(source)
    try:
        validate_openapi_spec(spec, base_uri=base_uri, cls=spec_validator_for(spec))
    except OpenAPIValidationError as exc:
        if notices is None:
            raise OpenApiStructureError(str(exc).strip()) from exc
        notices.append(
            ImportNotice(
                code=_CODE_LOCAL_VALIDATION_FAILED,
                message=(
                    f"The document does not satisfy the OpenAPI {version_info.family} "
                    f"schema: {_one_line(exc.message)}. It is uploaded as written; "
                    "the server normalises what it can and reports each change."
                ),
                path=_json_pointer(exc.absolute_path),
            )
        )
    except Unresolvable as exc:
        return _handle_unresolvable_ref(
            exc,
            version_info=version_info,
            notices=notices,
        )
    except ValidatorDetectError as exc:
        raise OpenApiStructureError(
            "Could not determine which OpenAPI validator to use for this document."
        ) from exc
    return version_info


def load_and_validate_openapi_file(path: str) -> tuple[dict[str, Any], OpenApiVersionInfo]:
    """Load, parse, and structurally validate an OpenAPI document.

    Combines :func:`load_openapi_file` and :func:`validate_openapi_structure`.

    Args:
        path: File path or ``"-"`` for stdin.

    Returns:
        Tuple of the parsed document and detected version metadata.

    Raises:
        ValueError: On parse errors (see :func:`load_openapi_file`).
        OSError: If a named file cannot be read.
        OpenApiStructureError: If structural validation fails.
    """
    spec = load_openapi_file(path)
    version_info = validate_openapi_structure(spec, source=path)
    return spec, version_info
