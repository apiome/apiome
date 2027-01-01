#!/usr/bin/env python3
"""PostgreSQL's numbers for the test stack's metrics database (OPS-1.23, #8196).

Production collects PostgreSQL with ``postgres-exporter`` (``docker-compose.prod.yml``). The test stack
must run without Docker, so this small server stands in for it: it runs the same queries
(``deploy/metrics/postgres-queries.yml``) at each collection, and publishes the same metrics.

With PostgreSQL stopped it says ``pg_up 0`` and publishes nothing else, as the real one does. That is how
the Operations page learns that the database is unreachable. A query that fails (the extension
``pg_stat_statements`` is not there) leaves the others as they are.

``scripts/test-stack.sh up --with metrics`` runs it, with the packages of apiome-rest; by hand:

    DATABASE_URL=postgresql://… uv run --project apiome-rest python scripts/test-stack/postgres_exporter.py --port 9187
"""

from __future__ import annotations

import argparse
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Sequence

QUERIES = Path(__file__).resolve().parents[2] / "deploy" / "metrics" / "postgres-queries.yml"

#: Seconds to wait for PostgreSQL to take a connection, and for one query.
CONNECT_TIMEOUT, STATEMENT_TIMEOUT = 2, 5


def load_queries(path: Path = QUERIES) -> Dict[str, Dict[str, Any]]:
    """The queries production's collector runs: by name, each with its ``query`` and ``metrics``."""
    import yaml

    return yaml.safe_load(path.read_text())


def _escape(value: object) -> str:
    """A label's value as the Prometheus format writes it."""
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def metric_lines(
    name: str, columns: Iterable[Mapping[str, Mapping[str, str]]], rows: Sequence[Mapping[str, Any]]
) -> List[str]:
    """One query's rows as lines of the Prometheus format.

    Args:
        name: The query's name, the start of each metric's.
        columns: Its ``metrics``: each column with its ``usage`` (``LABEL``, ``GAUGE`` or ``COUNTER``).
        rows: What it returned.

    Returns:
        ``<name>_<column>{labels} value`` for every column that is a number; none for a missing value.
    """
    usage = {column: str(spec["usage"]) for entry in columns for column, spec in entry.items()}
    lines = []
    for row in rows:
        labels = ",".join(f'{column}="{_escape(row[column])}"' for column in usage if usage[column] == "LABEL")
        for column, kind in usage.items():
            if kind != "LABEL" and row[column] is not None:
                lines.append(f"{name}_{column}{{{labels}}} {float(row[column])}")
    return lines


def collect(database_url: str, queries: Mapping[str, Mapping[str, Any]]) -> str:
    """Run every query now. ``pg_up 0`` alone when PostgreSQL does not answer."""
    import psycopg2
    import psycopg2.extras

    try:
        connection = psycopg2.connect(
            database_url,
            connect_timeout=CONNECT_TIMEOUT,
            application_name="apiome-metrics",
            options=f"-c statement_timeout={STATEMENT_TIMEOUT * 1000}",
            cursor_factory=psycopg2.extras.RealDictCursor,
        )
    except psycopg2.Error:
        return "pg_up 0\n"
    lines = ["pg_up 1"]
    try:
        connection.autocommit = True
        for name, spec in queries.items():
            try:
                with connection.cursor() as cursor:
                    cursor.execute(spec["query"])
                    lines += metric_lines(name, spec["metrics"], cursor.fetchall())
            except psycopg2.Error as error:
                if connection.closed:
                    return "pg_up 0\n"
                print(f"{name}: {str(error).strip().splitlines()[0]}", file=sys.stderr, flush=True)
    finally:
        connection.close()
    return "\n".join(lines) + "\n"


def serve(database_url: str, port: int) -> ThreadingHTTPServer:
    """A server on ``127.0.0.1:port`` that collects at each ``GET /metrics``; not started yet."""
    queries = load_queries()

    class Metrics(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - http.server's name
            body = collect(database_url, queries).encode() if self.path == "/metrics" else b"ok\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Metrics)


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--port", type=int, default=9187, help="the port to listen on, on 127.0.0.1 (default 9187)")
    args = parser.parse_args(argv)
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        parser.error("set DATABASE_URL to the PostgreSQL to read")
    serve(database_url, args.port).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
