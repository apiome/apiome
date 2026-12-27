"""Every SQL statement a service runs, checked against its database role (REL-17, #8107).

apiome-mcp and apiome-mock each sign in as a role that may do only what their statements need
(migration V517). A statement that needs a right nobody granted must fail in CI, not in production,
so this module reads the statements out of the service's source and asks PostgreSQL about each one:

* :func:`source_statements` finds every ``….execute(…)`` call of a package. A literal, a module
  constant or an f-string of those is read from the source. A function that runs the statement it is
  given is named by the test, and its callers are read the same way. Anything built at run time must
  be listed by the test; a call that is not listed, or a listed call that is gone, is an error.
* :func:`refusals` runs ``EXPLAIN (GENERIC_PLAN)`` on each as the role. PostgreSQL checks the rights
  to every table and column a statement names before it plans it, whatever rows exist, and
  ``EXPLAIN`` runs nothing.

``EXPLAIN`` does not look inside functions or triggers: the tests run those for real. The services'
other database tests connect as the role as well (:func:`role_options`), and leave it only to prepare
and read their own rows (:func:`as_owner`).

apiome-mock's tests import this module too (``pythonpath`` in both ``pyproject.toml`` files).
"""

from __future__ import annotations

import ast
import importlib
import re
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

import psycopg

#: Method names that send a statement to the database.
_EXECUTE = {"execute", "executemany"}

