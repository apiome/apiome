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
        read = set(re.findall(r"\b(?:apiome|container|machine|node|caddy|process|vm)_[a-z0-9_]+(?=[\[{])", source))
        self.assertTrue(read)
        self.assertLessEqual(read, set(self.by_name), "a panel reads a metric the seed does not write")
        self.assertIn("up", self.by_name)
        self.assertEqual(set(self.one("pg_up")["values"]), {1}, "PostgreSQL answered all along")

    def test_the_metrics_database_reads_itself_under_its_budgets(self) -> None:
        own = {"job": "victoria-metrics", "instance": "self"}
        memory = self.one("process_resident_memory_bytes", **own)["values"]
        self.assertLess(max(memory), 256 * 1024**2)
        parts = [line["values"] for line in self.by_name["vm_data_size_bytes"]]
        on_disk = [sum(values) for values in zip(*parts)]
        self.assertEqual(on_disk, sorted(on_disk), "the history only grows")
        self.assertAlmostEqual(on_disk[-1] / 1024**2, seed_metrics.WATCHING_DISK_MIB, delta=1)
        seconds = self.one("process_cpu_seconds_total", **own)["values"]
        self.assertEqual(seconds, sorted(seconds))
        # Of one core, over the whole history: under the budget of 2%.
        self.assertLess(100 * (seconds[-1] - seconds[0]) / (len(seconds) * INTERVAL), 2.0)
        written = self.one("vm_rows_added_to_storage_total", **own)["values"]
        self.assertEqual(written[1] - written[0], INTERVAL * seed_metrics.WATCHING_READINGS)

    def test_every_service_of_the_scrape_config_is_seeded(self) -> None:
        scrape = (ROOT / "deploy" / "metrics" / "scrape.yml").read_text()
        jobs = set(re.findall(r"job_name: (\S+)", scrape))
        self.assertEqual({line["metric"]["job"] for line in self.by_name["up"]}, jobs)

    def test_the_export_pool_is_raised_when_the_timeline_says(self) -> None:
        slots = self.one("apiome_job_pool_slots", pool="export")
        raised = next(t for t, value in zip(slots["timestamps"], slots["values"]) if value == 4) / 1000
        timeline = (ROOT / "apiome-db" / "seed" / "dev" / "012_ops_events.sql").read_text()
        minutes = re.search(r"interval '(\d+) minutes', 'change'", timeline)
        assert minutes
        self.assertAlmostEqual(END - raised, int(minutes.group(1)) * 60, delta=INTERVAL)
        self.assertEqual(slots["values"], sorted(slots["values"]), "raised once")
        self.assertEqual(set(slots["values"]), {2, 4})

    def test_every_series_has_one_time_per_value_in_order(self) -> None:
        for line in self.lines:
            self.assertEqual(len(line["values"]), len(line["timestamps"]), line["metric"])
            self.assertEqual(line["timestamps"], sorted(set(line["timestamps"])), line["metric"])
            if line["metric"]["__name__"] != "apiome_product_use_failed":  # the runs of four hours only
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

    def test_the_outside_probe_reported_once_a_minute_for_each_address(self) -> None:
        history = seed_metrics.History(END, 12.0, 15)
        lines = [json.loads(line) for line in seed_metrics.outside_probe(history)]
        levels = {line["metric"]["address"]: line for line in lines if line["metric"]["__name__"] == "apiome_outside_probe_level"}
        self.assertEqual(list(levels), ["app", "browse", "api", "mcp", "mock", "docs"])
        for address, line in levels.items():
            # As REST writes them: the address and nothing else, and never a job a collector would add.
            self.assertEqual(set(line["metric"]), {"__name__", "address"})
            gaps = {b - a for a, b in zip(line["timestamps"], line["timestamps"][1:])}
            # A minute apart, but for the 8 hours the metrics database was stopped.
            self.assertEqual(gaps, {60_000, 8 * 3600_000 + 60_000}, address)
            self.assertLessEqual(set(line["values"]), {0, 1, 2})
        self.assertEqual(set(levels["docs"]["values"]), {0})
        self.assertEqual(set(levels["api"]["values"]), {0, 1, 2}, "the API was slow, then failed, in the incident")
        self.assertEqual(levels["mock"]["values"].count(2), 180, "the mock was stopped for 3 hours")
        self.assertEqual(levels["browse"]["values"].count(2), 4)

    def test_a_failed_request_has_no_time_to_a_first_byte(self) -> None:
        failed = {
            at for at, value in zip(self.one("apiome_outside_probe_level", address="api")["timestamps"],
                                    self.one("apiome_outside_probe_level", address="api")["values"]) if value == 2
        }
        self.assertTrue(failed)
        steps = [line for line in self.by_name["apiome_outside_probe_step_seconds"] if line["metric"]["address"] == "api"]
        self.assertEqual([line["metric"]["step"] for line in steps], ["lookup", "connect", "handshake", "wait"])
        for line in steps:
            self.assertFalse(failed & set(line["timestamps"]), line["metric"])
            self.assertTrue(all(0 < value < 5 for value in line["values"]), "seconds, not milliseconds")

    def test_the_product_use_counts_are_hourly_and_add_up(self) -> None:
        counted = self.one("apiome_product_use_counted")["timestamps"]
        gaps = {b - a for a, b in zip(counted, counted[1:])}
        # An hour apart, but for the four runs that failed and the 8 hours the metrics database was stopped.
        self.assertEqual(gaps, {3600_000, 5 * 3600_000, 9 * 3600_000})
        failed = self.one("apiome_product_use_failed")["timestamps"]
        self.assertEqual(len(failed), 4)
        for name, lines in self.by_name.items():
            if not name.startswith("apiome_product_use_") or name.endswith("_failed"):
                continue
            for line in lines:
                self.assertEqual(line["timestamps"], counted, "a failed run wrote a count")
                # As the worker writes them: never a job a collector would add.
                self.assertFalse({"job", "instance"} & set(line["metric"]))

        def last(name: str, **labels: str) -> float:
            return self.one(f"apiome_product_use_{name}", **labels)["values"][-1]

        def parts(name: str, label: str, without: str = "") -> float:
            lines = self.by_name[f"apiome_product_use_{name}"]
            return sum(line["values"][-1] for line in lines if line["metric"][label] != without)

        self.assertEqual(parts("projects", "format"), last("all_projects"))
        self.assertEqual(parts("workspaces", "plan", without="all"), last("workspaces", plan="all"))
        self.assertEqual(parts("free_workspaces", "projects"), last("workspaces", plan="free"))
        people = [last("sign_ups", step=step) for step in ("signed_up", "first_import", "quality_score", "second_version")]
        self.assertEqual(people, sorted(people, reverse=True))

    def test_the_adoption_counts_add_up_and_no_share_is_over_its_group(self) -> None:
        def values(name: str, **labels: str) -> list:
            return self.one(f"apiome_product_use_{name}", **labels)["values"]

        everyone = values("workspaces", plan="all")
        by_last = [values("adoption_workspaces_last_active", when=when) for when in ("week", "four_weeks", "longer")]
        # Every workspace is in one of the three, at each count but for rounding.
        for total, parts in zip(everyone, zip(*by_last)):
            self.assertLessEqual(abs(total - sum(parts)), 2)
        self.assertEqual(everyone[-1], sum(parts[-1] for parts in by_last))
        for line in self.by_name["apiome_product_use_adoption_did"]:
            self.assertTrue(all(did <= active for did, active in zip(line["values"], by_last[0])), line["metric"])
        cohorts = {line["metric"]["cohort"]: line["values"] for line in self.by_name["apiome_product_use_adoption_cohort"]}
        self.assertEqual(sorted(cohorts), [str(week) for week in range(9)])
        cells = self.by_name["apiome_product_use_adoption_cohort_active"]
        self.assertEqual(len(cells), sum(range(1, 10)))
        for line in cells:
            self.assertLessEqual(int(line["metric"]["week"]), int(line["metric"]["cohort"]))
            group = cohorts[line["metric"]["cohort"]]
            self.assertTrue(all(still <= of for still, of in zip(line["values"], group)), line["metric"])
        self.assertEqual(values("adoption_versions_per_project", part="mean")[-1], 4.7)

    def test_the_browsers_timings_are_histograms_with_rests_own_bounds(self) -> None:
        source = (ROOT / "apiome-rest" / "src" / "app" / "browser_timings.py").read_text()
        for name, constant in (
            ("apiome_browser_page_load_seconds_bucket", "PAGE_LOAD_BUCKETS"),
            ("apiome_browser_click_delay_seconds_bucket", "CLICK_DELAY_BUCKETS"),
        ):
            bounds = re.search(rf"^{constant}:.*? = \((.*?)\)", source, re.M | re.S)
            assert bounds
            # As REST writes them: a bound spelled another way would be another series.
            written = [str(float(bound)) for bound in bounds.group(1).split(",") if bound.strip()] + ["+Inf"]
            for app in ("ui", "browse"):
                lines = [line for line in self.by_name[name] if line["metric"]["app"] == app]
                self.assertEqual([line["metric"]["le"] for line in lines], written)
                last = [line["values"][-1] for line in lines]
                self.assertEqual(last, sorted(last))

    def test_no_browser_reported_in_the_last_quarter_of_an_hour(self) -> None:
        quarter = 900 // INTERVAL
        for line in self.by_name["apiome_browser_page_load_seconds_bucket"]:
            if line["metric"]["le"] == "+Inf":
                self.assertEqual(len(set(line["values"][-1 - quarter :])), 1, "a tester's own reports show at once")
                self.assertGreater(line["values"][-1 - quarter], line["values"][-1 - 3 * quarter])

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

    def test_image_versions_are_the_ones_production_pins(self) -> None:
        compose = (ROOT / "docker-compose.prod.yml").read_text()
        for service, version in seed_metrics.IMAGE_VERSIONS.items():
            self.assertRegex(compose, rf"(?m)^  {service}:\n(?:    .*\n)*?    image: \S+:v?{re.escape(version)}$")

    def test_every_service_says_its_version(self) -> None:
        told = {line["metric"]["job"] for line in self.by_name["apiome_build_info"]}
        scraped = set(seed_metrics.SERVICES) - {"postgres", "cadvisor", "node", "caddy", "certificates"}
        self.assertEqual(told, scraped)

    def test_the_worker_was_killed_once_and_restarted_twice_since_it_is_told(self) -> None:
        def changes(name: str, service: str) -> int:
            line = self.one(name, service=service)
            since = (END - 7 * 86400) * 1000
            values = [v for t, v in zip(line["timestamps"], line["values"]) if t >= since]
            return sum(1 for a, b in zip(values, values[1:]) if a != b)

        # Each deploy makes the container anew; only what is more than that is a restart.
        for service, deploys, restarts in (("apiome-worker", 2, 2), ("mcp", 2, 1), ("rest", 2, 0), ("caddy", 0, 0)):
            self.assertEqual(changes("container_creation_time_seconds", service), deploys, service)
            self.assertEqual(changes("container_start_time_seconds", service), deploys + restarts, service)
        self.assertEqual(self.one("container_oom_events_total", service="apiome-worker")["values"][-1], 1)
        self.assertEqual(self.one("container_oom_events_total", service="mcp")["values"][-1], 0)

    def test_an_out_of_memory_kill_is_one_kill_and_a_new_start_of_that_container_only(self) -> None:
        before = {
            "container_creation_time_seconds": 100.0,
            "container_start_time_seconds": 200.0,
            "container_oom_events_total": 1.0,
        }

        def ask(query: str):
            metric = re.search(r"container_\w+", query)[0]
            return [({"service": service, "job": "cadvisor"}, before[metric]) for service in ("rest", "caddy")]

        written = [json.loads(line) for line in seed_metrics.oom_kill("rest", END, ask)]
        self.assertEqual({tuple(line["timestamps"]) for line in written}, {(END * 1000,)})
        values = {(line["metric"]["service"], line["metric"]["__name__"]): line["values"][0] for line in written}
        self.assertEqual({metric: values["caddy", metric] for metric in before}, before)
        self.assertEqual(values["rest", "container_creation_time_seconds"], 100)
        self.assertEqual(values["rest", "container_start_time_seconds"], END)
        self.assertEqual(values["rest", "container_oom_events_total"], 2)
        with self.assertRaisesRegex(ValueError, "no container of the service 'nope'; there are: caddy, rest"):
            list(seed_metrics.oom_kill("nope", END, ask))

    def test_the_same_end_gives_the_same_history(self) -> None:
        self.assertEqual(_lines(1.0), _lines(1.0))


class _Database(BaseHTTPRequestHandler):
    """Stands in for the metrics database: keeps what is imported."""

    received: List[bytes] = []
    paths: List[str] = []

    def do_POST(self) -> None:  # noqa: N802 - http.server's name
        body = b""
        while self.headers.get("Transfer-Encoding") == "chunked":
            size = int(self.rfile.readline().strip() or b"0", 16)
            if size == 0:
                self.rfile.readline()
                break
            body += self.rfile.read(size)
            self.rfile.readline()
        if body:
            type(self).received.append(body)
        type(self).paths.append(self.path)
        self.send_response(204)
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        # As VictoriaMetrics 1.159: a flush changes its state, so it takes a POST only.
        self.send_response(405)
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
