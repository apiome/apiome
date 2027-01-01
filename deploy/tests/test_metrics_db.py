"""The private metrics database of the production stack (OPS-1.1, #8172).

Two kinds of test. The first reads docker-compose.prod.yml, deploy/Caddyfile and
deploy/metrics/scrape.yml: the database has no published port and no route, nothing waits for it
or calls it, it scrapes every service each 15 seconds, and it keeps at least 60 days. The second
runs the real VictoriaMetrics with the Compose file's own flags, lets it scrape a stub that stands in
for every service, stops it and starts it again on the same data directory, and reads the numbers
back. Standard library only.

    VICTORIA_METRICS_BIN=/path/to/victoria-metrics-prod python3 -m unittest deploy/tests/test_metrics_db.py

Without ``VICTORIA_METRICS_BIN`` a ``victoria-metrics-prod`` on the PATH is used; without either, the
tests that need it are skipped (CI sets ``VICTORIA_METRICS_REQUIRED=1``, which makes that an error).
"""

from __future__ import annotations

import http.server
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "docker-compose.prod.yml"
BASE_COMPOSE = ROOT / "docker-compose.yml"
CADDYFILE = ROOT / "deploy" / "Caddyfile"
SCRAPE = ROOT / "deploy" / "metrics" / "scrape.yml"
SERVICE = "victoriametrics"
VM = os.environ.get("VICTORIA_METRICS_BIN") or shutil.which("victoria-metrics-prod")
#: The long-running services that serve users. Each must be a scrape target.
SCRAPED = {"rest", "apiome-worker", "apiome-scheduler", "mcp", "mock", "studio", "browse"}
#: PostgreSQL, the machine and the proxy (OPS-1.4, #8175): each job, and the service it reads.
COLLECTED = {
    "postgres": "postgres-exporter",
    "cadvisor": "cadvisor",
    "node": "node-exporter",
    "caddy": "caddy",
    "certificates": "certificate-exporter",
}
#: The private port MCP, mock, Studio and Browse serve their metrics on (OPS-1.3, #8174).
METRICS_PORT = "9464"
#: The setting each of them reads it from.
METRICS_PORT_SETTINGS = {
    "mcp": "APIOME_MCP_METRICS_PORT",
    "mock": "APIOME_MOCK_METRICS_PORT",
    "studio": "APIOME_METRICS_PORT",
    "browse": "APIOME_METRICS_PORT",
}
#: The value the stub publishes, read back after the restart.
PROBE = 42


def service_block(text: str, name: str) -> str:
    """The lines of one top-level Compose service, from its name to the next service's."""
    found = re.search(rf"^  {re.escape(name)}:\n.*?(?=^  \S|^\S|\Z)", text, re.S | re.M)
    return found[0] if found else ""


def services(text: str) -> list[str]:
    """Every service name under ``services:`` in a Compose file."""
    body = re.search(r"^services:\n(.*?)(?=^\S|\Z)", text, re.S | re.M)[1]
    return re.findall(r"^  ([a-z][a-z0-9-]*):", body, re.M)


def command_flags() -> list[str]:
    """The ``command`` list of the database's service, with ``${VAR:-default}`` set to its default."""
    block = service_block(COMPOSE.read_text(), SERVICE)
    command = re.search(r"^    command:\n((?:      (?:- .*|#.*)\n)+)", block, re.M)[1]
    flags = re.findall(r"^      - (\S+)", command, re.M)
    return [re.sub(r"\$\{[A-Z_]+:-([^}]*)\}", r"\1", flag) for flag in flags]


def flag(name: str) -> str:
    """One flag's value from the service's command."""
    for item in command_flags():
        if item.startswith(f"-{name}="):
            return item.split("=", 1)[1]
    raise AssertionError(f"-{name} is not set")


def days(duration: str) -> float:
    """A VictoriaMetrics retention period in days (``60d``, ``8w``, ``3M``, ``1y``; bare = months)."""
    number, unit = re.fullmatch(r"(\d+(?:\.\d+)?)([hdwMy]?)", duration).groups()
    return float(number) * {"h": 1 / 24, "d": 1, "w": 7, "M": 31, "": 31, "y": 365}[unit]


