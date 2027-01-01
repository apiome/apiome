"""What the metrics database reads from PostgreSQL, the containers, the disks and the certificates
(OPS-1.4, #8175; OPS-1.13, #8186).

Three kinds of test. The first reads docker-compose.prod.yml: no collector has a port, the ones that see
the whole machine share a network with the metrics database alone, and the exporter signs in as the role
that reads no customer's row. The second runs the certificate reader on certificates made with openssl. The
third runs the real VictoriaMetrics with the real scrape file against pages shaped like the collectors' own,
and reads back what it kept. Standard library only.

    VICTORIA_METRICS_BIN=/path/to/victoria-metrics-prod \\
      python3 -m unittest deploy/tests/test_infrastructure_metrics.py

Without ``VICTORIA_METRICS_BIN`` a ``victoria-metrics-prod`` on the PATH is used; without either, the third
kind is skipped (CI sets ``VICTORIA_METRICS_REQUIRED=1``, which makes that an error). The queries against
PostgreSQL are tested in apiome-db/test/metrics-role.test.ts, the proxy's page in test_caddy_rules.py, and
restarts and out-of-memory kills in test_container_kills.py.
"""

from __future__ import annotations

import contextlib
import http.server
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import unittest.mock
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "docker-compose.prod.yml"
CADDYFILE = ROOT / "deploy" / "Caddyfile"
SCRAPE = ROOT / "deploy" / "metrics" / "scrape.yml"
VM = os.environ.get("VICTORIA_METRICS_BIN") or shutil.which("victoria-metrics-prod")
COLLECTORS = ("postgres-exporter", "cadvisor", "node-exporter", "certificate-exporter")

_spec = importlib.util.spec_from_file_location(
    "certificate_exporter", ROOT / "deploy" / "metrics" / "certificate_exporter.py"
)
certificate_exporter = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(certificate_exporter)


def service_block(name: str) -> str:
    """The lines of one service of the production Compose file."""
    return re.search(rf"^  {re.escape(name)}:\n.*?(?=^  \S|^\S|\Z)", COMPOSE.read_text(), re.S | re.M)[0]


def networks(name: str) -> set[str]:
    """The networks a service is on."""
    return set(re.findall(r"^      - (\S+)", re.search(r"^    networks:\n((?:      .*\n)+)", service_block(name), re.M)[1], re.M))


