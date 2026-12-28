#!/usr/bin/env python3
"""Check a Browse deployment from outside, after a deploy (REL-10, #8098).

    python3 deploy/check_browse.py https://browse.example.com acme-corp/orders-api/1.1.0

The first argument is the address visitors open, base path included. The second names a published,
public version as ``organization/project/version``; choose one whose mock is on, so that Try It is
checked too. It prints one line for each check and exits 0 when none failed, 1 when one did, 2 on a
usage error. It changes nothing. Standard library only.

What each failure means: docs/runbooks/PRODUCTION_DEPLOY.md, section 4.8.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable
from urllib.parse import quote, unquote, urlencode, urlsplit

#: A host no deployment has. Sent as X-Forwarded-Host, it must appear in no answer.
FORGED_HOST = "forged-host.invalid"


class Failed(Exception):
    """A check found something wrong; the message says what."""


class Skipped(Exception):
    """A check could not run on this version; the message says why."""


@dataclass
class Answer:
    """One HTTP answer. ``headers`` finds a name in any case; ``status`` is never a redirect's target."""

    status: int
    headers: dict[str, str]
    body: str


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Hands a redirect back instead of following it."""

    def redirect_request(self, *args, **kwargs) -> None:
        """Follow nothing."""


def send(url: str, headers: dict[str, str] | None = None, body: bytes | None = None, timeout: float = 20) -> Answer:
    """Send one request: a POST when there is a body, otherwise a GET.

    :param url: The absolute address.
    :param headers: Request headers.
    :param body: The request body, or None.
    :param timeout: Seconds to wait for the answer.
    :returns: The answer, whatever its status.
    :raises Failed: When no answer came.
    """
    request = urllib.request.Request(url, data=body, headers={"User-Agent": "apiome-browse-check", **(headers or {})})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout) as response:
            return Answer(response.status, response.headers, response.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as error:
        with error:
            return Answer(error.code, error.headers, error.read().decode("utf-8", "replace"))
    except (OSError, ValueError) as error:
        raise Failed(f"no answer from {url}: {error}") from error


class App:
    """A web app under check: Browse, or the UI (check_ui.py)."""

    def __init__(self, base: str) -> None:
        """
        :param base: The address visitors open, base path included.
        """
        self.base = base.rstrip("/")
        parts = urlsplit(self.base)
        self.origin = f"{parts.scheme}://{parts.netloc}"

    def get(self, path: str, headers: dict[str, str] | None = None) -> str:
        """The body at a path of the app.

        :raises Failed: When the answer is not 200.
        """
        answer = send(self.base + path, headers)
        if answer.status != 200:
            raise Failed(f"{path} answered {answer.status}, not 200")
        return answer.body


class Site(App):
    """The Browse deployment under check."""

    def __init__(self, base: str, version: str) -> None:
        """
        :param base: The address visitors open, base path included.
        :param version: ``organization/project/version``.
        """
        super().__init__(base)
        self.tenant, self.project, self.version = version.split("/")
        self.project_path = f"/tenant/{quote(self.tenant)}/{quote(self.project)}"
        self.version_path = f"{self.project_path}/{quote(self.version)}"

    def page_setting(self, name: str) -> str | None:
        """A value the version page gives to the browser, such as ``restApiBaseUrl``; None when it has none."""
        page = self.get(self.version_path).replace('\\"', '"')
        found = re.search(rf'"{name}":"([^"]*)"', page)
        return found[1] if found else None

    def expect_public_links(self, path: str, links: list[str]) -> None:
        """Every link must start with the public address.

        :raises Failed: When there is no link, or one points elsewhere.
        """
        if not links:
            raise Failed(f"{path} has no links")
        for link in links:
            if not link.startswith(f"{self.base}/"):
                raise Failed(f"{path} links to {link}, not to {self.base}/…: check BROWSE_PUBLIC_URL")


def check_probes(site: Site) -> str:
    """The process is up, and Browse is not refusing pages."""
    site.get("/livez")
    site.get("/readyz")
    return "/livez and /readyz answer 200"


def check_home(site: Site) -> str:
    """The home page, which reads the database."""
    site.get("/")
    return "answers 200"


def check_version(site: Site) -> str:
    """The version page, and the specification a visitor's browser loads from the REST API."""
    rest = site.page_setting("restApiBaseUrl")
    if not rest:
        raise Failed("the page does not name the REST API")
    url = f"{rest.rstrip('/')}/schema/{quote(site.tenant)}/{quote(site.project)}/{quote(site.version)}"
    answer = send(url, {"Origin": site.origin})
    if answer.status != 200:
        raise Failed(f"{url} answered {answer.status}: check NEXT_PUBLIC_REST_API_BASE_URL")
    if answer.headers.get("Access-Control-Allow-Origin") not in (site.origin, "*"):
        raise Failed(f"the REST API does not let {site.origin} read {url}: add it to APIOME_CORS_ALLOWED_ORIGINS")
    return f"loads its specification from {rest}"


def check_search(site: Site) -> str:
    """A search for the project finds it."""
    path = "/search?" + urlencode({"q": site.project})
    if f"{site.project_path}" not in site.get(path):
        raise Failed(f"{path} does not find {site.tenant}/{site.project}")
    return f'"{site.project}" is found'


