"""The server's exchange parsers and contract file reader are the CLI's — SCT-1.3 (#7376), SCT-3.5 (#7389).

The check engine and ``apiome contract`` must read a payload the same way, so
``app/contract_exchange*.py`` are copies of ``apiome_cli/contract_exchange*.py`` (the two packages
share no code), and the JSON Schema apiome-rest serves is the file the CLI embeds. This test fails
when one is changed without the other.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

_REST = Path(__file__).resolve().parents[1] / "src" / "app"
_CLI = Path(__file__).resolve().parents[2] / "apiome-cli" / "src" / "apiome_cli"

MODULES = (
    "contract_exchange.py",
    "contract_exchange_har.py",
    "contract_exchange_http.py",
    "contract_exchange_curl.py",
    "contract_exchange_sources.py",
    "contract_exchange_message.py",
    "contract_exchange_graphql.py",
    "contract_exchange_grpc.py",
    "contract_file.py",
    "contract_payload.py",
    "workflow_run_trace.py",
)


def _code(path: Path) -> str:
    """The module's syntax tree without its docstring, as text (formatting and comments do not count)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    first = tree.body[0]
    if isinstance(first, ast.Expr) and isinstance(getattr(first, "value", None), ast.Constant):
        tree.body = tree.body[1:]
    return ast.dump(tree)


def _require_cli() -> None:
    if not _CLI.exists():
        pytest.skip("apiome-cli is not checked out beside apiome-rest (a packaged image)")


@pytest.mark.parametrize("module", MODULES)
def test_the_server_copy_matches_the_cli_module(module: str) -> None:
    """Both files hold the same code; only the module docstring may differ."""
    _require_cli()
    assert _code(_REST / module) == _code(_CLI / module), (
        f"app/{module} and apiome_cli/{module} differ: change both together"
    )


def test_the_served_schema_is_the_embedded_schema() -> None:
    """``data/contract_exchange_v1_schema.json`` and the CLI's copy are the same document."""
    _require_cli()
    served = json.loads((_REST / "data" / "contract_exchange_v1_schema.json").read_text(encoding="utf-8"))
    embedded = json.loads((_CLI / "contract_schemas" / "contract-exchange.v1.json").read_text(encoding="utf-8"))
    assert served == embedded


def test_the_served_contract_file_schema_is_the_embedded_schema() -> None:
    """``data/contract_file_v1_schema.json`` and the CLI's copy are the same document (SCT-3.5)."""
    _require_cli()
    served = json.loads((_REST / "data" / "contract_file_v1_schema.json").read_text(encoding="utf-8"))
    embedded = json.loads((_CLI / "contract_schemas" / "contract.v1.json").read_text(encoding="utf-8"))
    assert served == embedded
