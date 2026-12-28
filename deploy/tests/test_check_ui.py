"""The check that runs after a deploy of the web app (REL-20, #8110).

    python3 -m unittest deploy/tests/test_check_ui.py

A stub plays the web app. Standard library only.
"""

from __future__ import annotations

import contextlib
import http.server
import io
import re
import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deploy"))

import check_ui  # noqa: E402  (the script imports its neighbour, as when it is run)

TERMS = '<a href="https://example.com/terms" class="auth-link">Terms of Service</a>'
PRIVACY = '<a href="https://example.com/privacy" class="auth-link">Privacy Policy</a>'
SECURITY_TXT = "Contact: mailto:security@example.com\nExpires: 2027-06-01T00:00:00.000Z\n"


class WebApp(http.server.BaseHTTPRequestHandler):
    """Answers with ``server.pages``: path to (status, body)."""

    def log_message(self, *args) -> None:
        """Keep the test output quiet."""

    def do_GET(self) -> None:
        """Send the page, or 404."""
        status, text = self.server.pages.get(self.path, (404, ""))
        self.send_response(status)
        self.end_headers()
        self.wfile.write(text.encode())


class CheckTests(unittest.TestCase):
    """What the check says about a complete deployment, and about each thing missing."""

    def setUp(self) -> None:
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), WebApp)
        self.server.pages = {
            "/login": (200, f"<p>By signing in, you agree to our {TERMS} and {PRIVACY}</p>"),
            "/.well-known/security.txt": (200, SECURITY_TXT),
        }
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def check(self) -> tuple[int, str]:
        """Run the check on the stub; its exit status and output."""
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = check_ui.main([f"http://127.0.0.1:{self.server.server_port}/"])
        return status, output.getvalue()

    def assert_fails(self, name: str, says: str) -> None:
        """Only the named check fails, and its line holds the text."""
        status, output = self.check()
        failed = [line for line in output.splitlines() if line.startswith("FAILED")]
        self.assertEqual((status, len(failed)), (1, 1), output)
        self.assertIn(f" {name}: ", failed[0])
        self.assertIn(says, failed[0])

    def test_a_complete_deployment_passes(self) -> None:
        status, output = self.check()
        self.assertEqual(status, 0, output)
        self.assertIn("names security@example.com", output)

    def test_a_missing_terms_link_fails(self) -> None:
        self.server.pages["/login"] = (200, PRIVACY)
        self.assert_fails("Legal links", "APIOME_TERMS_URL")

    def test_a_missing_privacy_link_fails(self) -> None:
        self.server.pages["/login"] = (200, TERMS)
        self.assert_fails("Legal links", "APIOME_PRIVACY_URL")

    def test_a_legal_link_without_https_fails(self) -> None:
        self.server.pages["/login"] = (200, TERMS.replace("https:", "http:") + PRIVACY)
        self.assert_fails("Legal links", "APIOME_TERMS_URL")

    def test_a_sign_in_page_that_does_not_answer_fails(self) -> None:
        self.server.pages["/login"] = (503, "")
        self.assert_fails("Legal links", "/login answered 503")

    def test_a_missing_contact_address_fails(self) -> None:
        del self.server.pages["/.well-known/security.txt"]
        self.assert_fails("security.txt", "APIOME_CONTACT_EMAIL")

    def test_a_wrong_argument_is_a_usage_error(self) -> None:
        with self.assertRaises(SystemExit) as stopped, contextlib.redirect_stderr(io.StringIO()):
            check_ui.main(["app.example.com"])
        self.assertEqual(stopped.exception.code, 2)


class RunbookTests(unittest.TestCase):
    """The runbook sets what the check looks for, and runs it."""

    def test_the_runbook_sets_the_addresses_and_runs_the_check(self) -> None:
        runbook = (ROOT / "docs" / "runbooks" / "PRODUCTION_DEPLOY.md").read_text()
        setup = re.search(r"^### 3\.4 .*?(?=^---$)", runbook, re.S | re.M)[0]
        for name in ("APIOME_TERMS_URL", "APIOME_PRIVACY_URL", "APIOME_CONTACT_EMAIL"):
            self.assertIn(f"{name}=", setup)
        verify = re.search(r"^### 4\.7 .*?(?=^### )", runbook, re.S | re.M)[0]
        self.assertIn("python3 deploy/check_ui.py https://", verify)


if __name__ == "__main__":
    unittest.main()
