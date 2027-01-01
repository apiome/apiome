"""What the public proxy blocks, limits and sends (REL-11, #8100).

Runs the real Caddyfiles in the real Caddy, with stub services behind it. Only what a test machine
cannot offer is changed, in the adapted JSON: the listen addresses, TLS, the upstream addresses and
the length of the timeouts. Standard library only.

    CADDY_BIN=/path/to/caddy python3 -m unittest deploy/tests/test_caddy_rules.py

Without ``CADDY_BIN`` a ``caddy`` on the PATH is used; without either, the tests that need it are
skipped (CI sets ``CADDY_REQUIRED=1``, which makes that an error).
"""

from __future__ import annotations

import http.client
import http.server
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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CADDYFILE = ROOT / "deploy" / "Caddyfile"
BROKER_CADDYFILE = ROOT / "deploy" / "Caddyfile.pact-broker"
CADDY = os.environ.get("CADDY_BIN") or shutil.which("caddy")

API, MCP, MOCK, STUDIO, BROKER = "api.test", "mcp.test", "mock.test", "studio.test", "broker.test"
BROWSE = "browse.test"
CUSTOM = "docs.customer.test"
ENV = {
    "DEPLOY_API_DOMAIN": API,
    "DEPLOY_MCP_DOMAIN": MCP,
    "DEPLOY_MOCK_DOMAIN": MOCK,
    "DEPLOY_STUDIO_DOMAIN": STUDIO,
    "DEPLOY_BROWSE_DOMAIN": BROWSE,
    "BROKER_DOMAIN": BROKER,
    "ACME_EMAIL": "ops@example.test",
}
MIB = 1024 * 1024
#: Where the proxy serves its own metrics (OPS-1.4, #8175): a port the Compose file never publishes.
METRICS_ADDRESS = ":9180"
TOKEN_HEADER = "X-Internal-Service-Token"
#: The body timeout the tests run with, in seconds; streams below last longer than this.
TEST_BODY_TIMEOUT = 2
STREAM_EVENTS = 7


def internal_rest_paths() -> list[str]:
    """Every REST path that is internal: under ``/v1/internal``, or taking the service token."""
    document = json.loads((ROOT / "apiome-rest" / "openapi.json").read_text())
    found = set()
    for path, item in document["paths"].items():
        for operation in item.values():
            if not isinstance(operation, dict):
                continue
            names = {str(p.get("name", "")).lower() for p in operation.get("parameters", [])}
            if path.startswith("/v1/internal") or TOKEN_HEADER.lower() in names:
                found.add(re.sub(r"\{[^}]+\}", "some-id", path))
    return sorted(found)


def internal_rest_prefixes() -> list[str]:
    """Every ``/v1/internal`` router prefix in the REST source, in the OpenAPI document or not."""
    found = set()
    for source in (ROOT / "apiome-rest" / "src" / "app").glob("*.py"):
        found.update(re.findall(r'prefix\s*=\s*"(/v1/internal[^"]*)"', source.read_text()))
    return sorted(found)


def internal_mock_paths() -> list[str]:
    """Every reserved single-segment path (``X_PATH = "/__x__"``) in the mock's source."""
    found = set()
    for source in (ROOT / "apiome-mock" / "src").rglob("*.py"):
        found.update(re.findall(r'^[A-Z_]+_PATH\s*=\s*"(/__\w+__)"', source.read_text(), re.M))
    return sorted(found)


class StubServer(http.server.ThreadingHTTPServer):
    """The stub's server, quiet when Caddy drops a connection it refused."""

    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        """Requests cut off half-way are what these tests cause."""


