"""Formats Apiome no longer supports — SCP-3 (#8015) and SCP-4 (#8016).

Apiome imports and exports **APIs only** (see ``docs/SCOPE_BOUNDARY.md``). Two groups of formats
fell outside that boundary and were removed (decided 2026-12-13), not hidden behind a flag:

* the **mainframe record-layout formats** (SCP-3), which describe stored data and 3270 screens:
  ``cobolcopybook``, ``ims``, ``natural-ddm``, ``pli``, ``vsam-idcams`` and ``cics-bms``;
* the **data-platform formats** (SCP-4), which describe data pipelines, data storage or data
  governance: ``kafka-connect``, ``dbt``, ``odcs``, ``iceberg``, ``arrow`` and ``sql-ddl``
  (including the SQL DDL export and its DBML, Prisma, Liquibase and Flyway outputs).

This module is what is left of them: their names, so that

* an **import** naming one (by key or alias), or a file whose extension only these formats used,
  fails with :data:`REMOVED_FORMAT_CODE` and a message naming the format
  (:func:`removed_format_message`), not a generic parse error;
* an **export** to one is refused the same way (:func:`app.export_service.resolve_emit_format`);
* a saved **export preset** or **auto-export rule** that targets one is reported disabled, with
  a reason naming the format (:func:`disabled_reason_for_targets`), instead of failing when run;
* **detection** still names a removed format it recognises (``importable: false``), so the
  importer can say why it will not import the file;
* a **catalog item** already stored in one of them is recognised (:func:`is_removed_format`) and
  served read-only: listed, opened and its original source downloadable, but never converted,
  exported, linted or refreshed again.

Pure: no I/O and no imports from the rest of the app, so every layer can use it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

__all__ = [
    "REMOVED_FORMATS",
    "REMOVED_FORMAT_CODE",
    "REMOVED_FORMAT_NOTICE",
    "RemovedFormat",
    "RemovedFormatError",
    "disabled_reason_for_targets",
    "is_removed_format",
    "looks_like_cobol_copybook",
    "looks_like_removed_format",
    "removed_format_names",
    "removed_format_for",
    "removed_format_for_filename",
    "removed_format_for_import",
    "removed_format_message",
    "removed_formats_in_targets",
]

#: The intake error-taxonomy code of an import refused because its format was removed.
REMOVED_FORMAT_CODE = "FORMAT_REMOVED"

#: The short notice a catalog item of a removed format carries (UI badge, API detail).
REMOVED_FORMAT_NOTICE = "Format no longer supported"


@dataclass(frozen=True)
class RemovedFormat:
    """One removed format.

    Attributes:
        key: The registry key its adapter had (``cobolcopybook``), and the ``source_format`` its
            library items carry.
        label: The display name used in messages (``COBOL copybook``).
        aliases: Other names a request could use for it (``cobol``, ``copybook``, …).
        extensions: File-name endings (lower case, dot-prefixed; may be compound, as in
            ``.odcs.yaml``) that only this format used, so a file carrying one is named as this
            format. Endings other formats share (``.jcl``, ``.inc``, a bare ``.json`` or ``.yaml``)
            are deliberately absent.
        describes: What the format describes instead of an API, completing "this format
            describes …" in the refusal message.
    """

    key: str
    label: str
    aliases: Tuple[str, ...] = ()
    extensions: Tuple[str, ...] = ()
    describes: str = "stored mainframe data or screens"


#: Every removed format, by key.
REMOVED_FORMATS: Dict[str, RemovedFormat] = {
    entry.key: entry
    for entry in (
        RemovedFormat(
            "cobolcopybook",
            "COBOL copybook",
            ("cobol", "copybook", "cobol-copybook"),
            (".cpy", ".cbl", ".copybook"),
        ),
        RemovedFormat("ims", "IMS DBD and PSB", ("ims-dbd", "ims-psb", "dbd", "psb"), (".dbd", ".psb")),
        RemovedFormat("natural-ddm", "Natural / ADABAS DDM", ("ddm", "adabas", "natural"), (".ddm",)),
        RemovedFormat("pli", "PL/I structures", ("pl1", "pl/i", "pli-include"), (".pli", ".pl1")),
        RemovedFormat("vsam-idcams", "VSAM cluster definitions (IDCAMS)", ("vsam", "idcams"), (".idcams",)),
        RemovedFormat("cics-bms", "CICS BMS maps", ("bms", "cics-map"), (".bms",)),
        # SCP-4 (#8016): the data-platform formats.
        RemovedFormat(
            "kafka-connect",
            "Kafka Connect",
            ("kafka_connect", "kafka-connect-schema"),
            (".connect.json", ".connect-schema.json"),
            "data integration (connector configuration)",
        ),
        RemovedFormat(
            "dbt", "dbt", ("dbt-project", "dbt-manifest"), (), "data transformation (dbt models)"
        ),
        RemovedFormat(
            "odcs",
            "ODCS data contract",
            ("open-data-contract-standard", "data-contract", "datacontract"),
            (".odcs.yaml", ".odcs.yml", ".odcs.json"),
            "data governance (a data contract)",
        ),
        RemovedFormat(
            "iceberg",
            "Apache Iceberg",
            ("apache-iceberg",),
            (".iceberg.json",),
            "table storage",
        ),
        RemovedFormat(
            "arrow",
            "Apache Arrow",
            ("apache-arrow", "arrow-ipc", "arrow-flight", "parquet"),
            (".arrow", ".arrows", ".ipc", ".feather", ".arrow.json"),
            "analytics data and storage",
        ),
        RemovedFormat(
            "sql-ddl",
            "SQL DDL",
            ("sql", "ddl", "sql_ddl", "sqlddl"),
            (".sql", ".ddl", ".psql", ".mysql", ".tsql", ".pgsql"),
            "database storage",
        ),
    )
}

_BY_NAME: Dict[str, RemovedFormat] = {
    name: entry for entry in REMOVED_FORMATS.values() for name in (entry.key, *entry.aliases)
}
# Longest ending first, so ``orders.arrow.json`` is matched by ``.arrow.json`` before anything shorter.
_BY_EXTENSION: Tuple[Tuple[str, RemovedFormat], ...] = tuple(
    sorted(
        ((ext, entry) for entry in REMOVED_FORMATS.values() for ext in entry.extensions),
        key=lambda pair: (-len(pair[0]), pair[0]),
    )
)


class RemovedFormatError(ValueError):
    """An operation was asked of a format Apiome no longer supports.

    Attributes:
        removed: The removed format.
        code: Always :data:`REMOVED_FORMAT_CODE`.
    """

    code = REMOVED_FORMAT_CODE

    def __init__(self, removed: RemovedFormat, *, action: str = "imported") -> None:
        """Build the error with the standard message.

        Args:
            removed: The removed format.
            action: What was refused, as a past participle (``imported``, ``converted``,
                ``exported``).
        """
        self.removed = removed
        self.message = removed_format_message(removed, action=action)
        super().__init__(self.message)

    def as_detail(self) -> Dict[str, object]:
        """The typed error body every import refusal uses: code, category, message, remediation.

        Returns:
            The ``detail`` payload of a REST refusal, plus ``format`` (the removed key).
        """
        from .intake_error_taxonomy import descriptor_for

        descriptor = descriptor_for(self.code)
        return {
            "code": self.code,
            "category": descriptor.category.value if descriptor else "format",
            "message": self.message,
            "remediation": descriptor.remediation if descriptor else "",
            "retriable": False,
            "format": self.removed.key,
        }


def removed_format_for(name: Optional[str]) -> Optional[RemovedFormat]:
    """Return the removed format ``name`` names, by key or alias.

    Args:
        name: A format key, alias or ``source_format`` (any case, surrounding spaces ignored).

    Returns:
        The removed format, or ``None`` when ``name`` is empty or names a supported format.
    """
    if not isinstance(name, str):
        return None
    return _BY_NAME.get(name.strip().lower())


def is_removed_format(name: Optional[str]) -> bool:
    """Whether ``name`` (a key, alias or ``source_format``) is a removed format."""
    return removed_format_for(name) is not None


def removed_format_for_filename(filename: Optional[str]) -> Optional[RemovedFormat]:
    """Return the removed format a file's extension belongs to.

    Args:
        filename: The file's name or path (only the end of its last segment is read).

    Returns:
        The removed format, or ``None`` when the name has no ending only a removed format used.
    """
    if not isinstance(filename, str) or not filename.strip():
        return None
    name = PurePosixPath(filename.strip().lower().replace("\\", "/")).name
    for ending, entry in _BY_EXTENSION:
        if name.endswith(ending) and len(name) > len(ending):
            return entry
    return None


def removed_format_for_import(
    source_kind: Optional[str], filename: Optional[str] = None
) -> Optional[RemovedFormat]:
    """The removed format an import request asks for, if any.

    The requested ``source_kind`` decides when it is given. Without one, a file whose extension
    only a removed format used (``.cpy``, ``.dbd``, …) is named as that format, so the import is
    refused by name instead of failing in a parser that does not know the file.

    Args:
        source_kind: The request's format key or alias, or ``None`` to auto-detect.
        filename: The uploaded file's name, when known.

    Returns:
        The removed format, or ``None`` when the import may go ahead.
    """
    if isinstance(source_kind, str) and source_kind.strip():
        return removed_format_for(source_kind)
    return removed_format_for_filename(filename)


def removed_format_message(removed: RemovedFormat, *, action: str = "imported") -> str:
    """The user-facing message for a refused removed format.

    Args:
        removed: The removed format.
        action: What was refused, as a past participle.

    Returns:
        A sentence naming the format and its key, and saying why and what still works.
    """
    return (
        f"{removed.label} (`{removed.key}`) is no longer supported and cannot be {action}: "
        f"Apiome covers APIs only, and this format describes {removed.describes}. "
        "Items already in the API Library in this format stay listed read-only, with their original "
        "source downloadable."
    )


# A COBOL data-description entry at level 01 (``01 CUSTOMER-RECORD.``) and a PICTURE clause. Both
# are needed, so prose that mentions "PIC" or a numbered list does not read as a copybook.
_LEVEL_01_RE = re.compile(r"^[ \t]*(?:\d{6}\s+)?0?1\s+[A-Z0-9][A-Z0-9-]*(?:\s|\.|$)", re.I | re.M)
_PICTURE_RE = re.compile(r"\sPIC(?:TURE)?\s+(?:IS\s+)?[-+$9XAVSPZ*B0/(),.]+", re.I)


def looks_like_cobol_copybook(text: Optional[str]) -> bool:
    """Whether ``text`` looks like a COBOL copybook: a level-01 entry and a ``PIC`` clause.

    Kept so detection can still *name* a copybook and say it is no longer supported, now that
    the copybook reader is gone. A JSON document or an HL7 v2 message never matches.

    Args:
        text: The document text.

    Returns:
        ``True`` when the text has both a level-01 entry and a PICTURE clause.
    """
    if not isinstance(text, str) or not text.strip():
        return False
    head = text.lstrip()
    if head.startswith(("{", "[", "<", "MSH|")):
        return False
    return bool(_LEVEL_01_RE.search(text)) and bool(_PICTURE_RE.search(text))


def removed_format_names() -> List[str]:
    """Every name a removed format answers to (keys and aliases), lower case and sorted.

    Used where the check has to run outside Python, such as the SQL that queues auto-exports.

    Returns:
        The sorted names.
    """
    return sorted(_BY_NAME)


# A SQL data-definition statement at the start of a line (``CREATE TABLE``, ``ALTER TABLE`` …).
_SQL_DDL_RE = re.compile(
    r"^[ \t]*(?:CREATE\s+(?:OR\s+REPLACE\s+)?(?:(?:GLOBAL\s+|LOCAL\s+)?(?:TEMP(?:ORARY)?\s+)?|UNLOGGED\s+)?TABLE"
    r"|ALTER\s+TABLE)\s+\S",
    re.I | re.M,
)
# An ODCS contract names its kind (YAML or JSON spelling).
_ODCS_KIND_RE = re.compile(r"""^[ \t]*["']?kind["']?\s*:\s*["']?DataContract["']?\s*,?\s*$""", re.M)
# A compiled dbt manifest names its schema; a properties file opens a ``models:`` or ``sources:`` list
# under ``version: 2``.
_DBT_MANIFEST_RE = re.compile(r"schemas\.getdbt\.com/dbt/")
_DBT_VERSION_RE = re.compile(r"^version\s*:\s*2\s*$", re.M)
_DBT_BLOCK_RE = re.compile(r"^(?:models|sources|seeds|snapshots|exposures|semantic_models)\s*:\s*$", re.M)