_PLACEHOLDER = re.compile(r"%%|%s|%\((\w+)\)s")
_EXPLAINABLE = re.compile(r"\s*(SELECT|WITH|INSERT|UPDATE|DELETE)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Statement:
    """One statement and the call that runs it.

    Attributes:
        call: ``<module>.<function>: <first argument>``, as in the source.
        sql: The statement, with psycopg placeholders.
    """

    call: str
    sql: str


def _resolve(module: ModuleType, argument: ast.expr) -> str | None:
    """The text of an ``execute`` argument when the module's own constants decide it, else ``None``."""
    if not isinstance(argument, ast.Constant | ast.Name | ast.JoinedStr):
        return None
    try:
        value = eval(compile(ast.Expression(argument), "<statement>", "eval"), dict(vars(module)))  # noqa: S307
    except NameError:  # a local variable
        return None
    return value if isinstance(value, str) else None


def _statement_calls(tree: ast.Module, runners: Mapping[str, int]) -> Iterable[tuple[str, ast.expr]]:
    """``(enclosing function, statement argument)`` of every call in a module that runs a statement.

    ``runners`` are the module's functions that run the statement they are given, with the position
    of that argument: their callers count, their own ``execute`` does not.
    """

    def visit(node: ast.AST, function: str) -> Iterable[tuple[str, ast.expr]]:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            function = node.name
        if isinstance(node, ast.Call):
            called = node.func
            if isinstance(called, ast.Attribute) and called.attr in _EXECUTE and function not in runners:
                yield function, node.args[0]
            elif isinstance(called, ast.Name) and called.id in runners:
                yield function, node.args[runners[called.id]]
        for child in ast.iter_child_nodes(node):
            yield from visit(child, function)

    return visit(tree, "<module>")


def _exists(package: str, name: str) -> bool:
    """Whether ``<module>.<function>`` exists in ``package``."""
    module, _, function = name.rpartition(".")
    return hasattr(importlib.import_module(f"{package}.{module}"), function)


def source_statements(
    package: str, *, runners: Mapping[str, int], built: Mapping[str, Sequence[str]], only: str | None = None
) -> list[Statement]:
    """Every statement the modules of ``package`` run.

    Args:
        package: An importable package, for example ``apiome_mcp``.
        runners: The functions that run a statement they are given, as ``<module>.<function>``,
            with the position of that argument. They must be called in their own module only.
        built: The statements of the calls whose text is built at run time, by call
            (:attr:`Statement.call`): every shape the code can build.
        only: Read this one module instead of all of them.

    Returns:
        The statements, in file order.

    Raises:
        AssertionError: A call is neither readable from the source nor in ``built``; or ``built`` or
            ``runners`` names something that no longer exists.
    """
    root = Path(str(importlib.import_module(package).__file__)).parent
    found: list[Statement] = []
    unknown: list[str] = []
    used: set[str] = set()
    gone = {runner for runner in runners if not _exists(package, runner)}
    assert not gone, f"no longer in the source: {sorted(gone)}"
    for path in sorted(root.rglob("*.py")):
        if path.name == "__main__.py":
            continue
        name = ".".join(path.relative_to(root).with_suffix("").parts)
        if only is not None and name != only:
            continue
        own = {r.rpartition(".")[2]: at for r, at in runners.items() if r.rpartition(".")[0] == name}
        calls = list(_statement_calls(ast.parse(path.read_text(encoding="utf-8")), own))
        if not calls:
            continue
        module = importlib.import_module(f"{package}.{name}")
        for function, argument in calls:
            call = f"{name}.{function}: {ast.unparse(argument)}"
            text = _resolve(module, argument)
            if text is not None:
                found.append(Statement(call, text))
            elif call in built:
                used.add(call)
                found.extend(Statement(call, sql) for sql in built[call])
            else:
                unknown.append(call)
    assert not unknown, f"built at run time: list what these calls run, in this test: {unknown}"
    assert used == set(built), f"no longer in the source: {sorted(set(built) - used)}"
    return found


def generic_sql(sql: str) -> str:
    """``sql`` with psycopg's placeholders written as PostgreSQL's (``%s`` → ``$1``, ``%%`` → ``%``)."""
    names: list[str | None] = []

    def number(match: re.Match[str]) -> str:
        if match.group(0) == "%%":
            return "%"
        name = match.group(1)
        if name is None or name not in names:
            names.append(name)
            return f"${len(names)}"
        return f"${names.index(name) + 1}"

    return _PLACEHOLDER.sub(number, sql)


def refusal(conn: psycopg.Connection[Any], sql: str) -> str | None:
    """Why PostgreSQL refuses ``sql`` to the connection's current role, or ``None``.

    Args:
        conn: A connection inside a transaction, with the role set.
        sql: One statement, with psycopg placeholders. A ``SELECT``, ``INSERT``, ``UPDATE`` or
            ``DELETE`` is planned and not run; anything else (``LISTEN``, ``SET LOCAL``) is run.
    """
    text = generic_sql(sql)
    if _EXPLAINABLE.match(text):
        text = f"EXPLAIN (GENERIC_PLAN) {text}"
    try:
        with conn.transaction():
            conn.execute(text.encode())
    except psycopg.Error as exc:
        return str(exc).splitlines()[0]
    return None


def refusals(conn: psycopg.Connection[Any], statements: Iterable[Statement]) -> list[str]:
    """``<call> — <reason>`` for each statement refused to the connection's current role."""
    return [f"{s.call} — {reason}" for s in statements if (reason := refusal(conn, s.sql)) is not None]


def functions_named(conn: psycopg.Connection[Any], statements: Iterable[Statement]) -> set[str]:
    """The functions of the ``apiome`` schema that the statements call."""
    rows = conn.execute(
        "SELECT DISTINCT proname FROM pg_catalog.pg_proc WHERE pronamespace = 'apiome'::regnamespace"
    ).fetchall()
    return names_used(statements) & {row[0] for row in rows}


def tables_with_rights(conn: psycopg.Connection[Any], role: str) -> set[str]:
    """The tables and views of the ``apiome`` schema on which ``role`` has any right at all."""
    rows = conn.execute(
        """
        SELECT c.relname FROM pg_catalog.pg_class c
         WHERE c.relnamespace = 'apiome'::regnamespace AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
           AND (has_any_column_privilege(%(role)s, c.oid, 'SELECT, INSERT, UPDATE, REFERENCES')
                OR has_table_privilege(%(role)s, c.oid, 'DELETE, TRUNCATE, TRIGGER'))
        """,
        {"role": role},
    ).fetchall()
    return {row[0] for row in rows}


def names_used(statements: Iterable[Statement]) -> set[str]:
    """Every ``apiome.<name>`` the statements mention (tables, views and functions alike)."""
    return {name for s in statements for name in re.findall(r"\bapiome\.([a-z_0-9]+)", s.sql)}


def role_options(role: str) -> str:
    """The ``options`` of a connection whose session acts as ``role`` from the start.

    The test database is signed in to as a superuser, who may take any role; the roles themselves
    cannot sign in there.
    """
    return f"-c role={role}"


@asynccontextmanager
async def as_owner(pool: Any) -> AsyncIterator[Any]:
    """A connection of ``pool`` in a transaction as the signed-in user again: for a test's own rows."""
    async with pool.connection() as conn, conn.transaction():
        await conn.execute("SET LOCAL ROLE NONE")
        yield conn
