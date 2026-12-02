"""The committed ``apiome contract`` command list stays in step with the CLI (SCT-6.9, #7411).

``apiome-cli/contract-commands.json`` is what the UI's parity gate reads; were it stale, a new
command could ship without a ledger row and nothing would notice.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import typer

from apiome_cli.contract_command_list import (
    CONTRACT_COMMANDS_FILE,
    REGENERATE_COMMAND,
    contract_commands,
    render_contract_commands,
)

MONOREPO = Path(__file__).resolve().parents[2]


def test_the_committed_list_matches_the_cli() -> None:
    committed = (MONOREPO / CONTRACT_COMMANDS_FILE).read_text(encoding="utf-8")
    assert committed == render_contract_commands(), f"stale: regenerate with `{REGENERATE_COMMAND}`"


def test_every_contract_command_is_listed_and_sub_groups_command_by_command() -> None:
    names = {entry["name"] for entry in contract_commands()}
    assert {"check", "trace", "test", "suite", "push", "pull", "list", "show", "delete", "restore"} <= names
    assert {"runs list", "runs show"} <= names and "runs" not in names


def test_the_list_is_sorted_and_the_file_is_stable_json() -> None:
    document = json.loads(render_contract_commands())
    names = [entry["name"] for entry in document["commands"]]
    assert names == sorted(names)
    assert document["group"] == "apiome contract"
    assert "contract-parity-ledger.json" in document["$comment"]
    assert render_contract_commands().endswith("}\n")


def test_an_entry_names_its_arguments_and_long_flags_but_not_help() -> None:
    entry = next(e for e in contract_commands() if e["name"] == "test")
    assert entry["arguments"] == ["[path]..."]
    assert "--junit" in entry["options"] and "--help" not in entry["options"]


def test_an_app_without_a_contract_group_is_refused() -> None:
    root = typer.Typer()

    @root.command("other")
    def other() -> None:
        """Other."""

    @root.command("more")
    def more() -> None:
        """More."""

    with pytest.raises(LookupError, match="no `contract` command group"):
        contract_commands(root)
