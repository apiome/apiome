"""
The ``apiome contract`` command list as JSON, for the CLI ↔ UI parity gate (SCT-6.9, #7411).

Every ``apiome contract`` command must have a screen in the Contracts workspace, and every Contracts
write route must have a command. This renders the command tree to ``apiome-cli/contract-commands.json``;
``apiome-ui/tests/contract-parity-ledger.test.ts`` reads it beside ``docs/contract-parity-ledger.json``.
``tests/test_contract_command_list.py`` compares the committed file with a fresh render, so a new
command (or a renamed flag) fails CI until the file is regenerated — and the regenerated file then
fails the UI gate until the ledger has a row for it. The shared reader is
:mod:`apiome_cli.command_list`; ``apiome contract runs`` is listed command by command.

Regenerate from ``apiome-cli``::

    uv run python scripts/export_contract_commands.py
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import typer

from apiome_cli.command_list import group_commands, render_group_commands

#: Where the list is committed, relative to the monorepo root.
CONTRACT_COMMANDS_FILE = Path("apiome-cli/contract-commands.json")

#: The command that rewrites :data:`CONTRACT_COMMANDS_FILE`.
REGENERATE_COMMAND = "cd apiome-cli && uv run python scripts/export_contract_commands.py"

#: The group the list describes.
GROUP = "contract"


def contract_commands(app: typer.Typer | None = None) -> list[dict[str, Any]]:
    """Every visible ``apiome contract`` command, by name.

    :param app: A Typer app holding the ``contract`` group; defaults to :data:`apiome_cli.main.app`.
    :returns: One dict per command: ``name``, ``summary``, ``arguments`` and ``options``.
    :raises LookupError: When the app has no ``contract`` group.
    """
    return group_commands(GROUP, app)


def render_contract_commands(app: typer.Typer | None = None) -> str:
    """The committed file's content: stable, two-space indented JSON with a trailing newline.

    :param app: As for :func:`contract_commands`.
    :returns: The JSON text.
    """
    return render_group_commands(
        GROUP,
        script="apiome-cli/scripts/export_contract_commands.py",
        test="apiome-ui/tests/contract-parity-ledger.test.ts",
        ledger="docs/contract-parity-ledger.json",
        app=app,
    )
