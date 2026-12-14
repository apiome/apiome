"""Formats Apiome no longer supports — SCP-3 (#8015).

Apiome imports and exports **APIs only**. The mainframe record-layout formats describe stored
data and 3270 screens rather than APIs, so their adapters, emitters and analyzers were removed
(decided 2026-12-13), not hidden behind a flag:

* ``cobolcopybook`` — COBOL copybooks (import, and the copybook / PL/I export target);
* ``ims`` — IMS DBD and PSB macro source;
* ``natural-ddm`` — Natural / ADABAS DDM listings;
* ``pli`` — PL/I ``DECLARE`` structures;
* ``vsam-idcams`` — VSAM cluster definitions (IDCAMS);
* ``cics-bms`` — CICS BMS maps.

This module is what is left of them: their names, so that

* an **import** naming one (by key or alias), or a file whose extension only these formats used,
  fails with :data:`REMOVED_FORMAT_CODE` and a message naming the format
  (:func:`removed_format_message`), not a generic parse error;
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
from typing import Dict, Optional, Tuple

__all__ = [
    "REMOVED_FORMATS",
    "REMOVED_FORMAT_CODE",
    "REMOVED_FORMAT_NOTICE",
    "RemovedFormat",
    "RemovedFormatError",
    "is_removed_format",
    "looks_like_cobol_copybook",
    "removed_format_for",
    "removed_format_for_filename",
    "removed_format_for_import",
    "removed_format_message",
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
            catalog items carry.
        label: The display name used in messages (``COBOL copybook``).
        aliases: Other names a request could use for it (``cobol``, ``copybook``, …).
        extensions: File extensions (lower case, dot-prefixed) that only this format used, so a
            file carrying one is named as this format. Extensions other formats share (``.jcl``,
            ``.inc``) are deliberately absent.
    """

    key: str
    label: str
    aliases: Tuple[str, ...] = ()
    extensions: Tuple[str, ...] = ()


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
    )
}

_BY_NAME: Dict[str, RemovedFormat] = {
    name: entry for entry in REMOVED_FORMATS.values() for name in (entry.key, *entry.aliases)
}
_BY_EXTENSION: Dict[str, RemovedFormat] = {
    ext: entry for entry in REMOVED_FORMATS.values() for ext in entry.extensions
}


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
        filename: The file's name or path (only its last suffix is read).

    Returns:
        The removed format, or ``None`` when the name has no suffix only a removed format used.
    """
    if not isinstance(filename, str) or not filename.strip():
        return None
    return _BY_EXTENSION.get(PurePosixPath(filename.strip().lower()).suffix)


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
        "Apiome covers APIs only, and this format describes stored mainframe data or screens. "
        "Items already in the catalog in this format stay listed read-only, with their original "
        "source downloadable."
    )


# A COBOL data-description entry at level 01 (``01 CUSTOMER-RECORD.``) and a PICTURE clause. Both
# are needed, so prose that mentions "PIC" or a numbered list does not read as a copybook.
_LEVEL_01_RE = re.compile(r"^\s*(?:\d{6}\s+)?0?1\s+[A-Z0-9][A-Z0-9-]*(?:\s|\.|$)", re.I | re.M)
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
