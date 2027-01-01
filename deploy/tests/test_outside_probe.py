"""The outside probe (OPS-1.14, #8187).

    python3 -m unittest deploy/tests/test_outside_probe.py

Stubs play the public addresses, the proxy in front of them and Apiome's report route. Standard
library only.

* one request a minute per address, and no more: one ``GET`` a round, no retry, no redirect followed;
* with the proxy stopped, every address is reported as failed in the next round;
* the time is told by step, and a failure names the step;
* what could not be sent is kept, at most a day of it, and sent with its own times afterwards;
* the token goes to the report address only, and never to an address that is asked;
* with a real metrics database (``VICTORIA_METRICS_BIN``, or ``victoria-metrics-prod`` on the PATH; CI sets
  ``VICTORIA_METRICS_REQUIRED=1``): the readings REST writes are read back by the monitor API's own queries, a
  probe that stopped is a gap after two minutes, and readings that arrive late are shown.
"""

from __future__ import annotations

import ast
import contextlib
import http.server
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deploy" / "probe"))
sys.path.insert(0, str(ROOT / "scripts" / "test-stack"))

import front_proxy  # noqa: E402
import outside_probe  # noqa: E402

TOKEN = "probe-token-of-at-least-32-characters"
REST = ROOT / "apiome-rest" / "src" / "app"
VM = os.environ.get("VICTORIA_METRICS_BIN") or shutil.which("victoria-metrics-prod")
VM_REQUIRED = os.environ.get("VICTORIA_METRICS_REQUIRED") == "1"


def constants(module: str) -> dict:
    """The text and number constants of a REST module, by name, read without importing it."""
    found = {}
    for node in ast.parse((REST / module).read_text()).body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Constant):
            found[node.targets[0].id] = node.value.value
    return found


class Address(http.server.BaseHTTPRequestHandler):
    """A public address: counts what it is asked, and answers as ``server.answer`` says."""

    def log_message(self, *args) -> None:
        """Keep the test output quiet."""

    def do_GET(self) -> None:
        self.server.asked.append((self.command, self.path, dict(self.headers)))
        time.sleep(self.server.delay)
        status, headers = self.server.answer
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", "2")
        try:
            self.end_headers()
            self.wfile.write(b"ok")
        except OSError:
            pass  # The probe gave up waiting.


class Apiome(http.server.BaseHTTPRequestHandler):
    """The report route: keeps each report, and answers ``server.status``."""

    def log_message(self, *args) -> None:
        """Keep the test output quiet."""

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.server.reports.append((self.path, self.headers.get("X-Probe-Token"), json.loads(body)))
        self.send_response(self.server.status)
        self.send_header("Content-Length", "0")
        self.end_headers()


