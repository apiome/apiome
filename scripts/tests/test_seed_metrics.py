"""The test stack's metrics history: ``scripts/test-stack/seed_metrics.py`` (OPS-1.6, #8177).

The history must look like what the services publish, or the monitor API's queries find nothing
in it: the names and labels are checked against the panels' queries, counters only go up (but for
REST's restart), a histogram's buckets add up, and what is stopped is absent, not zero. A local
HTTP server stands in for the metrics database.

Run with: ``python3 -m unittest scripts/tests/test_seed_metrics.py``.
"""

from __future__ import annotations

import importlib.util
import json
import re
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[2]
SEEDER = ROOT / "scripts" / "test-stack" / "seed_metrics.py"
PANELS = ROOT / "apiome-rest" / "src" / "app" / "monitor_panels.py"

_spec = importlib.util.spec_from_file_location("seed_metrics", SEEDER)
assert _spec and _spec.loader
seed_metrics = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(seed_metrics)

#: A fixed end and a short history that still holds the last incident, the mock's stop and the hole.
END = 1_800_000_000
INTERVAL = 60


def _lines(days: float = 12.0) -> List[dict]:
    history = seed_metrics.History(END, days, INTERVAL)
    return [json.loads(line) for line in seed_metrics.series(history)]


class SeedMetricsTest(unittest.TestCase):
    """What the seeded history holds."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.lines = _lines()
        cls.by_name: Dict[str, List[dict]] = {}
        for line in cls.lines:
            cls.by_name.setdefault(line["metric"]["__name__"], []).append(line)

    def one(self, name: str, **labels: str) -> dict:
        found = [
            line
            for line in self.by_name[name]
            if all(line["metric"].get(key) == value for key, value in labels.items())
        ]
        self.assertEqual(len(found), 1, f"{name} {labels}")
        return found[0]

    def test_every_metric_a_panel_reads_is_seeded(self) -> None:
        source = PANELS.read_text()
        read = set(re.findall(r"\b(?:apiome|container|machine|node|caddy)_[a-z0-9_]+(?=[\[{])", source))
        self.assertTrue(read)
        self.assertLessEqual(read, set(self.by_name), "a panel reads a metric the seed does not write")
        self.assertIn("up", self.by_name)
        self.assertEqual(set(self.one("pg_up")["values"]), {1}, "PostgreSQL answered all along")

    def test_every_service_of_the_scrape_config_is_seeded(self) -> None:
        scrape = (ROOT / "deploy" / "metrics" / "scrape.yml").read_text()
        jobs = set(re.findall(r"job_name: (\S+)", scrape))
        self.assertEqual({line["metric"]["job"] for line in self.by_name["up"]}, jobs)

    def test_every_series_has_one_time_per_value_in_order(self) -> None:
        for line in self.lines:
            self.assertEqual(len(line["values"]), len(line["timestamps"]), line["metric"])
            self.assertEqual(line["timestamps"], sorted(set(line["timestamps"])), line["metric"])
            self.assertEqual(line["timestamps"][-1], END * 1000)

    def test_counters_only_go_up_but_for_rests_restart(self) -> None:
        for name, lines in self.by_name.items():
            if not name.endswith(("_total", "_bucket", "_count", "_sum")):
                continue
            for line in lines:
                drops = sum(1 for a, b in zip(line["values"], line["values"][1:]) if b < a)
                restarted = line["metric"]["job"] == "rest"
                self.assertLessEqual(drops, 1 if restarted else 0, line["metric"])
        count = self.one(
            "apiome_http_request_duration_seconds_count",
            job="rest",
            route="/v1/projects/{tenant_slug}",
            status_class="2xx",
        )
        self.assertEqual(sum(1 for a, b in zip(count["values"], count["values"][1:]) if b < a), 1)

    def test_a_histograms_buckets_add_up(self) -> None:
        labels = {"job": "rest", "route": "/v1/search/{tenant_slug}", "status_class": "2xx"}
        buckets = sorted(
            (
                line
                for line in self.by_name["apiome_http_request_duration_seconds_bucket"]
                if all(line["metric"][key] == value for key, value in labels.items())
            ),
            key=lambda line: float(line["metric"]["le"].replace("+Inf", "inf")),
        )
        self.assertEqual(len(buckets), 13)
        self.assertEqual(buckets[-1]["metric"]["le"], "+Inf")
        count = self.one("apiome_http_request_duration_seconds_count", **labels)
        for at in (0, len(count["values"]) // 2, -1):
            column = [line["values"][at] for line in buckets]
            self.assertEqual(column, sorted(column), "a bucket holds at least what the one under it holds")
            self.assertEqual(column[-1], count["values"][at])

    def test_what_was_not_read_is_absent_not_zero(self) -> None:
        history = seed_metrics.History(END, 12.0, INTERVAL)
        first, last = history.dark
        self.assertGreater(last, first)
        dark = {(history.start + i * INTERVAL) * 1000 for i in range(first, last)}
        for line in self.lines:
            self.assertFalse(dark & set(line["timestamps"]), line["metric"])
        # The mock stopped: `up` says 0, and its own series have no reading.
        first, last = history.mock_down
        stopped = {(history.start + i * INTERVAL) * 1000 for i in range(first, last)}
        up = self.one("up", job="mock")
        self.assertEqual({v for t, v in zip(up["timestamps"], up["values"]) if t in stopped}, {0})
        self.assertFalse(stopped & set(self.one("apiome_mock_streams_open")["timestamps"]))
        self.assertTrue(stopped <= set(self.one("up", job="rest")["timestamps"]))

    def test_the_last_incident_is_slow_and_failing(self) -> None:
        history = seed_metrics.History(END, 12.0, INTERVAL)
        worst = max(range(history.count), key=lambda i: history.incident[i])
        self.assertAlmostEqual(history.incident[worst], 1.0)
        self.assertEqual(history.incident[0], 0.0)
        waiting = self.one("apiome_jobs_oldest_waiting_seconds", kind="export.run")
        self.assertGreater(max(waiting["values"]), 300)
        self.assertLess(waiting["values"][0], 60)

    def test_job_types_and_failure_stages_have_the_names_the_app_uses(self) -> None:
        # A type seeded under another name would be drawn beside the live one of `--with worker`.
        app = ROOT / "apiome-rest" / "src" / "app"
        sources = "".join(path.read_text() for path in app.glob("*.py"))
        for kind, _waiting, _share in seed_metrics.JOB_KINDS:
            group, name = kind.split(".", 1)
            self.assertTrue(f'"{kind}"' in sources or (group == "sweep" and f'"{name}"' in sources), kind)
        stages = (app / "import_export_metrics.py").read_text()
        for _kind, _format, stage, _rate in seed_metrics.STAGE_FAILURES:
            self.assertIn(f'"{stage}"', stages)

    def test_clients_outcomes_and_tools_have_the_names_the_services_use(self) -> None:
        outcomes = (ROOT / "apiome-rest" / "src" / "app" / "outcome_metrics.py").read_text()
        tools = (ROOT / "apiome-rest" / "src" / "app" / "mcp_tool_registry.py").read_text()
        seeded = [name for rows in (seed_metrics.REST_CLIENTS, seed_metrics.IMPORTS, seed_metrics.WEBHOOKS) for name, *_ in rows]
        for name in seeded:
            self.assertIn(f'= "{name}"', outcomes)
        for tool, _per_minute in seed_metrics.MCP_QUESTIONS:
            self.assertIn(f'"{tool}"', tools)

    def test_the_same_end_gives_the_same_history(self) -> None:
        self.assertEqual(_lines(1.0), _lines(1.0))


class _Database(BaseHTTPRequestHandler):
    """Stands in for the metrics database: keeps what is imported."""

    received: List[bytes] = []
    paths: List[str] = []

    def do_POST(self) -> None:  # noqa: N802 - http.server's name
        body = b""
        while True:
            size = int(self.rfile.readline().strip() or b"0", 16)
            if size == 0:
                self.rfile.readline()
                break
            body += self.rfile.read(size)
            self.rfile.readline()
        type(self).received.append(body)
        type(self).paths.append(self.path)
        self.send_response(204)
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        type(self).paths.append(self.path)
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args: object) -> None:
        pass


class SeedMetricsUploadTest(unittest.TestCase):
    """The upload, against a local server."""

    def test_writes_every_series_and_asks_for_a_flush(self) -> None:
        _Database.received, _Database.paths = [], []
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Database)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}"
        code = seed_metrics.main(["--url", url, "--days", "0.05", "--interval", "60", "--end", str(END)])
        self.assertEqual(code, 0)
        self.assertEqual(_Database.paths, ["/api/v1/import", "/internal/force_flush"])
        lines = b"".join(_Database.received).splitlines()
        self.assertEqual(len(lines), len(_lines(0.05)))
        self.assertEqual(json.loads(lines[0])["metric"]["__name__"], "up")

    def test_a_slow_route_is_one_minute_of_one_new_route_and_no_history(self) -> None:
        _Database.received, _Database.paths = [], []
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Database)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}"
        route = "/v1/reports/{report_id}/render"
        self.assertEqual(seed_metrics.main(["--url", url, "--slow-route", route, "--end", str(END)]), 0)
        written = [json.loads(line) for line in b"".join(_Database.received).splitlines()]
        self.assertEqual({line["metric"]["route"] for line in written}, {route})
        self.assertEqual({line["metric"]["job"] for line in written}, {"rest"})
        # Not a route of the history: its totals start at zero.
        self.assertNotIn(route, {row[0] for row in seed_metrics.REST_ROUTES})
        for line in written:
            self.assertEqual(line["timestamps"][0], (END - 60) * 1000)
            self.assertEqual(line["timestamps"][-1], END * 1000)
            self.assertEqual(line["values"][0], 0)
            self.assertEqual(line["values"], sorted(line["values"]))
        buckets = {
            line["metric"]["le"]: line["values"][-1]
            for line in written
            if line["metric"]["__name__"].endswith("_bucket")
        }
        self.assertEqual(set(buckets), {f"{upper:g}" for upper in seed_metrics.DURATION_BUCKETS} | {"+Inf"})
        # Nine in ten took more than 5.12 seconds, and none more than 10.24.
        self.assertEqual((buckets["2.56"], buckets["5.12"], buckets["10.24"], buckets["+Inf"]), (0, 4, 40, 40))

    def test_a_database_that_is_not_there_is_one_message(self) -> None:
        self.assertEqual(seed_metrics.main(["--url", "http://127.0.0.1:1", "--days", "0.01", "--interval", "60"]), 1)


if __name__ == "__main__":
    unittest.main()