class Composition(unittest.TestCase):
    """What the Compose file promises about the collectors."""

    def test_no_collector_has_a_port_or_a_route(self) -> None:
        caddyfile = CADDYFILE.read_text()
        for name in COLLECTORS:
            block = service_block(name)
            self.assertNotRegex(block, r"(?m)^    (ports|expose|network_mode|privileged):", name)
            self.assertNotIn(name, caddyfile)
            self.assertRegex(block, r"(?m)^    mem_limit: \d+m$", name)
            self.assertIn("no-new-privileges:true", block, name)

    def test_what_sees_the_whole_machine_is_reached_by_the_metrics_database_alone(self) -> None:
        for name in ("cadvisor", "node-exporter", "certificate-exporter"):
            self.assertEqual(networks(name), {"apiome-metrics"}, name)
        text = COMPOSE.read_text()
        others = set(re.findall(r"^  ([a-z][a-z0-9-]*):\n", text, re.M)) - set(COLLECTORS) - {"victoriametrics", "apiome-metrics"}
        for name in others:
            lines = [line for line in service_block(name).splitlines() if not line.lstrip().startswith("#")]
            self.assertNotIn("      - apiome-metrics", lines, name)
        self.assertRegex(text, r"(?m)^  apiome-metrics:\n    driver: bridge\n    internal: true$")
        self.assertIn("apiome-metrics", networks("victoriametrics"))

    def test_every_mount_of_the_machine_is_read_only(self) -> None:
        for name in COLLECTORS:
            mounts = re.search(r"^    volumes:\n((?:      .*\n)+)", service_block(name), re.M)[1]
            for mount in re.findall(r"^      - (\S+)", mounts, re.M):
                self.assertRegex(mount, r":ro(,rslave)?$", f"{name}: {mount}")

    def test_the_kernels_log_is_read_by_one_collector_and_by_nothing_it_does_not_need(self) -> None:
        self.assertRegex(service_block("cadvisor"), r"(?m)^    devices:\n      - /dev/kmsg:/dev/kmsg:r\n    cap_add: \[SYSLOG\]$")
        self.assertRegex(service_block("cadvisor"), r"--enable_metrics=\S*\boom_event\b")
        self.assertEqual(COMPOSE.read_text().count("- /dev/kmsg:"), 1)

    def test_each_request_to_a_disk_is_counted_once(self) -> None:
        found = re.search(r"device-exclude=(\S+)", service_block("node-exporter"))[1].replace("$$", "$")
        for disk in ("sda", "sdab", "vda", "xvda", "nvme0n1", "nvme1n2", "mmcblk0"):
            self.assertNotRegex(disk, found)
        for other in ("sda1", "vda15", "xvda1", "nvme0n1p2", "mmcblk0p1", "dm-0", "md127", "loop7", "ram0", "zram0", "sr0", "nbd3"):
            self.assertRegex(other, found)

    def test_the_exporter_signs_in_as_its_own_role_and_never_the_owner(self) -> None:
        block = service_block("postgres-exporter")
        self.assertIn("DATA_SOURCE_USER: apiome_metrics\n", block)
        self.assertIn("DATA_SOURCE_PASS: ${APIOME_METRICS_DB_PASSWORD:-}\n", block)
        self.assertNotIn("POSTGRES_PASSWORD", block)
        self.assertNotIn("POSTGRES_USER", block)


