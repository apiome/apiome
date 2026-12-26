"""Test utilities (importable from the tests package root on sys.path)."""

from __future__ import annotations

from io import BytesIO, TextIOWrapper

import re

ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")


def strip_ansi(text: str) -> str:
    """Remove terminal colour codes so help text assertions work in CI."""
    return ANSI_ESCAPE.sub("", text)


def utf8_stdin(text: str) -> TextIOWrapper:
    """Return a stand-in for ``sys.stdin`` whose byte buffer holds *text* as UTF-8.

    Args:
        text: What is piped to the command.

    Returns:
        A text stream with a ``buffer``, as the real ``sys.stdin`` has.
    """
    return TextIOWrapper(BytesIO(text.encode("utf-8")), encoding="utf-8")