def scrape_jobs() -> dict[str, tuple[str, str]]:
    """Each job of the scrape file: its name, to its target and metrics path."""
    jobs = {}
    for chunk in re.split(r"^  - job_name: ", SCRAPE.read_text(), flags=re.M)[1:]:
        name = chunk.split("\n", 1)[0].strip()
        path = re.search(r"metrics_path: (\S+)", chunk)[1]
        target = re.search(r'targets: \["([^"]+)"\]', chunk)[1]
        jobs[name] = (target, path)
    return jobs


class Composition(unittest.TestCase):
    """What the Compose file, the proxy and the scrape file promise, read from the files."""

    def setUp(self) -> None:
        self.compose = COMPOSE.read_text()
        self.block = service_block(self.compose, SERVICE)

    def test_the_service_is_in_the_production_stack(self) -> None:
        self.assertIn(SERVICE, services(self.compose))
        self.assertRegex(self.block, r"image: victoriametrics/victoria-metrics:v\d+\.\d+\.\d+\n")
        self.assertIn("restart: unless-stopped", self.block)
        self.assertNotIn("profiles:", self.block, "a plain `up` must start it")

    def test_it_publishes_no_port(self) -> None:
        self.assertNotRegex(self.block, r"^    (ports|expose):", "nothing outside the network may reach it")
        self.assertNotIn("network_mode", self.block)
        self.assertNotIn(SERVICE, services(BASE_COMPOSE.read_text()), "the base file publishes ports")

    def test_the_proxy_has_no_route_to_it(self) -> None:
        caddyfile = CADDYFILE.read_text()
        self.assertNotIn(SERVICE, caddyfile)
        self.assertNotIn("8428", caddyfile)

    def test_nothing_waits_for_it_and_only_rest_knows_its_address(self) -> None:
        """REST asks it for the monitor site's panels (OPS-1.6, #8177); nothing else names it."""
        for text in (self.compose, BASE_COMPOSE.read_text()):
            for name in services(text):
                if name == SERVICE:
                    continue
                block = service_block(text, name)
                named = [line.strip() for line in block.splitlines() if SERVICE in line and not line.strip().startswith("#")]
                if text is self.compose and name == "rest":
                    self.assertEqual(named, [f"APIOME_METRICS_URL: http://{SERVICE}:8428"])
                else:
                    self.assertEqual(named, [], f"{name} must not need it")
        # No service waits for it at start: REST's panels say "unavailable" while it is stopped.
        rest = service_block(self.compose, "rest")
        waits = rest[rest.index("depends_on:") :].split("\n    ports:")[0]
        self.assertNotIn(SERVICE, waits)

    def test_it_keeps_its_data_on_a_volume(self) -> None:
        self.assertEqual(flag("storageDataPath"), "/storage")
        self.assertIn("- apiome_metrics_data:/storage", self.block)
        volumes = re.search(r"^volumes:\n(.*)", self.compose, re.S | re.M)[1]
        self.assertRegex(volumes, r"(?m)^  apiome_metrics_data:")

    def test_retention_is_a_setting_of_at_least_60_days(self) -> None:
        self.assertIn("${APIOME_METRICS_RETENTION:-", self.block)
        self.assertGreaterEqual(days(flag("retentionPeriod")), 60)

    def test_memory_and_disk_are_limited(self) -> None:
        self.assertRegex(self.block, r"mem_limit: \$\{APIOME_METRICS_MEMORY_LIMIT:-\d+[mg]\}")
        self.assertRegex(self.block, r"cpus: \$\{APIOME_METRICS_CPUS:-[\d.]+\}")
        self.assertRegex(flag("storage.minFreeDiskSpaceBytes"), r"^\d+[KMGT]i?B$")

    def test_it_scrapes_every_service_each_15_seconds(self) -> None:
        self.assertRegex(SCRAPE.read_text(), r"(?m)^  scrape_interval: 15s$")
        self.assertEqual(flag("selfScrapeInterval"), "15s")
        # A stopped worker is on the Operations page within a minute (#8180): collected every 15 s,
        # answered 10 s later, asked for every 15 s.
        self.assertEqual(flag("search.latencyOffset"), "10s")
        jobs = scrape_jobs()
        self.assertEqual(set(jobs), SCRAPED | set(COLLECTED))
        for name, (target, _path) in jobs.items():
            host = target.split(":")[0]
            self.assertIn(host, services(self.compose), f"{name} scrapes {host}, which is no service")
        self.assertEqual(flag("promscrape.config"), "/etc/victoriametrics/scrape.yml")
        self.assertIn("./deploy/metrics/scrape.yml:/etc/victoriametrics/scrape.yml:ro", self.block)

    def test_the_public_services_publish_on_a_private_metrics_port(self) -> None:
        """OPS-1.3 (#8174): MCP, mock, Studio and Browse serve metrics on a port no proxy reaches."""
        jobs = scrape_jobs()
        caddyfile = CADDYFILE.read_text()
        self.assertNotIn(METRICS_PORT, caddyfile, "the public proxy must never route to the metrics port")
        for nginx in sorted((ROOT / "deploy" / "nginx").glob("*.conf")):
            self.assertNotIn(METRICS_PORT, nginx.read_text(), f"{nginx.name} must never route to the metrics port")
        for name, variable in METRICS_PORT_SETTINGS.items():
            block = service_block(self.compose, name)
            self.assertIn(f'{variable}: "{METRICS_PORT}"', block, f"{name} must serve its metrics")
            self.assertEqual(jobs[name], (f"{name}:{METRICS_PORT}", "/metrics"))
            published = re.search(r"^    ports:(.*?)(?=^    \S|\Z)", block, re.S | re.M)
            self.assertNotIn(METRICS_PORT, published[1] if published else "", f"{name} publishes its metrics port")
            self.assertNotIn(METRICS_PORT, service_block(BASE_COMPOSE.read_text(), name))

    def test_every_long_running_service_is_scraped(self) -> None:
        """A new service that serves users fails here until it is in the scrape file."""
        compose = self.compose
        running = {
            name for name in services(compose)
            if "restart: unless-stopped" in service_block(compose, name)
            and name not in {SERVICE, "postgres"}  # itself, and read by postgres-exporter
        }
        self.assertEqual(running - SCRAPED, set(COLLECTED.values()))
        self.assertEqual({job: scrape_jobs()[job][0].split(":")[0] for job in COLLECTED}, COLLECTED)