@unittest.skipUnless(shutil.which("openssl"), "no openssl")
class CertificateTests(unittest.TestCase):
    """The expiry of each certificate on the proxy's data volume."""

    def setUp(self) -> None:
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.data = Path(home.name)

    def issue(self, issuer: str, name: str, days: int) -> Path:
        """Put a certificate and its key where Caddy keeps them; return the certificate's path."""
        folder = self.data / "caddy" / "certificates" / issuer / name
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}.crt"
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-days",
             str(days), "-subj", f"/CN={name}", "-keyout", str(folder / f"{name}.key"), "-out", str(path)],
            check=True, capture_output=True,
        )
        return path

    def days(self) -> dict[str, int]:
        """Each hostname with the whole days its certificate has left."""
        ends, _ = certificate_exporter.Certificates(self.data).expiries()
        return {name: round((end - time.time()) / 86400) for name, end in ends.items()}

    def test_every_hostname_a_customers_included(self) -> None:
        self.issue("acme-v02.api.letsencrypt.org-directory", "api.example.test", 60)
        self.issue("acme-v02.api.letsencrypt.org-directory", "docs.customer.test", 18)
        self.issue("acme-v02.api.letsencrypt.org-directory", "wildcard_.example.test", 90)
        self.assertEqual(self.days(), {"api.example.test": 60, "docs.customer.test": 18, "*.example.test": 90})

    def test_the_end_is_what_openssl_says_before_and_after_2050(self) -> None:
        for name, days in (("soon.test", 30), ("far.test", 12_000)):  # the date's format changes in 2050
            path = self.issue("le", name, days)
            said = subprocess.run(
                ["openssl", "x509", "-enddate", "-noout", "-in", str(path)], check=True, capture_output=True, text=True
            ).stdout.strip().partition("=")[2]
            end = time.strptime(said, "%b %d %H:%M:%S %Y GMT")
            self.assertEqual(time.gmtime(certificate_exporter.expiry(path.read_text()))[:6], end[:6])

    def test_the_longest_of_two_issuers_counts_and_the_proxys_own_are_left_out(self) -> None:
        self.issue("zerossl", "api.example.test", 5)
        self.issue("le", "api.example.test", 70)
        self.issue("local", "browse.localhost", 1)
        self.assertEqual(self.days(), {"api.example.test": 70})

    def test_a_file_that_is_no_certificate_is_counted_and_hides_no_other(self) -> None:
        self.issue("le", "good.test", 40)
        for name, text in (("empty.test", ""), ("broken.test", "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----")):
            self.issue("le", name, 1).write_text(text)
        with contextlib.redirect_stderr(io.StringIO()) as log:
            text = certificate_exporter.Certificates(self.data).render()
        self.assertEqual(re.findall(r'hostname="([^"]+)"', text), ["good.test"])
        self.assertIn("apiome_certificate_files_unreadable 2\n", text)
        self.assertIn("broken.test.crt", log.getvalue())

    def test_a_renewed_certificate_is_read_again_and_a_removed_one_is_gone(self) -> None:
        certificates = certificate_exporter.Certificates(self.data)
        first = self.issue("le", "api.example.test", 10)
        before = certificates.expiries()[0]["api.example.test"]
        os.utime(first, ns=(1, 1))
        self.issue("le", "api.example.test", 90)
        self.assertGreater(certificates.expiries()[0]["api.example.test"], before)
        first.unlink()
        self.assertEqual(certificates.expiries(), ({}, 0))

    def test_no_private_key_is_opened(self) -> None:
        self.issue("le", "api.example.test", 10)
        opened = []
        real = Path.read_text
        with unittest.mock.patch.object(Path, "read_text", lambda path, *a: opened.append(path.name) or real(path, *a)):
            text = certificate_exporter.Certificates(self.data).render()
        self.assertEqual(opened, ["api.example.test.crt"])
        self.assertNotIn("PRIVATE", text)

    def test_it_serves_the_metrics_over_http(self) -> None:
        self.issue("le", "api.example.test", 10)
        served = certificate_exporter.server(certificate_exporter.Certificates(self.data), 0, "127.0.0.1")
        threading.Thread(target=served.serve_forever, daemon=True).start()
        self.addCleanup(served.server_close)
        self.addCleanup(served.shutdown)
        answer = urllib.request.urlopen(f"http://127.0.0.1:{served.server_port}/metrics", timeout=5)
        self.assertIn("text/plain", answer.headers["Content-Type"])
        self.assertIn('{hostname="api.example.test"}', answer.read().decode())


