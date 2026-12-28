#!/usr/bin/env python3
"""Check the web app from outside, after a deploy: what a visitor needs to find there (REL-20, #8110).

    python3 deploy/check_ui.py https://app.example.com

The argument is the address people sign in at. It checks that the sign-in page links to the terms of service
and the privacy policy, and that ``security.txt`` names an address. It prints one line for each check and exits
0 when none failed, 1 when one did, 2 on a usage error. It changes nothing. Standard library only.

What each failure means: docs/runbooks/PRODUCTION_DEPLOY.md, section 3.4.
"""

from __future__ import annotations

import argparse
import re
import sys
from typing import Callable

from check_browse import App, Failed, check_security_txt, run


def check_legal_links(app: App) -> str:
    """The sign-in page links to both legal pages, at https addresses."""
    page = app.get("/login")
    for text, setting in (("Terms of Service", "APIOME_TERMS_URL"), ("Privacy Policy", "APIOME_PRIVACY_URL")):
        if not re.search(rf'<a [^>]*href="https://[^"]+"[^>]*>\s*{text}\s*</a>', page):
            raise Failed(f"/login has no link to the {text}: set {setting} to its https address")
    return "/login links to the terms and the privacy policy"


#: Every check, in the order it runs.
CHECKS: list[tuple[str, Callable[[App], str]]] = [
    ("Legal links", check_legal_links),
    ("security.txt", check_security_txt),
]


def main(argv: list[str] | None = None) -> int:
    """Read the argument and run the checks.

    :param argv: The arguments, without the program's name; the command line's by default.
    :returns: The exit status.
    """
    parser = argparse.ArgumentParser(description="Check the web app after a deploy.")
    parser.add_argument("url", help="the address people sign in at, e.g. https://app.example.com")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"https?://[^/\s?#]+/?", args.url):
        parser.error(f"not an http(s) address without a path: {args.url}")
    return 0 if run(App(args.url), CHECKS) else 1


if __name__ == "__main__":
    sys.exit(main())