class Stub(http.server.BaseHTTPRequestHandler):
    """A service behind the proxy: answers 200 with the bytes it received, streams on ``/stream``."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *args) -> None:
        """Keep the test output quiet."""

    def _answer(self) -> None:
        received = 0
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            while size := int(self.rfile.readline().strip() or b"0", 16):
                received += len(self.rfile.read(size))
                self.rfile.readline()
            self.rfile.readline()
        else:
            left = int(self.headers.get("Content-Length") or 0)
            while left and (chunk := self.rfile.read(min(left, MIB))):
                received += len(chunk)
                left -= len(chunk)
        if "stream" in self.path:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            for number in range(STREAM_EVENTS):
                self.wfile.write(f"data: {number}\n\n".encode())
                self.wfile.flush()
                time.sleep(TEST_BODY_TIMEOUT / 4)
            self.close_connection = True
            return
        body = str(received).encode()
        self.send_response(next((code for code in (404, 429) if self.path == f"/answers/{code}"), 200))
        self.send_header("Content-Length", str(len(body)))
        for name in ("For", "Host", "Proto"):
            self.send_header(f"Seen-{name}", self.headers.get(f"X-Forwarded-{name}", ""))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_PUT = _answer


def free_port() -> int:
    """A port nothing listens on."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def adapt(caddyfile: Path) -> dict:
    """The Caddyfile as Caddy's own JSON configuration."""
    done = subprocess.run(
        [CADDY, "adapt", "--adapter", "caddyfile", "--config", str(caddyfile)],
        env={**os.environ, **ENV}, capture_output=True, text=True, check=True,
    )
    return json.loads(done.stdout)