#: Lines shaped like each collector's page: what must be kept, and what must not.
PAGES = {
    "postgres": """
apiome_pg_connections_open{application_name="apiome-rest",server="postgres:5432"} 9
pg_up 1
go_goroutines 12
""",
    "cadvisor": """
container_cpu_usage_seconds_total{container_label_com_docker_compose_project="apiome",container_label_com_docker_compose_service="rest",cpu="total",id="/system.slice/docker-1.scope",image="apiome-rest",name="apiome-rest-1"} 7
container_spec_memory_limit_bytes{container_label_com_docker_compose_project="apiome",container_label_com_docker_compose_service="rest",id="/system.slice/docker-1.scope",image="apiome-rest",name="apiome-rest-1"} 0
container_cpu_usage_seconds_total{container_label_com_docker_compose_project="",container_label_com_docker_compose_service="",cpu="total",id="/",image="",name=""} 99
container_cpu_cfs_throttled_periods_total{container_label_com_docker_compose_project="apiome",container_label_com_docker_compose_service="caddy",id="/c",image="caddy:2.8-alpine",name="apiome-caddy-1"} 2
container_cpu_cfs_throttled_seconds_total{container_label_com_docker_compose_project="apiome",container_label_com_docker_compose_service="caddy",id="/c",image="caddy:2.8-alpine",name="apiome-caddy-1"} 2
container_oom_events_total{container_label_com_docker_compose_project="apiome",container_label_com_docker_compose_service="caddy",id="/c",image="caddy:2.8-alpine",name="apiome-caddy-1"} 0
container_start_time_seconds{container_label_com_docker_compose_project="apiome",container_label_com_docker_compose_service="rest",id="/r",image="apiome-rest",name="apiome-rest-1"} 5
container_start_time_seconds{container_label_com_docker_compose_project="apiome",container_label_com_docker_compose_service="caddy",id="/c",image="caddy:2.8-alpine",name="apiome-caddy-1"} 5
container_creation_time_seconds{container_label_com_docker_compose_project="apiome",container_label_com_docker_compose_service="cadvisor",id="/a",image="registry.test:5000/google/cadvisor:v0.61.1@sha256:0f",name="apiome-cadvisor-1"} 4
container_creation_time_seconds{container_label_com_docker_compose_project="apiome",container_label_com_docker_compose_service="bare",id="/b",image="registry.test:5000/google/bare",name="apiome-bare-1"} 4
container_memory_cache{container_label_com_docker_compose_project="apiome",container_label_com_docker_compose_service="rest",id="/x",image="i",name="apiome-rest-1"} 5
machine_cpu_cores{boot_id="b",machine_id="m",system_uuid="u"} 8
""",
    "node": """
node_filesystem_size_bytes{device="/dev/sda2",device_error="",fstype="ext4",mountpoint="/"} 100
node_filesystem_avail_bytes{device="/dev/sda2",device_error="",fstype="ext4",mountpoint="/"} 30
node_pressure_io_waiting_seconds_total 12.5
node_pressure_io_stalled_seconds_total 11.5
node_disk_reads_completed_total{device="sda"} 9
node_disk_read_time_seconds_total{device="sda"} 0.5
node_disk_writes_completed_total{device="sda"} 8
node_disk_write_time_seconds_total{device="sda"} 0.6
node_disk_read_bytes_total{device="sda"} 4096
node_disk_io_time_seconds_total{device="sda"} 7
node_filesystem_files{device="/dev/sda2",device_error="",fstype="ext4",mountpoint="/"} 4
""",
    "caddy": """
caddy_http_request_duration_seconds_count{code="404",handler="subroute",method="GET",server="srv0"} 3
caddy_http_response_duration_seconds_count{code="404",handler="subroute",method="GET",server="srv0"} 2
caddy_http_request_duration_seconds_bucket{code="404",handler="subroute",method="GET",server="srv0",le="1"} 3
""",
    "certificates": """
apiome_certificate_expiry_timestamp_seconds{hostname="docs.customer.test"} 1900000000
""",
}


