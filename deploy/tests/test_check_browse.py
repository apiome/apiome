"""The check that runs after a Browse deploy, and the settings the deploy gives it (REL-10, #8098).

    python3 -m unittest deploy/tests/test_check_browse.py

A stub plays Browse, the REST API and the mock's relay. Standard library only.
"""

from __future__ import annotations

import contextlib
import http.server
import importlib.util
import io
import json
import re
import sys
import threading
import unittest
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
VERSION = "acme-corp/orders-api/1.1.0"
PROJECT = "/tenant/acme-corp/orders-api"
SECURITY_TXT = "Contact: mailto:security@example.com\nExpires: 2027-06-01T00:00:00.000Z\n"

_spec = importlib.util.spec_from_file_location("check_browse", ROOT / "deploy" / "check_browse.py")
check_browse = importlib.util.module_from_spec(_spec)
sys.modules["check_browse"] = check_browse
_spec.loader.exec_module(check_browse)


def report_link(page: str) -> str:
    """A **Report this API** link as Browse renders it.

    :param page: The address the e-mail names.
    """
    body = quote(f"Page: {page}\r\n\r\nWhat is wrong with it?\r\n", safe="")
    return f'<a href="mailto:security@example.com?subject=Report&amp;body={body}">Report this API</a>'


class Browse(http.server.BaseHTTPRequestHandler):
    """A healthy Browse under ``/apis``. ``server.faults`` replaces an answer: path to (status, headers, body)."""

    def log_message(self, *args) -> None:
        """Keep the test output quiet."""

    def _healthy(self, path: str, body: bytes) -> tuple[int, dict[str, str], str]:
        base = self.server.base
        if path == PROJECT + "/1.1.0":
            settings = json.dumps({
                "restApiBaseUrl": f"{base}/v1", "mockBaseUrl": self.server.mock, "relayToken": "token",
            }, separators=(",", ":"))
            return 200, {}, report_link(base + path) + f"<script>push([1,{json.dumps(settings)}])</script>"
        if path == PROJECT:
            return 200, {}, report_link(base + path)
        if path == "/.well-known/security.txt":
            return 200, {}, SECURITY_TXT
        if path == f"/v1/schema/{VERSION}":
            return 200, {"Access-Control-Allow-Origin": self.headers["Origin"]}, "{}"
        if path == "/search?q=orders-api":
            return 200, {}, f'<a href="/apis{PROJECT}">Orders</a>'
        if path == PROJECT + "/changelog.xml":
            return 200, {}, f"<link>{base}{PROJECT}</link>"
        if path == "/tenant/acme-corp/llms.txt":
            return 200, {}, f"- [Orders]({base}{PROJECT}/1.1.0): orders"
        if path == "/portal/sign-out":
            return (303, {"Location": "/"}, "") if self.headers["Origin"] == self.server.origin else (403, {}, "")
        if path == "/api/try-it":
            asked = json.loads(body)
            valid = self.headers["X-Apiome-Try-It-Token"] == "token" and asked["url"] == f"{self.server.mock}/"
            return (200, {}, '{"status":404}') if valid else (403, {}, "refused")
        return (200, {}, "ok") if path in ("/", "/livez", "/readyz") else (404, {}, "")

    def _answer(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        path = self.path.removeprefix("/apis")
        status, headers, text = self.server.faults.get(path) or self._healthy(path, body)
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(text.encode())

    do_GET = do_POST = _answer


class CheckTests(unittest.TestCase):
    """What the check says about a healthy deployment, and about each fault."""

    def setUp(self) -> None:
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Browse)
        self.server.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.server.base = f"{self.server.origin}/apis"
        self.server.mock = f"https://mock.example.com/{VERSION}"
        self.server.faults = {}
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def check(self) -> tuple[int, str]:
        """Run the check on the stub; its exit status and output."""
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = check_browse.main([f"{self.server.base}/", VERSION])
        return status, output.getvalue()

    def assert_fails(self, name: str, says: str) -> None:
        """Only the named check fails, and its line holds the text."""
        status, output = self.check()
        failed = [line for line in output.splitlines() if line.startswith("FAILED")]
        self.assertEqual((status, len(failed)), (1, 1), output)
        self.assertIn(f" {name}: ", failed[0])
        self.assertIn(says, failed[0])

    def test_a_healthy_site_under_a_sub_path_passes(self) -> None:
        status, output = self.check()
        self.assertEqual(status, 0, output)
        self.assertEqual(output.count("ok "), len(check_browse.CHECKS), output)

    def test_an_old_image_without_probes_fails(self) -> None:
        self.server.faults["/livez"] = (404, {}, "")
        self.assert_fails("Health", "/livez answered 404")

    def test_a_refused_page_fails(self) -> None:
        self.server.faults["/"] = (503, {}, "")
        self.assert_fails("Home page", "503")

    def test_a_rest_api_that_does_not_know_the_site_fails(self) -> None:
        self.server.faults[f"/v1/schema/{VERSION}"] = (200, {}, "{}")
        self.assert_fails("Version page", "APIOME_CORS_ALLOWED_ORIGINS")

    def test_a_search_that_finds_nothing_fails(self) -> None:
        self.server.faults["/search?q=orders-api"] = (200, {}, "No results for orders-api")
        self.assert_fails("Search", "does not find")

    def test_a_relay_that_refuses_or_cannot_reach_the_mock_fails(self) -> None:
        self.server.faults["/api/try-it"] = (403, {}, "refused")
        self.assert_fails("Try It", "403")
        self.server.faults["/api/try-it"] = (200, {}, '{"status":502,"gateway":true}')
        self.assert_fails("Try It", "APIOME_MOCK_PUBLIC_BASE_URL")

    def test_a_version_without_a_mock_skips_try_it_and_says_so(self) -> None:
        self.server.mock = None
        status, output = self.check()
        self.assertEqual(status, 0, output)
        self.assertIn("skipped  Try It", output)

    def test_links_to_another_address_fail(self) -> None:
        for name, path, body in (
            ("Changelog feed", f"{PROJECT}/changelog.xml", "<link>http://localhost:3003/x</link>"),
            ("Changelog feed", f"{PROJECT}/changelog.xml", "<link>/tenant/acme-corp</link>"),
            ("llms.txt", "/tenant/acme-corp/llms.txt", f"[Orders](https://{check_browse.FORGED_HOST}/x)"),
        ):
            self.server.faults = {path: (200, {}, body)}
            self.assert_fails(name, "BROWSE_PUBLIC_URL")

    def test_a_portal_with_the_wrong_public_address_fails(self) -> None:
        self.server.faults["/portal/sign-out"] = (403, {}, "Forbidden")
        self.assert_fails("Portal", "BROWSE_PUBLIC_URL")

    def test_a_site_without_a_contact_address_fails(self) -> None:
        self.server.faults["/.well-known/security.txt"] = (404, {}, "no contact address")
        self.assert_fails("security.txt", "APIOME_CONTACT_EMAIL")
        self.server.faults = {"/.well-known/security.txt": (200, {}, "<html>Sign in</html>")}
        self.assert_fails("security.txt", "without a Contact")

    def test_a_page_without_its_report_link_fails(self) -> None:
        self.server.faults[PROJECT] = (200, {}, "<h1>Orders</h1>")
        self.assert_fails("Report link", "APIOME_CONTACT_EMAIL")
        self.server.faults[PROJECT] = (200, {}, report_link(PROJECT))
        self.assert_fails("Report link", "BROWSE_PUBLIC_URL")

    def test_a_site_that_does_not_answer_fails_every_check(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = check_browse.main(["http://127.0.0.1:1", VERSION])
        self.assertEqual((status, output.getvalue().count("FAILED")), (1, len(check_browse.CHECKS)))

    def test_wrong_arguments_are_a_usage_error(self) -> None:
        for arguments in (["browse.example.com", VERSION], ["https://browse.example.com", "acme-corp/orders-api"]):
            with self.assertRaises(SystemExit) as stopped, contextlib.redirect_stderr(io.StringIO()):
                check_browse.main(arguments)
            self.assertEqual(stopped.exception.code, 2)


def settings_browse_reads() -> set[str]:
    """Every operator setting named in Browse's source, tests left out."""
    found = set()
    sources = [source for folder in ("lib", "src") for source in (ROOT / "apiome-browse" / folder).rglob("*.ts*")]
    # Browse re-exports the request metrics and the browser timings from apiome-ui: their settings are Browse's too.
    sources.append(ROOT / "apiome-ui" / "lib" / "metrics" / "http-metrics.ts")
    sources.append(ROOT / "apiome-ui" / "lib" / "browser-timings" / "report.ts")
    for source in sources:
        if "__tests__" in source.parts:
            continue
        text = source.read_text()
        found.update(re.findall(r"\benv\.([A-Z][A-Z0-9_]*[A-Z0-9])\b", text))
        found.update(re.findall(r"'((?:APIOME|BROWSE|DB)_[A-Z_]+)'", text))
    return found - {"NODE_ENV", "NEXT_RUNTIME", "NEXT_PHASE", "NEXT_PUBLIC"}


class SettingsTests(unittest.TestCase):
    """A setting the code reads is in the runbook, and reaches the container of the Compose profile."""

    #: Fixed when the image is built.
    BUILD_TIME = {"NEXT_PUBLIC_BASE_PATH"}
    #: The parts of DATABASE_URL, which the service sets as a whole.
    DATABASE_PARTS = {"POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_DB"}

    def test_the_source_is_found(self) -> None:
        self.assertLessEqual({"BROWSE_PUBLIC_URL", "BROWSE_SEARCH_PER_MINUTE", "DATABASE_URL"}, settings_browse_reads())

    def test_the_runbook_names_every_setting(self) -> None:
        runbook = (ROOT / "docs" / "runbooks" / "PRODUCTION_DEPLOY.md").read_text()
        section = re.search(r"^### 4\.8 .*?(?=^---$)", runbook, re.S | re.M)[0]
        missing = {name for name in settings_browse_reads() if f"`{name}`" not in section}
        self.assertEqual(missing, set())

    def test_the_compose_service_passes_every_setting(self) -> None:
        compose = (ROOT / "docker-compose.prod.yml").read_text()
        service = re.search(r"^  browse:\n.*?(?=^  \S)", compose, re.S | re.M)[0]
        passed = set(re.findall(r"^      ([A-Z_]+):", service, re.M))
        self.assertEqual(settings_browse_reads() - self.BUILD_TIME - self.DATABASE_PARTS, passed)


if __name__ == "__main__":
    unittest.main()
