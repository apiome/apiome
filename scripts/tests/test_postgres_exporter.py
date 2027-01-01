"""PostgreSQL's numbers on the test stack: ``scripts/test-stack/postgres_exporter.py`` (OPS-1.23, #8196).

It stands in for production's collector, so it must publish what that one does. Run with apiome-rest's
packages: ``uv run --project apiome-rest python -m unittest scripts/tests/test_postgres_exporter.py``.
"""

from __future__ import annotations

import importlib.util
import re
import threading
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXPORTER = ROOT / "scripts" / "test-stack" / "postgres_exporter.py"

_spec = importlib.util.spec_from_file_location("postgres_exporter", EXPORTER)
assert _spec and _spec.loader
postgres_exporter = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(postgres_exporter)

HAS_PACKAGES = all(importlib.util.find_spec(name) for name in ("psycopg2", "yaml"))


class MetricLinesTest(unittest.TestCase):
    """A query's rows in the Prometheus format."""

    def test_labels_and_numbers(self) -> None:
        columns = [
            {"table_name": {"usage": "LABEL"}},
            {"size_bytes": {"usage": "GAUGE"}},
            {"dead": {"usage": "COUNTER"}},
        ]
        rows = [{"table_name": 'a"b\\c', "size_bytes": 12, "dead": None}]
        self.assertEqual(
            postgres_exporter.metric_lines("apiome_pg_table", columns, rows),
            ['apiome_pg_table_size_bytes{table_name="a\\"b\\\\c"} 12.0'],
        )


@unittest.skipUnless(HAS_PACKAGES, "needs apiome-rest's packages (psycopg2, yaml)")
class PostgresExporterTest(unittest.TestCase):
    """The server, and the queries it shares with production."""

    def test_it_publishes_the_metrics_the_panels_read(self) -> None:
        published = {
            f"{name}_{column}"
            for name, spec in postgres_exporter.load_queries().items()
            for entry in spec["metrics"]
            for column in entry
        }
        panels = (ROOT / "apiome-rest" / "src" / "app" / "monitor_panels.py").read_text()
        read = set(re.findall(r"\bapiome_pg_[a-z0-9_]+(?=[\[{])", panels))
        self.assertTrue(read)
        self.assertLessEqual(read, published)

    def test_with_postgresql_stopped_it_says_so_and_nothing_else(self) -> None:
        server = postgres_exporter.serve("postgresql://nobody@127.0.0.1:1/none", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/metrics", timeout=10) as answer:
            self.assertEqual(answer.read(), b"pg_up 0\n")


if __name__ == "__main__":
    unittest.main()