class Pages(http.server.BaseHTTPRequestHandler):
    """Every collector at once: the first part of the path names the job."""

    def do_GET(self) -> None:  # noqa: N802 - the http.server name
        body = PAGES.get(self.path.strip("/"), "\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        """Keep the test output quiet."""


@unittest.skipIf(not VM and os.environ.get("VICTORIA_METRICS_REQUIRED") != "1", "no victoria-metrics-prod")
class Kept(unittest.TestCase):
    """What the real scrape file keeps of each collector's page."""

    def test_only_what_a_panel_reads_is_kept_under_steady_labels(self) -> None:
        self.assertTrue(VM, "VICTORIA_METRICS_REQUIRED=1 but no victoria-metrics-prod found")
        pages = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Pages)
        threading.Thread(target=pages.serve_forever, daemon=True).start()
        self.addCleanup(pages.server_close)
        self.addCleanup(pages.shutdown)
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        jobs = re.split(r"(?m)^(?=  - job_name: )", SCRAPE.read_text())
        text = jobs[0] + "".join(self.pointed(job, pages.server_port) for job in jobs[1:])
        scrape = Path(home.name) / "scrape.yml"
        scrape.write_text(re.sub(r"scrape_(interval|timeout): \d+s", r"scrape_\1: 1s", text))
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        process = subprocess.Popen(
            [VM, f"-storageDataPath={home.name}/data", f"-promscrape.config={scrape}",
             f"-httpListenAddr=127.0.0.1:{port}", "-storage.minFreeDiskSpaceBytes=1MB", "-loggerLevel=ERROR"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.addCleanup(process.wait, 30)
        self.addCleanup(process.terminate)
        self.assertEqual(
            self.kept(port),
            {
                ("apiome_pg_connections_open", "postgres", "application_name=apiome-rest"),
                ("pg_up", "postgres", ""),
                ("container_cpu_usage_seconds_total", "cadvisor", "cpu=total,name=apiome-rest-1,project=apiome,service=rest"),
                ("container_spec_memory_limit_bytes", "cadvisor", "name=apiome-rest-1,project=apiome,service=rest"),
                ("container_cpu_cfs_throttled_periods_total", "cadvisor", "name=apiome-caddy-1,project=apiome,service=caddy"),
                ("container_oom_events_total", "cadvisor", "name=apiome-caddy-1,project=apiome,service=caddy"),
                ("container_start_time_seconds", "cadvisor", "name=apiome-rest-1,project=apiome,service=rest"),
                ("container_start_time_seconds", "cadvisor", "name=apiome-caddy-1,project=apiome,service=caddy,version=2.8-alpine"),
                ("container_creation_time_seconds", "cadvisor", "name=apiome-cadvisor-1,project=apiome,service=cadvisor,version=0.61.1"),
                ("container_creation_time_seconds", "cadvisor", "name=apiome-bare-1,project=apiome,service=bare"),
                ("machine_cpu_cores", "cadvisor", ""),
                ("node_pressure_io_waiting_seconds_total", "node", ""),
                ("node_disk_reads_completed_total", "node", "device=sda"),
                ("node_disk_read_time_seconds_total", "node", "device=sda"),
                ("node_disk_writes_completed_total", "node", "device=sda"),
                ("node_disk_write_time_seconds_total", "node", "device=sda"),
                ("node_filesystem_size_bytes", "node", "device=/dev/sda2,fstype=ext4,mountpoint=/"),
                ("node_filesystem_avail_bytes", "node", "device=/dev/sda2,fstype=ext4,mountpoint=/"),
                ("caddy_http_request_duration_seconds_count", "caddy", "code=404,handler=subroute,method=GET,server=srv0"),
                ("caddy_http_response_duration_seconds_count", "caddy", "code=404,handler=subroute,method=GET,server=srv0"),
                ("apiome_certificate_expiry_timestamp_seconds", "certificates", "hostname=docs.customer.test"),
            },
        )

    @staticmethod
    def pointed(job: str, port: int) -> str:
        """One job of the scrape file, reading its page from the test's server."""
        name = re.match(r"  - job_name: (\S+)", job)[1]
        job = re.sub(r"metrics_path: \S+", f"metrics_path: /{name}", job)
        return re.sub(r'targets: \["[^"]+"\]', f'targets: ["127.0.0.1:{port}"]', job)

    def kept(self, port: int) -> set[tuple[str, str, str]]:
        """Each series kept of the five jobs: its name, its job, its other labels."""
        query = urllib.parse.urlencode({"match[]": '{job=~"' + "|".join(PAGES) + '"}'})
        deadline = time.monotonic() + 30
        found: set[tuple[str, str, str]] = set()
        while time.monotonic() < deadline:
            time.sleep(0.5)
            try:
                body = urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/export?{query}", timeout=5).read().decode()
            except OSError:
                continue
            found = set()
            for line in body.splitlines():
                metric = json.loads(line)["metric"]
                name, job, _ = metric.pop("__name__"), metric.pop("job"), metric.pop("instance")
                if name != "up" and not name.startswith("scrape_"):
                    found.add((name, job, ",".join(f"{key}={value}" for key, value in sorted(metric.items()))))
            if {job for _, job, _ in found} == set(PAGES):
                return found
        self.fail(f"not every job was read: {found}")


if __name__ == "__main__":
    unittest.main()