def looks_like_removed_format(text: Optional[str]) -> Optional[RemovedFormat]:
    """Name the removed format ``text`` is written in, when its content makes that plain.

    Kept so detection can still *name* such a document and say it is no longer supported, now that
    the readers are gone. Deliberately narrow, so a supported document is never claimed: a COBOL
    copybook (:func:`looks_like_cobol_copybook`), a SQL script with a ``CREATE TABLE`` or
    ``ALTER TABLE`` statement, an ODCS contract (``kind: DataContract``), and a dbt manifest or
    properties file. Kafka Connect, Arrow and Iceberg documents are plain JSON with no marker of
    their own and are recognised by name or file ending only.

    Args:
        text: The document text.

    Returns:
        The removed format, or ``None`` when the text is not recognisably one.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    if looks_like_cobol_copybook(text):
        return REMOVED_FORMATS["cobolcopybook"]
    structured = text.lstrip().startswith(("{", "[", "<"))
    if _ODCS_KIND_RE.search(text):
        return REMOVED_FORMATS["odcs"]
    if _DBT_MANIFEST_RE.search(text) or (
        not structured and _DBT_VERSION_RE.search(text) and _DBT_BLOCK_RE.search(text)
    ):
        return REMOVED_FORMATS["dbt"]
    if not structured and _SQL_DDL_RE.search(text):
        return REMOVED_FORMATS["sql-ddl"]
    return None


def removed_formats_in_targets(targets: Optional[Iterable[Any]]) -> List[RemovedFormat]:
    """The removed formats a saved export's target list names, in order, each once.

    Args:
        targets: A preset's stored targets: ``[{"target": "sql-ddl", "options": {…}}, …]``, or
            bare target names. Anything else is ignored.

    Returns:
        The removed formats targeted; empty when every target is still supported.
    """
    found: List[RemovedFormat] = []
    for entry in targets or []:
        name = entry.get("target") if isinstance(entry, Mapping) else entry
        removed = removed_format_for(name)
        if removed is not None and removed not in found:
            found.append(removed)
    return found


def disabled_reason_for_targets(targets: Optional[Iterable[Any]]) -> Optional[str]:
    """Why a saved export (a preset, or an auto-export rule running one) is disabled, if it is.

    Args:
        targets: The preset's stored targets (see :func:`removed_formats_in_targets`).

    Returns:
        A sentence naming every removed format targeted and what to do, or ``None`` when the
        saved export is still usable.
    """
    removed = removed_formats_in_targets(targets)
    if not removed:
        return None
    names = ", ".join(f"{entry.label} (`{entry.key}`)" for entry in removed)
    verb = "is" if len(removed) == 1 else "are"
    return (
        f"Disabled: it exports to {names}, which {verb} no longer supported. Apiome covers APIs "
        "only. Edit it to remove that target, or delete it."
    )
