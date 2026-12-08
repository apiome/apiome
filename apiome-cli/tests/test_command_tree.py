"""Guards that the command tree, ``commands/`` and the hand-written docs agree (#7878, #7712).

The CLI once shipped command modules that ``main.py`` never registered, commands whose whole body
was "not supported", and README / AGENTS.md sections describing both. These tests fail when any of
the three comes back.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import click
import pytest
import typer
from typer.core import TyperGroup
from typer.testing import CliRunner

from apiome_cli.exit_codes import EXIT_SUCCESS
from apiome_cli.main import app

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
COMMANDS_DIR = PACKAGE_ROOT / "src" / "apiome_cli" / "commands"
DOCS = ("README.md", "AGENTS.md")

#: Commands removed by #7712. Each must stay unknown to the CLI.
REMOVED_COMMANDS = (
    "api-keys",
    "list-api-keys",
    "tokens",
    "integrations",
    "workflows",
    "repos add",
    "repos scan",
    "repos inspect",
    "repos import",
    "repos imports",
    "repos verify",
    "spec download-original",
    "types publish",
    "types unpublish",
)

#: Stubs that hide working server adapters; #7689 wires them up instead of removing them.
STUBS_AWAITING_WIRING = {"import json-schema", "import json-schema-type"}

#: Groups that take an argument or a registry format where a subcommand name would go
#: (``import <format>``, ``export <format>``, ``contract runs <slug>``, ``repository refresh <repo>``).
OPEN_GROUPS = {"import", "export", "contract runs", "repository refresh"}

#: An ``apiome …`` invocation: at the start of a shell line, after ``$ ``, or opening a code span.
INVOCATION = re.compile(r"(?:^\s*(?:\$ )?|`)apiome ([^`\n#|;&>]+)", re.MULTILINE)
#: A command word (placeholders such as ``<uuid>``, options and file names are not).
WORD = re.compile(r"^[a-z][a-z0-9-]*$")

runner = CliRunner()


def _walk(command: click.Command, path: str = "") -> Iterator[tuple[str, click.Command]]:
    """Yield ``(path, command)`` for ``command`` and everything registered under it."""
    yield path, command
    for name, child in getattr(command, "commands", {}).items():
        yield from _walk(child, f"{path} {name}".strip())


def _command_tree() -> dict[str, click.Command]:
    """Return every registered command and group, keyed by its space-separated path."""
    return dict(_walk(typer.main.get_command(app)))


@pytest.mark.parametrize("command", REMOVED_COMMANDS)
def test_removed_command_is_unknown(command: str) -> None:
    """A removed command is "No such command", not a stub that accepts arguments."""
    assert command not in _command_tree()
    assert runner.invoke(app, [*command.split(), "--help"]).exit_code != EXIT_SUCCESS


def test_every_command_function_under_commands_is_registered() -> None:
    """No ``@….command`` / ``@….callback`` in ``commands/`` is left out of the tree."""
    registered = {
        (command.callback.__module__, command.callback.__name__)
        for command in _command_tree().values()
        if command.callback is not None
    }
    declared: set[tuple[str, str]] = set()
    for source in COMMANDS_DIR.glob("*.py"):
        module = f"apiome_cli.commands.{source.stem}"
        for node in ast.parse(source.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.FunctionDef) and any(
                isinstance(decorator, ast.Call)
                and isinstance(decorator.func, ast.Attribute)
                and decorator.func.attr in {"command", "callback"}
                for decorator in node.decorator_list
            ):
                declared.add((module, node.name))

    assert declared, "expected to find decorated command functions"
    assert sorted(declared - registered) == []


def test_every_module_under_commands_is_imported() -> None:
    """Each module in ``commands/`` is reachable by imports from ``main.py``."""
    modules = {source.stem for source in COMMANDS_DIR.glob("*.py") if source.stem != "__init__"}
    reached: set[str] = set()
    pending = [PACKAGE_ROOT / "src" / "apiome_cli" / "main.py"]
    while pending:
        for node in ast.walk(ast.parse(pending.pop().read_text(encoding="utf-8"))):
            if not isinstance(node, ast.ImportFrom) or node.module is None:
                continue
            if node.module == "apiome_cli.commands":
                names = {alias.name for alias in node.names}
            else:
                names = {node.module.removeprefix("apiome_cli.commands.")}
            for name in (names & modules) - reached:
                reached.add(name)
                pending.append(COMMANDS_DIR / f"{name}.py")

    assert sorted(modules - reached) == []


def _is_unconditional_refusal(name: str, functions: dict[str, ast.FunctionDef]) -> bool:
    """True when ``name`` only discards its arguments, says "not supported" and exits.

    A body that is a single call to another function of the module is judged by that function.

    Args:
        name: The function to judge.
        functions: The module's top-level functions, keyed by name.
    """
    body = [
        statement
        for statement in functions[name].body
        if not isinstance(statement, ast.Delete)
        and not (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant))
    ]
    if not body or not all(isinstance(statement, (ast.Expr, ast.Raise)) for statement in body):
        return False
    if len(body) == 1 and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Call):
        target = ast.unparse(body[0].value.func)
        if target in functions and target != name:
            return _is_unconditional_refusal(target, functions)
    text = " ".join(ast.unparse(statement) for statement in body).lower()
    return "not_supported" in text or "not supported" in text


def test_no_command_always_refuses() -> None:
    """No command parses its options only to say it is not supported."""
    refusing: set[str] = set()
    for source in COMMANDS_DIR.glob("*.py"):
        functions = {
            node.name: node
            for node in ast.parse(source.read_text(encoding="utf-8")).body
            if isinstance(node, ast.FunctionDef)
        }
        for path, command in _command_tree().items():
            callback = command.callback
            if callback is None or callback.__module__ != f"apiome_cli.commands.{source.stem}":
                continue
            if _is_unconditional_refusal(callback.__name__, functions):
                refusing.add(path)

    assert refusing == STUBS_AWAITING_WIRING


def _unknown_command(words: list[str], tree: dict[str, click.Command]) -> str | None:
    """Return the first part of an invocation that names no command, or ``None``.

    Args:
        words: The invocation after ``apiome``, split on whitespace.
        tree: The registered commands, keyed by path.
    """
    # Root options come first (``apiome --json projects list``): skip to the first command.
    start = next((index for index, word in enumerate(words) if word in tree), None)
    if start is None:
        first = next((word for word in words if WORD.match(word)), None)
        return None if first is None or words[0].startswith("-") else first
    path = words[start]
    for word in words[start + 1 :]:
        group = tree[path]
        if not isinstance(group, TyperGroup) or path in OPEN_GROUPS or not WORD.match(word):
            return None
        if f"{path} {word}" not in tree:
            return f"{path} {word}"
        path = f"{path} {word}"
    return None


@pytest.mark.parametrize("name", DOCS)
def test_documented_commands_exist(name: str) -> None:
    """Every ``apiome …`` invocation in the hand-written docs names a registered command."""
    text = (PACKAGE_ROOT / name).read_text(encoding="utf-8").replace("\\\n", " ")
    tree = _command_tree()
    unknown = {
        missing
        for match in INVOCATION.finditer(text)
        if (missing := _unknown_command(match.group(1).split(), tree)) is not None
    }
    assert sorted(unknown) == []


def test_agents_command_table_lists_registered_commands() -> None:
    """The first column of AGENTS.md's command table names registered root commands."""
    text = (PACKAGE_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    table = text.split("## Commands (Typer)", 1)[1].split("Global flags", 1)[0]
    names = re.findall(r"^\| `([^`]+)` \|", table, re.MULTILINE)

    assert names, "expected command rows"
    assert sorted(set(names) - set(_command_tree())) == []