class StubServer(http.server.ThreadingHTTPServer):
    """Every service at once: answers any path in the Prometheus text format."""

    daemon_threads = True


class Stub(http.server.BaseHTTPRequestHandler):
    """One gauge, labelled with the path asked for, so each job's scrape is told apart."""

    def log_message(self, *args) -> None:
        """Keep the test output quiet."""

    def do_GET(self) -> None:  # noqa: N802 - the http.server name
        body = f'# TYPE apiome_restart_probe gauge\napiome_restart_probe{{path="{self.path}"}} {PROBE}\n'
        data = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def free_port() -> int:
    """A port nothing listens on."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@unittest.skipIf(not VM and os.environ.get("VICTORIA_METRICS_REQUIRED") != "1", "no victoria-metrics-prod")
class Restart(unittest.TestCase):
    """The real database: a number scraped before a restart is read after it."""

    def setUp(self) -> None:
        self.assertTrue(VM, "VICTORIA_METRICS_REQUIRED=1 but no victoria-metrics-prod found")
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.data = Path(self.home.name) / "storage"
        self.port = free_port()
        self.process: subprocess.Popen | None = None
        self.addCleanup(self.stop)

    def scrape_file(self, stub_port: int) -> Path:
        """The real scrape file, every target pointed at the stub and scraped each second."""
        text = re.sub(r"scrape_interval: \d+s", "scrape_interval: 1s", SCRAPE.read_text())
        text = text.replace("scrape_timeout: 10s", "scrape_timeout: 1s")
        text = re.sub(r'targets: \["[^"]+"\]', f'targets: ["127.0.0.1:{stub_port}"]', text)
        path = Path(self.home.name) / "scrape.yml"
        path.write_text(text)
        return path

    def start(self, scrape: Path) -> None:
        """The database with the Compose file's flags, its paths and address moved to the test's."""
        flags = []
        for item in command_flags():
            if item.startswith("-storageDataPath="):
                item = f"-storageDataPath={self.data}"
            elif item.startswith("-promscrape.config="):
                item = f"-promscrape.config={scrape}"
            elif item.startswith("-storage.minFreeDiskSpaceBytes="):
                item = "-storage.minFreeDiskSpaceBytes=1MB"  # a test machine may have little free
            flags.append(item)
        flags.append(f"-httpListenAddr=127.0.0.1:{self.port}")
        self.log = open(Path(self.home.name) / "log", "a+")  # noqa: SIM115 - closed in stop()
        self.process = subprocess.Popen([VM, *flags], stdout=self.log, stderr=self.log)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                if urllib.request.urlopen(self.url("/health"), timeout=1).status == 200:
                    return
            except OSError:
                time.sleep(0.2)
        self.log.seek(0)
        self.fail(f"VictoriaMetrics did not start:\n{self.log.read()}")

    def stop(self) -> None:
        """Stop the database the way `docker compose restart` does: SIGTERM, then wait."""
        if self.process and self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)
            self.process.wait(timeout=30)
            self.log.close()
        self.process = None

    def url(self, path: str) -> str:
        """An address on the running database."""
        return f"http://127.0.0.1:{self.port}{path}"

    def exported(self, metric: str) -> dict[str, list[float]]:
        """Every stored sample of one metric, by job (raw export: no query delay, no rollup)."""
        query = urllib.parse.urlencode({"match[]": metric})
        body = urllib.request.urlopen(self.url(f"/api/v1/export?{query}"), timeout=10).read().decode()
        found: dict[str, list[float]] = {}
        for line in filter(None, body.splitlines()):
            series = json.loads(line)
            found.setdefault(series["metric"].get("job", ""), []).extend(series["values"])
        return found

    def wait_for(self, metric: str, jobs: set[str]) -> dict[str, list[float]]:
        """The export of ``metric`` once every job has a sample in it."""
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            found = self.exported(metric)
            if jobs <= set(found):
                return found
            time.sleep(0.5)
        self.fail(f"{metric}: no sample for {sorted(jobs - set(found))}")

    def test_the_real_scrape_file_is_valid(self) -> None:
        done = subprocess.run(
            [VM, f"-promscrape.config={SCRAPE}", "-promscrape.config.dryRun", "-loggerLevel=ERROR"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_a_number_scraped_before_a_restart_is_read_after_it(self) -> None:
        stub = StubServer(("127.0.0.1", 0), Stub)
        threading.Thread(target=stub.serve_forever, daemon=True).start()
        scrape = self.scrape_file(stub.server_port)
        self.start(scrape)
        before = self.wait_for("apiome_restart_probe", SCRAPED)
        self.wait_for("up", SCRAPED | set(COLLECTED))
        # The services go away and the database restarts: nothing new can be scraped.
        stub.shutdown()
        stub.server_close()
        self.stop()
        self.start(scrape)
        after = self.exported("apiome_restart_probe")
        # The collectors keep only the metrics named in the scrape file, but for the certificates' own.
        self.assertEqual(set(after), SCRAPED | {"certificates"})
        for job in SCRAPED:
            self.assertIn(PROBE, after[job])
            self.assertGreaterEqual(len(after[job]), len(before[job]))
        self.assertTrue(SCRAPED <= set(self.exported("up")))


if __name__ == "__main__":
    unittest.main()