def walk(node):
    """Every dict in a JSON tree."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk(value)


class Proxy:
    """One Caddyfile, running."""

    def __init__(self, caddyfile: Path) -> None:
        self.stub = StubServer(("127.0.0.1", 0), Stub)
        threading.Thread(target=self.stub.serve_forever, daemon=True).start()
        self.port = free_port()
        self.config = adapt(caddyfile)
        config = json.loads(json.dumps(self.config))
        config["admin"] = {"disabled": True}
        config["apps"].pop("tls", None)
        servers = config["apps"]["http"]["servers"]
        tls_site = next(s for s in servers.values() if ":443" in s["listen"])
        tls_site["listen"] = [f"127.0.0.1:{self.port}"]
        tls_site.pop("tls_connection_policies", None)
        tls_site["automatic_https"] = {"disable": True}
        tls_site["read_timeout"] = TEST_BODY_TIMEOUT * 1_000_000_000
        # The metrics page (#8175), moved to a free port; the self-hosted Pact Broker's file has none.
        metrics_site = next((s for s in servers.values() if METRICS_ADDRESS in s["listen"]), None)
        config["apps"]["http"]["servers"] = {"site": tls_site}
        if metrics_site:
            self.metrics_port = free_port()
            metrics_site["listen"] = [f"127.0.0.1:{self.metrics_port}"]
            metrics_site["automatic_https"] = {"disable": True}
            config["apps"]["http"]["servers"]["metrics"] = metrics_site
        for node in walk(tls_site):
            if node.get("handler") == "reverse_proxy":
                node["upstreams"] = [{"dial": f"127.0.0.1:{self.stub.server_port}"}]
                node.pop("health_checks", None)
        self.home = tempfile.TemporaryDirectory()
        path = Path(self.home.name) / "caddy.json"
        path.write_text(json.dumps(config))
        self.log = open(Path(self.home.name) / "log", "w+")  # noqa: SIM115 - closed in stop()
        self.process = subprocess.Popen(
            [CADDY, "run", "--config", str(path)], stdout=self.log, stderr=self.log,
            env={**os.environ, "XDG_DATA_HOME": self.home.name, "XDG_CONFIG_HOME": self.home.name},
        )
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=1).close()
                return
            except OSError:
                time.sleep(0.1)
        self.log.seek(0)
        output = self.log.read()
        self.stop()
        raise RuntimeError(f"Caddy did not start:\n{output}")

    def request(self, host: str, path: str, method: str = "GET", body=None, headers=None, chunked=False):
        """Send one request; return its status, headers and body."""
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            try:
                connection.request(
                    method, path, body=body, headers={"Host": host, **(headers or {})}, encode_chunked=chunked
                )
            except (BrokenPipeError, ConnectionResetError):
                pass  # refused before the whole body was sent; the answer is still there to read
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def stop(self) -> None:
        """Stop Caddy and the stub."""
        self.process.terminate()
        self.process.wait(10)
        self.log.close()
        self.stub.shutdown()
        self.stub.server_close()
        self.home.cleanup()


class CaddyCase(unittest.TestCase):
    """A test class with one running proxy."""

    caddyfile = CADDYFILE

    @classmethod
    def setUpClass(cls) -> None:
        if not CADDY:
            if os.environ.get("CADDY_REQUIRED"):
                raise RuntimeError("CADDY_REQUIRED is set and there is no caddy")
            raise unittest.SkipTest("no caddy: set CADDY_BIN")
        cls.proxy = Proxy(cls.caddyfile)
        cls.addClassCleanup(cls.proxy.stop)

    def assert_hidden(self, host: str, path: str) -> None:
        """The path answers 404 with and without a token, and never reaches the service."""
        for headers in ({}, {TOKEN_HEADER: "token", "Authorization": "Bearer token"}):
            for method in ("GET", "POST"):
                status, _, body = self.proxy.request(host, path, method, headers=headers)
                self.assertEqual((status, body), (404, b""), f"{method} {host}{path}")


class InternalPathTests(CaddyCase):
    """The internal paths answer 404 from outside."""

    def test_every_internal_rest_route_is_hidden(self) -> None:
        paths = internal_rest_paths() + [f"{prefix}/new" for prefix in internal_rest_prefixes()]
        self.assertGreater(len(paths), 10)
        for path in ["/v1/internal", *paths]:
            self.assert_hidden(API, path)

    def test_the_metrics_path_is_hidden(self) -> None:
        # OPS-1.2 (#8173): REST's metrics are left out of the OpenAPI document, so name them here.
        self.assertIn("/v1/internal/metrics", internal_rest_prefixes())
        for path in ("/v1/internal/metrics", "/v1/internal/metrics/", "/v1/internal/metrics?format=text"):
            self.assert_hidden(API, path)

    def test_every_internal_mock_route_is_hidden(self) -> None:
        paths = internal_mock_paths()
        self.assertEqual(paths, ["/__preview__", "/__sandbox__"])
        for path in paths:
            self.assert_hidden(MOCK, path)
            self.assert_hidden(MOCK, f"{path}/")

    def test_other_spellings_do_not_get_through(self) -> None:
        for path in ("/v1/%69nternal/x", "//v1//internal/x", "/v1/x/../internal/x", "/v1/internal/x?a=b"):
            self.assert_hidden(API, path)
        for path in ("/%5f_preview__", "//__sandbox__"):
            self.assert_hidden(MOCK, path)

    def test_the_public_paths_still_answer(self) -> None:
        for host, path in (
            (API, "/v1/projects/acme-corp"), (API, "/v1/ops/dashboard"), (API, "/readyz"),
            (API, "/v1/tenants/acme-corp/sso/providers/some-id"), (API, "/v1/mock/some-id/pets"),
            (MOCK, "/acme/pets/1.0.0/__mock__/fixture-packs"), (MOCK, "/acme/pets/1.0.0/pets"),
            (MCP, "/mcp"), (STUDIO, "/"), (BROWSE, "/"), (CUSTOM, "/"),
        ):
            self.assertEqual(self.proxy.request(host, path)[0], 200, f"{host}{path}")


class LimitTests(CaddyCase):
    """Body sizes and timeouts."""

    def test_the_largest_import_passes_and_a_larger_body_is_413(self) -> None:
        largest = b"x" * (43 * MIB)  # 32 MiB, the archive limit, as base64
        self.assertEqual(self.proxy.request(API, "/v1/import", "POST", largest)[::2], (200, str(len(largest)).encode()))
        self.assertEqual(self.proxy.request(API, "/v1/import", "POST", b"x" * (49 * MIB))[0], 413)

    def test_each_site_has_its_limit(self) -> None:
        for host, limit in ((MCP, 4), (MOCK, 2), (STUDIO, 48), (BROWSE, 2), (CUSTOM, 1)):
            self.assertEqual(self.proxy.request(host, "/x", "POST", b"x" * (limit * MIB))[0], 200, host)
            self.assertEqual(self.proxy.request(host, "/x", "POST", b"x" * (limit * MIB + 1))[0], 413, host)

    def test_a_body_that_does_not_say_its_size_is_limited_too(self) -> None:
        chunks = (b"x" * MIB for _ in range(6))
        status = self.proxy.request(
            MCP, "/mcp", "POST", chunks, {"Transfer-Encoding": "chunked"}, chunked=True
        )[0]
        self.assertEqual(status, 413)

    def test_event_streams_and_mcp_sessions_outlive_the_timeouts(self) -> None:
        for host, method, body in ((MOCK, "GET", None), (MCP, "GET", None), (MCP, "POST", b"{}")):
            started = time.monotonic()
            _, _, answer = self.proxy.request(host, "/stream", method, body)
            self.assertEqual(answer.count(b"data:"), STREAM_EVENTS, f"{method} {host}")
            self.assertGreater(time.monotonic() - started, TEST_BODY_TIMEOUT)

    def test_a_stalled_body_is_cut_off(self) -> None:
        with socket.create_connection(("127.0.0.1", self.proxy.port), timeout=TEST_BODY_TIMEOUT * 5) as client:
            client.sendall(f"POST /v1/x HTTP/1.1\r\nHost: {API}\r\nContent-Length: 100\r\n\r\nab".encode())
            answer = b""
            while chunk := client.recv(4096):  # ends when Caddy closes; a kept connection times out
                answer += chunk
        # Caddy 2.8 closes with an empty answer. The service's own (the bytes it received) never comes.
        self.assertEqual(answer.partition(b"\r\n\r\n")[2], b"")

    def test_the_configured_timeouts(self) -> None:
        for server in self.proxy.config["apps"]["http"]["servers"].values():
            self.assertEqual(server["read_header_timeout"], 10_000_000_000)
            self.assertEqual(server["read_timeout"], 300_000_000_000)


class HeaderTests(CaddyCase):
    """HSTS on customers' own hostnames, and the headers of a refusal."""

    def test_a_hidden_path_answers_with_the_security_headers_and_does_not_name_the_proxy(self) -> None:
        for host, path in ((API, "/v1/internal/x"), (MOCK, "/__sandbox__")):
            headers = self.proxy.request(host, path)[1]
            self.assertIn("preload", headers.get("Strict-Transport-Security", ""), host)
            self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff", host)
            self.assertNotIn("Server", headers, host)

    def test_a_custom_domain_is_not_bound_beyond_its_own_hostname(self) -> None:
        source = (ROOT / "apiome-rest" / "src" / "app" / "slate_domains.py").read_text()
        reported = re.search(r"^HSTS_MAX_AGE_SECONDS = ([\d_]+)", source, re.M)
        sent = self.proxy.request(CUSTOM, "/")[1]["Strict-Transport-Security"]
        self.assertEqual(sent, f"max-age={int(reported[1])}")
        self.assertLessEqual(int(reported[1]), 86_400)