def check_try_it(site: Site) -> str:
    """The Try It relay reaches the version's mock, the way the page's own panel asks for it."""
    mock, token = site.page_setting("mockBaseUrl"), site.page_setting("relayToken")
    if not mock:
        raise Skipped("this version has no mock; name one whose mock is on")
    envelope = {
        "url": f"{mock}/", "method": "GET", "headers": {}, "body": None, "target": {"kind": "mock"},
        "context": {"tenantSlug": site.tenant, "projectSlug": site.project, "versionSlug": site.version},
    }
    headers = {"Content-Type": "application/json", "Origin": site.origin, "X-Apiome-Try-It-Token": token or ""}
    answer = send(f"{site.base}/api/try-it", headers, json.dumps(envelope).encode())
    if answer.status != 200:
        raise Failed(f"the relay answered {answer.status}: {answer.body[:200]}")
    # The mock's own 404 for "/" is an answer too. ``gateway`` marks a status the relay made up for no answer.
    result = json.loads(answer.body)
    if result.get("gateway"):
        raise Failed(f"the relay cannot reach {mock}: check APIOME_MOCK_PUBLIC_BASE_URL")
    return f"the mock answered through the relay ({result.get('status')})"


def check_feed(site: Site) -> str:
    """The changelog feed's links name the public address."""
    path = f"{site.project_path}/changelog.xml"
    feed = site.get(path, {"X-Forwarded-Host": FORGED_HOST})
    site.expect_public_links(path, re.findall(r"<link>([^<]*)</link>", feed))
    return f"links start with {site.base}/"


def check_llms(site: Site) -> str:
    """The links in ``llms.txt`` name the public address."""
    path = f"/tenant/{quote(site.tenant)}/llms.txt"
    text = site.get(path, {"X-Forwarded-Host": FORGED_HOST})
    site.expect_public_links(path, re.findall(r"\]\(([^)\s]+)\)", text))
    return f"links start with {site.base}/"


def check_portal(site: Site) -> str:
    """Portal posts from the site's own pages are accepted, and from another site refused."""
    path = f"{site.base}/portal/sign-out"
    own = send(path, {"Origin": site.origin}, b"").status
    if own != 303:
        raise Failed(f"a portal post from {site.origin} answered {own}, not 303: check BROWSE_PUBLIC_URL")
    other = send(path, {"Origin": f"https://{FORGED_HOST}"}, b"").status
    if other != 403:
        raise Failed(f"a portal post from another site answered {other}, not 403")
    return "posts are accepted from this site only"


def check_security_txt(app: App) -> str:
    """``security.txt`` answers and names an address (#8110)."""
    path = "/.well-known/security.txt"
    answer = send(app.base + path)
    if answer.status == 404:
        raise Failed(f"{path} answered 404: set APIOME_CONTACT_EMAIL to a plain e-mail address")
    contact = re.search(r"^Contact: mailto:(\S+)$", answer.body, re.M)
    if answer.status != 200 or not contact or not re.search(r"^Expires: \S+$", answer.body, re.M):
        raise Failed(f"{path} answered {answer.status} without a Contact and an Expires line")
    return f"names {contact[1]}"


def check_report_links(site: Site) -> str:
    """The project and version pages have a **Report this API** link that names the page (#8110)."""
    for path in (site.project_path, site.version_path):
        links = [unquote(html.unescape(link)) for link in re.findall(r'href="(mailto:[^"]*)"', site.get(path))]
        if not links:
            raise Failed(f"{path} has no report link: set APIOME_CONTACT_EMAIL to a plain e-mail address")
        if not any(f"Page: {site.base}{path}\r\n" in link for link in links):
            raise Failed(f"the report link of {path} does not name {site.base}{path}: check BROWSE_PUBLIC_URL")
    return "the project and version pages have one"


#: Every check, in the order it runs.
CHECKS: list[tuple[str, Callable[[Site], str]]] = [
    ("Health", check_probes),
    ("Home page", check_home),
    ("Version page", check_version),
    ("Search", check_search),
    ("Try It", check_try_it),
    ("Changelog feed", check_feed),
    ("llms.txt", check_llms),
    ("Portal", check_portal),
    ("security.txt", check_security_txt),
    ("Report link", check_report_links),
]


def run(site: App, checks: list[tuple[str, Callable[..., str]]]) -> bool:
    """Run the checks and print each result.

    :param site: The deployment.
    :param checks: Each check's name, and the function that is given the deployment.
    :returns: True when no check failed.
    """
    passed = True
    for name, check in checks:
        try:
            result, detail = "ok", check(site)
        except Skipped as why:
            result, detail = "skipped", str(why)
        except (Failed, ValueError) as why:
            result, detail, passed = "FAILED", str(why), False
        print(f"{result:<8} {name}: {detail}")
    return passed


def main(argv: list[str] | None = None) -> int:
    """Read the arguments and run the checks.

    :param argv: The arguments, without the program's name; the command line's by default.
    :returns: The exit status.
    """
    parser = argparse.ArgumentParser(description="Check a Browse deployment after a deploy.")
    parser.add_argument("url", help="the address visitors open, e.g. https://browse.example.com")
    parser.add_argument("version", help="a published version: organization/project/version")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"https?://[^/\s?#]+(/[^\s?#]*)?", args.url):
        parser.error(f"not an http(s) address: {args.url}")
    if not re.fullmatch(r"[^/\s]+/[^/\s]+/[^/\s]+", args.version):
        parser.error(f"not organization/project/version: {args.version}")
    return 0 if run(Site(args.url, args.version), CHECKS) else 1


if __name__ == "__main__":
    sys.exit(main())