def closed_port() -> int:
    """A port of this machine nothing listens on."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class ProbeTests(unittest.TestCase):
    def serve(self, handler, **attributes) -> http.server.ThreadingHTTPServer:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        for name, value in attributes.items():
            setattr(server, name, value)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def setUp(self) -> None:
        self.names = ("app", "browse", "api", "mcp", "mock", "docs")
        self.services = {name: self.serve(Address, asked=[], answer=(200, {}), delay=0.0) for name in self.names}
        # One proxy in front of all six, as in production.
        self.proxies = front_proxy.start([(0, self.services[name].server_port) for name in self.names])
        self.proxy_stopped = False
        self.addCleanup(self.stop_proxy)
        self.addresses = [
            (name, f"http://127.0.0.1:{proxy.server_address[1]}/health?from=probe")
            for name, proxy in zip(self.names, self.proxies)
        ]
        self.apiome = self.serve(Apiome, reports=[], status=200)
        self.report_url = f"http://127.0.0.1:{self.apiome.server_port}/v1/admin/probe-readings"
        self.spool = outside_probe.Spool()

    def stop_proxy(self) -> None:
        if not self.proxy_stopped:
            self.proxy_stopped = True
            for proxy in self.proxies:
                proxy.shutdown()
                proxy.server_close()

    def round(self, timeout: float = 5.0) -> str:
        output = io.StringIO()
        outside_probe.run_once(self.addresses, self.spool, self.report_url, TOKEN, timeout, out=output)
        return output.getvalue()

    def last_report(self) -> dict:
        return {reading["address"]: reading for reading in self.apiome.reports[-1][2]["readings"]}

    # ── One request a minute per address, and no more ──────────────────────────────────────────

    def test_a_round_asks_each_address_once(self) -> None:
        self.round()
        for name, service in self.services.items():
            self.assertEqual([(method, path) for method, path, _ in service.asked], [("GET", "/health?from=probe")], name)
        self.round()
        self.assertTrue(all(len(service.asked) == 2 for service in self.services.values()))

    def test_a_failure_is_not_tried_again_and_a_redirect_is_not_followed(self) -> None:
        self.services["app"].answer = (503, {})
        self.services["api"].answer = (302, {"Location": self.addresses[3][1]})
        self.round()
        self.assertEqual(len(self.services["app"].asked), 1)
        self.assertEqual(len(self.services["api"].asked), 1)
        self.assertEqual(len(self.services["mcp"].asked), 1)  # Its own request, and none for the redirect.
        report = self.last_report()
        self.assertEqual((report["app"]["status"], report["api"]["status"]), (503, 302))

    def test_the_loop_waits_for_the_next_minute_and_skips_one_it_overran(self) -> None:
        rounds, sleeps = [], []
        clock = [0.0]

        def run_once(*args, **kwargs) -> bool:
            # The second round takes 70 seconds: longer than its minute.
            rounds.append(clock[0])
            clock[0] += 70.0 if len(rounds) == 2 else 2.0
            return True

        def sleep(seconds: float) -> None:
            sleeps.append(seconds)
            clock[0] += seconds

        real = outside_probe.run_once, outside_probe.time.monotonic, outside_probe.time.sleep
        outside_probe.run_once, outside_probe.time.monotonic, outside_probe.time.sleep = run_once, lambda: clock[0], sleep
        try:
            status = outside_probe.main(
                ["--loop", "--for", "300", "--report-url", self.report_url, "--address", f"app={self.addresses[0][1]}"]
                + ["--token-file", self.token_file()]
            )
        finally:
            outside_probe.run_once, outside_probe.time.monotonic, outside_probe.time.sleep = real
        self.assertEqual(status, 0)
        # 0, 60, then 180: the round that ended at 130 waits for the next minute, and 120 is not made up.
        self.assertEqual(rounds, [0.0, 60.0, 180.0, 240.0])
        self.assertTrue(all(later - earlier >= 60 for earlier, later in zip(rounds, rounds[1:])))

    def test_an_address_named_twice_is_refused(self) -> None:
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            status = outside_probe.main(
                ["--report-url", self.report_url, "--token-file", self.token_file()]
                + ["--address", "app=http://127.0.0.1:1/", "--address", "app=http://127.0.0.1:2/"]
            )
        self.assertEqual(status, 2)
        self.assertIn("twice a minute", errors.getvalue())

    def test_a_second_probe_on_the_same_spool_is_refused(self) -> None:
        folder = Path(tempfile.mkdtemp())
        first = outside_probe.Spool(folder / "spool.jsonl")
        self.addCleanup(first.close)
        with self.assertRaises(outside_probe.ConfigError):
            outside_probe.Spool(folder / "spool.jsonl")

    # ── What a reading says ───────────────────────────────────────────────────────────────────

    def test_an_answer_is_told_by_step(self) -> None:
        self.services["api"].delay = 0.2
        self.round()
        reading = self.last_report()["api"]
        self.assertEqual((reading["status"], reading["failed_at"]), (200, None))
        self.assertAlmostEqual(reading["at"], time.time(), delta=10)
        self.assertGreaterEqual(reading["wait_seconds"], 0.2)
        self.assertLess(reading["lookup_seconds"] + reading["connect_seconds"], 0.2)
        # Plain HTTP has no secure handshake.
        self.assertNotIn("handshake_seconds", reading)

    def test_with_the_proxy_stopped_every_address_is_reported_as_failed(self) -> None:
        self.round()
        self.assertTrue(all(reading["status"] == 200 for reading in self.last_report().values()))
        self.stop_proxy()
        self.round()
        report = self.last_report()
        self.assertEqual(set(report), set(self.names))
        for name, reading in report.items():
            self.assertEqual((reading["status"], reading["failed_at"]), (None, "connect"), name)
            self.assertNotIn("wait_seconds", reading)
        # Nothing behind the proxy was asked a second time some other way.
        self.assertTrue(all(len(service.asked) == 1 for service in self.services.values()))

    def test_a_service_stopped_behind_the_proxy_fails_while_waiting(self) -> None:
        self.services["mock"].shutdown()
        self.services["mock"].server_close()
        self.round()
        report = self.last_report()
        self.assertEqual((report["mock"]["status"], report["mock"]["failed_at"]), (None, "wait"))
        self.assertEqual(report["app"]["status"], 200)

    def test_an_answer_that_takes_too_long_fails_while_waiting(self) -> None:
        self.services["docs"].delay = 3.0
        began = time.monotonic()
        self.round(timeout=1.0)
        self.assertLess(time.monotonic() - began, 2.5)
        reading = self.last_report()["docs"]
        self.assertEqual((reading["status"], reading["failed_at"]), (None, "wait"))

    def test_a_name_that_does_not_exist_fails_at_the_lookup(self) -> None:
        reading = outside_probe.probe("app", "https://no-such-host.invalid/", timeout=5.0)
        self.assertEqual((reading["status"], reading["failed_at"]), (None, "lookup"))

    def test_a_certificate_that_cannot_be_checked_fails_at_the_handshake(self) -> None:
        # The address speaks plain HTTP where a secure handshake is asked for.
        port = self.services["app"].server_port
        reading = outside_probe.probe("app", f"https://127.0.0.1:{port}/", timeout=5.0)
        self.assertEqual((reading["status"], reading["failed_at"]), (None, "handshake"))
        self.assertIn("connect_seconds", reading)

    # ── The report ────────────────────────────────────────────────────────────────────────────

    def test_the_token_goes_to_the_report_address_only(self) -> None:
        self.round()
        path, token, _ = self.apiome.reports[-1]
        self.assertEqual((path, token), ("/v1/admin/probe-readings", TOKEN))
        for service in self.services.values():
            self.assertNotIn(TOKEN, json.dumps(service.asked))

    def test_the_token_does_not_follow_a_redirect(self) -> None:
        elsewhere = self.serve(Apiome, reports=[], status=200)

        class Redirect(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_POST(self) -> None:
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
                self.send_response(307)
                self.send_header("Location", f"http://127.0.0.1:{elsewhere.server_port}/v1/admin/probe-readings")
                self.send_header("Content-Length", "0")
                self.end_headers()

        redirect = self.serve(Redirect)
        self.report_url = f"http://127.0.0.1:{redirect.server_port}/v1/admin/probe-readings"
        self.round()
        self.assertEqual(elsewhere.reports, [])
        self.assertEqual(len(self.spool.readings), 6)

    def test_what_could_not_be_sent_is_kept_and_sent_with_its_own_times(self) -> None:
        self.apiome.status = 503
        first = self.round()
        self.assertIn("6 kept for later", first)
        kept = [reading["at"] for reading in self.spool.readings]
        self.apiome.status = 200
        self.assertNotIn("kept for later", self.round())
        sent = self.apiome.reports[-1][2]["readings"]
        self.assertEqual(len(sent), 12)
        self.assertEqual([reading["at"] for reading in sent[:6]], kept)
        self.assertEqual(self.spool.readings, [])

    def test_a_refused_token_keeps_the_readings_and_an_unreadable_report_is_dropped(self) -> None:
        self.apiome.status = 403
        self.round()
        self.assertEqual(len(self.spool.readings), 6)
        self.apiome.status = 422
        self.round()
        self.assertEqual(self.spool.readings, [])

    def test_nothing_answering_at_the_report_address_keeps_the_readings(self) -> None:
        self.report_url = f"http://127.0.0.1:{closed_port()}/v1/admin/probe-readings"
        self.assertIn("answered by nobody", self.round())
        self.assertEqual(len(self.spool.readings), 6)

    def test_the_spool_survives_a_restart_and_forgets_what_is_over_a_day_old(self) -> None:
        path = Path(tempfile.mkdtemp()) / "state" / "spool.jsonl"
        spool = outside_probe.Spool(path)
        now = time.time()
        spool.add([{"address": "app", "at": int(now) - 2 * 86400}, {"address": "app", "at": int(now) - 60}])
        spool.trim(now)
        spool.save()
        spool.close()
        again = outside_probe.Spool(path)
        self.addCleanup(again.close)
        self.assertEqual(again.readings, [{"address": "app", "at": int(now) - 60}])
        again.add([{"address": "app", "at": int(now)}] * (outside_probe.MAX_SPOOLED + 10))
        again.trim(now)
        self.assertEqual(len(again.readings), outside_probe.MAX_SPOOLED)

    def test_a_long_spool_goes_in_reports_the_route_accepts(self) -> None:
        sizes = []
        now = int(time.time())
        self.spool.add([{"address": "app", "at": now}] * 1500)

        def send(url, token, readings, timeout) -> int:
            sizes.append(len(readings))
            return 200

        self.assertEqual(outside_probe.report(self.spool, self.report_url, TOKEN, send=send), (1500, 200))
        self.assertEqual(sizes, [600, 600, 300])

    # ── How it is started ─────────────────────────────────────────────────────────────────────

    def token_file(self) -> str:
        path = Path(tempfile.mkdtemp()) / "token"
        path.write_text(TOKEN + "\n", encoding="utf-8")
        return str(path)

    def test_one_round_from_the_command_line(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = outside_probe.main(
                ["--report-url", self.report_url, "--token-file", self.token_file()]
                + [part for name, url in self.addresses for part in ("--address", f"{name}={url}")]
            )
        self.assertEqual(status, 0)
        self.assertEqual(self.apiome.reports[-1][1], TOKEN)
        self.assertIn("app=200 in", output.getvalue())
        self.assertNotIn(TOKEN, output.getvalue())

    def test_what_is_missing_is_said_and_nothing_is_asked(self) -> None:
        cases = [
            (["--report-url", self.report_url, "--token-file", self.token_file()], "no address"),
            (["--address", "app=http://127.0.0.1:1/", "--token-file", self.token_file()], "no report address"),
            (["--address", "shop=http://127.0.0.1:1/", "--report-url", self.report_url], 'unknown address "shop"'),
            (["--address", "app=ftp://example.com/", "--report-url", self.report_url], "http or https"),
            (["--address", "app=http://127.0.0.1:1/", "--report-url", self.report_url, "--token-file", "/no/such"], "token file"),
        ]
        for arguments, message in cases:
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors):
                self.assertEqual(outside_probe.main(arguments), 2, arguments)
            self.assertIn(message, errors.getvalue())
        self.assertEqual(self.apiome.reports, [])


@unittest.skipIf(not VM and not VM_REQUIRED, "no victoria-metrics-prod")
class Recorded(unittest.TestCase):
    """The metrics database production runs, written to and read as REST does it."""

    def setUp(self) -> None:
        self.assertTrue(VM, "VICTORIA_METRICS_REQUIRED=1 but no victoria-metrics-prod found")
        self.paths = constants("monitor_metrics.py")
        self.metrics = constants("probe_readings.py")
        self.panels = constants("monitor_panels.py")
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.url = f"http://127.0.0.1:{closed_port()}"
        # The flags of docker-compose.prod.yml that decide what a query sees.
        process = subprocess.Popen(
            [VM, f"-storageDataPath={home.name}/data", f"-httpListenAddr={self.url[7:]}", "-retentionPeriod=60d",
             "-search.latencyOffset=10s", "-storage.minFreeDiskSpaceBytes=1MB", "-loggerLevel=ERROR"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.addCleanup(process.wait, 30)
        self.addCleanup(process.terminate)
        deadline = time.monotonic() + 30
        while True:
            try:
                urllib.request.urlopen(f"{self.url}/health", timeout=2).close()
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.1)
        # On a minute, ten minutes back: everything written here is late, as after an outage of the proxy.
        self.now = int(time.time()) // 60 * 60 - 600

    def post(self, path: str, body: bytes = b"") -> None:
        urllib.request.urlopen(urllib.request.Request(f"{self.url}{path}", data=body, method="POST"), timeout=10).close()

    def write(self, lines: list) -> None:
        """As ``MetricsStore.write(lines, backfill=True)``: the readings, findable, and the kept answers forgotten."""
        self.post(self.paths["IMPORT_PATH"], ("\n".join(lines) + "\n").encode())
        self.post(self.paths["FLUSH_PATH"])
        self.post(self.paths["RESET_CACHE_PATH"])

    def level(self, address: str, minutes_ago: int, value: int) -> str:
        return f'{self.metrics["METRIC_LEVEL"]}{{address="{address}"}} {value} {(self.now - 60 * minutes_ago) * 1000}'

    def ask(self, query: str, label: str, step: int = 15) -> dict:
        """A range query over the hour before ``self.now``: for each series, its values by seconds before now."""
        expr = query.replace("$probe", f'{max(step, self.panels["PROBE_WINDOW_SECONDS"])}s')
        asked = urllib.parse.urlencode({"query": expr, "start": self.now - 3600, "end": self.now, "step": step})
        body = json.load(urllib.request.urlopen(f"{self.url}/api/v1/query_range?{asked}", timeout=10))
        return {
            one["metric"][label]: {self.now - int(at): float(value) for at, value in one["values"]}
            for one in body["data"]["result"]
        }

    def test_the_database_takes_a_post_only_on_the_paths_rest_uses(self) -> None:
        for name in ("FLUSH_PATH", "RESET_CACHE_PATH"):
            self.post(self.paths[name])
            with self.assertRaises(urllib.error.HTTPError, msg=name) as refused:
                urllib.request.urlopen(f"{self.url}{self.paths[name]}", timeout=10)
            self.assertEqual(refused.exception.code, 405)
            refused.exception.close()

    def test_a_level_is_read_for_two_minutes_and_then_there_is_no_reading(self) -> None:
        # The probe reported from 30 to 20 minutes ago, every minute, and then stopped.
        self.write([self.level("app", minute, 2 if minute == 25 else 0) for minute in range(20, 31)])
        app = self.ask(self.panels["Q_PROBE_LEVEL"], "address")["app"]
        self.assertEqual(app[30 * 60], 0.0)
        # A failure is drawn for the two minutes that read it.
        self.assertEqual([app.get(seconds) for seconds in (25 * 60, 24 * 60 + 15, 23 * 60 + 15, 23 * 60 - 15)], [2.0, 2.0, 2.0, 0.0])
        # Read for two minutes after the last report, and never after that: no reading, not "answered".
        self.assertEqual(app[20 * 60], 0.0)
        self.assertEqual(app[18 * 60 + 15], 0.0)
        self.assertNotIn(18 * 60 - 15, app)
        self.assertNotIn(0, app)
        self.assertNotIn(40 * 60, app)

    def test_readings_that_arrive_late_are_shown_though_the_database_had_answered(self) -> None:
        self.write([self.level("api", minute, 0) for minute in (*range(40, 51), *range(20, 30))])
        before = self.ask(self.panels["Q_PROBE_LEVEL"], "address")["api"]
        self.assertNotIn(35 * 60, before)  # The proxy was down: no reading. The database now keeps this answer.
        self.write([self.level("api", minute, 2) for minute in range(30, 40)])
        after = self.ask(self.panels["Q_PROBE_LEVEL"], "address")["api"]
        self.assertEqual([after.get(minute * 60) for minute in (45, 35, 30, 25)], [0.0, 2.0, 2.0, 0.0])

    def test_the_time_of_each_step_is_read_in_milliseconds_over_the_addresses(self) -> None:
        stamp = (self.now - 300) * 1000
        name = self.metrics["METRIC_STEP_SECONDS"]
        self.write(
            [f'{name}{{address="app",step="wait"}} 0.040000 {stamp}', f'{name}{{address="api",step="wait"}} 0.060000 {stamp}']
            + [f'{name}{{address="app",step="lookup"}} 0.007000 {stamp}']
        )
        steps = self.ask(self.panels["Q_PROBE_STEPS"], "step")
        self.assertAlmostEqual(steps["wait"][300], 50.0, places=3)
        self.assertAlmostEqual(steps["lookup"][300], 7.0, places=3)


if __name__ == "__main__":
    unittest.main()
