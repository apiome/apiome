"""
The ``apiome pact`` command list as JSON, for the CLI ↔ UI parity gate (PFX-8.2, #7299).

Every ``apiome pact`` command must have a screen in the Pacts workspace, and every Pacts
write screen must have a command. The UI's jest suite cannot import Typer, so this module renders
the command tree to ``apiome-cli/pact-commands.json`` (one entry per command: its name, summary,
positional arguments and option flags) and ``apiome-ui/tests/pact-parity-ledger.test.ts`` reads that
file beside ``docs/pact-parity-ledger.json``.

``tests/test_pact_command_list.py`` renders the list in memory and compares it with the committed
file, so a new command (or a renamed flag) fails CI until the file is regenerated — and the
regenerated file then fails the UI gate until the ledger has a row for it.

Regenerate from ``apiome-cli``::

    uv run python scripts/export_pact_commands.py
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import typer

from apiome_cli.command_list import group_commands, render_group_commands

#: Where the list is committed, relative to the monorepo root.
PACT_COMMANDS_FILE = Path("apiome-cli/pact-commands.json")

#: The command that rewrites :data:`PACT_COMMANDS_FILE`.
REGENERATE_COMMAND = "cd apiome-cli && uv run python scripts/export_pact_commands.py"

#: The group the list describes.
GROUP = "pact"


def pact_commands(app: typer.Typer | None = None) -> list[dict[str, Any]]:
    """Every visible ``apiome pact`` command, by name.

    :param app: A Typer app holding the ``pact`` group; defaults to :data:`apiome_cli.main.app`.
    :returns: One dict per command: ``name``, ``summary``, ``arguments`` and ``options``.
    :raises LookupError: When the app has no ``pact`` group.
    """
    return group_commands(GROUP, app)


def render_pact_commands(app: typer.Typer | None = None) -> str:
    """The committed file's content: stable, two-space indented JSON with a trailing newline.

    :param app: As for :func:`pact_commands`.
    :returns: The JSON text.
    """
    return render_group_commands(
        GROUP,
        script="apiome-cli/scripts/export_pact_commands.py",
        test="apiome-ui/tests/pact-parity-ledger.test.ts",
        ledger="docs/pact-parity-ledger.json",
        app=app,
    )