class BrowseTests(CaddyCase):
    """The site of the optional Browse service (REL-10, #8098)."""

    def test_what_the_caller_sent_as_forwarded_headers_is_replaced(self) -> None:
        forged = {"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Host": "evil.test", "X-Forwarded-Proto": "ftp"}
        seen = self.proxy.request(BROWSE, "/", headers=forged)[1]
        self.assertEqual((seen["Seen-For"], seen["Seen-Host"], seen["Seen-Proto"]), ("127.0.0.1", BROWSE, "http"))

    def test_browse_sends_its_own_security_headers(self) -> None:
        self.assertNotIn("Strict-Transport-Security", self.proxy.request(BROWSE, "/")[1])

    def test_an_install_without_browse_asks_for_no_public_certificate(self) -> None:
        with unittest.mock.patch.dict(ENV), unittest.mock.patch.dict(os.environ):
            del ENV["DEPLOY_BROWSE_DOMAIN"]
            os.environ.pop("DEPLOY_BROWSE_DOMAIN", None)  # the workflow sets it
            hosts = [host for node in walk(adapt(CADDYFILE)) for host in node.get("host", []) if "browse" in host]
        self.assertEqual(hosts, ["browse.localhost"])


class MetricsTests(CaddyCase):
    """The proxy's own numbers (OPS-1.4, #8175)."""

    def page(self, path: str = "/metrics") -> tuple[int, str]:
        """Status and text of a path on the metrics port."""
        connection = http.client.HTTPConnection("127.0.0.1", self.proxy.metrics_port, timeout=10)
        self.addCleanup(connection.close)
        connection.request("GET", path)
        response = connection.getresponse()
        return response.status, response.read().decode()

    def counted(self, which: str, code: str) -> float:
        """Requests with a status: every one (``request``), or the ones a service answered (``response``)."""
        pattern = rf'^caddy_http_{which}_duration_seconds_count\{{code="{code}",.*\}} (\S+)$'
        return sum(float(value) for value in re.findall(pattern, self.page()[1], re.M))

    def refusals(self) -> list[float]:
        """What the dashboard draws (``monitor_panels.py``): 404s the proxy raised, then every 413 and 429."""
        own = self.counted("request", "404") - self.counted("response", "404")
        return [own, self.counted("request", "413"), self.counted("request", "429")]

    def test_each_refusal_is_counted_and_told_from_a_services_own_404(self) -> None:
        before = self.refusals()
        self.assertEqual(self.proxy.request(API, "/v1/internal/x")[0], 404)
        self.assertEqual(self.proxy.request(MOCK, "/__sandbox__/x")[0], 404)
        self.assertEqual(self.proxy.request(MCP, "/mcp", "POST", b"x" * (5 * MIB))[0], 413)
        for _ in range(3):
            self.assertEqual(self.proxy.request(MOCK, "/answers/429")[0], 429)
        for _ in range(4):
            self.assertEqual(self.proxy.request(API, "/answers/404")[0], 404)
        self.assertEqual([after - was for after, was in zip(self.refusals(), before)], [2, 1, 3])

    def test_the_page_names_no_hostname_and_serves_nothing_else(self) -> None:
        self.proxy.request(CUSTOM, "/")
        status, text = self.page()
        self.assertEqual(status, 200)
        for host in (API, CUSTOM):
            self.assertNotIn(host, text)
        self.assertEqual(self.page("/config/")[0], 404)

    def test_no_public_hostname_answers_with_it(self) -> None:
        for host in (API, MCP, MOCK, STUDIO, BROWSE, CUSTOM):
            self.assertNotIn(b"caddy_http", self.proxy.request(host, "/metrics")[2], host)
        ports = re.search(r"^  caddy:\n.*?^    ports:\n(.*?)^    \w", (ROOT / "docker-compose.prod.yml").read_text(), re.S | re.M)
        self.assertNotIn(METRICS_ADDRESS[1:], ports[1])


class PactBrokerTests(CaddyCase):
    """The self-hosted Pact Broker's proxy serves the same API, so it hides the same paths."""

    caddyfile = BROKER_CADDYFILE

    def test_internal_paths_are_hidden_and_the_broker_answers(self) -> None:
        for path in internal_rest_paths():
            self.assert_hidden(BROKER, path)
        self.assertEqual(self.proxy.request(BROKER, "/v1/pacts/acme-corp")[0], 200)
        self.assertEqual(self.proxy.request(BROKER, "/x", "POST", b"x" * (49 * MIB))[0], 413)


class ListTests(unittest.TestCase):
    """The list of internal paths is one list, though two files carry it."""

    def test_both_caddyfiles_carry_the_same_list(self) -> None:
        lists = [
            re.search(r"\(rest_internal\) \{.*?\n\}", path.read_text(), re.S)[0]
            for path in (CADDYFILE, BROKER_CADDYFILE)
        ]
        self.assertEqual(*lists)


if __name__ == "__main__":
    unittest.main()
