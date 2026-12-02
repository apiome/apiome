#!/usr/bin/env python3
"""Seed a workspace with Payments contract data, so every Contracts screen has content.

Drives the real REST API (no SQL), so every verdict, finding, revision and run on screen was computed
by the product. See ``README.md`` beside this file for the cast and what each step creates.

Run against a stack with the dev seed applied (tenant ``acme-corp``, the dev API key)::

    python scripts/demo/contracts-payments/seed.py --rest http://localhost:8000

Safe to run again: projects, versions, the workflow and teams are found before they are made, a
contract file that says what is already stored adds no revision, and a contract is run against a
version only when its latest revision has no run there yet.
"""

from __future__ import annotations

import argparse
import base64
import io
import sys
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import httpx
import yaml

HERE = Path(__file__).resolve().parent
SPECS = HERE / "specs"
CONTRACTS = HERE / "contracts"
DEFAULT_KEY = "sk_devseed00000000000000000000000000000000000000000000000000000000"

#: The project every contract is bound to: 1.0.0 is published, 2.0.0 stays a draft.
PROJECT = {"name": "Payments API", "slug": "payments-api"}
PUBLISHED, DRAFT = "1.0.0", "2.0.0"
#: The project that stores the Arazzo workflow the trace case replays.
FLOWS = {"name": "Payment Flows", "slug": "payment-flows"}

#: Owner teams, by slug.
TEAMS = {
    "payments": {"name": "Payments", "description": "Owns the Payments API."},
    "mobile": {"name": "Mobile", "description": "Owns the mobile apps."},
}

#: Each contract and the verdict it must reach per version: the story the screens tell.
STORY: Dict[str, Dict[str, str]] = {
    "mobile-checkout": {PUBLISHED: "passed", DRAFT: "failed"},
    "merchant-reporting": {PUBLISHED: "passed", DRAFT: "passed"},
    "refund-flow": {PUBLISHED: "passed", DRAFT: "passed"},
}
#: One workspace ignore rule, so the Settings tab lists something. It silences a header no spec declares.
IGNORE_RULE = {
    "code": "request.header.undeclared",
    "operation": "GET /payments",
    "reason": "Added by the gateway.",
}
#: The settings ``PUT …/contracts/settings`` takes (it replaces every one of them).
SETTING_KEYS = (
    "default_profile",
    "default_mode",
    "run_keep_count",
    "run_keep_days",
    "ignore",
    "agent_run_start",
    "gate_policy",
)
#: Contracts created without their last case, so that adding it leaves a revision to compare.
TWO_REVISIONS = ("mobile-checkout",)


class SeedError(RuntimeError):
    """A step could not do what the demo needs."""


class Api:
    """REST calls with the workspace's API key.

    Args:
        rest: REST base URL.
        tenant: Workspace slug.
        key: API key (a workspace admin's, so every step is allowed).
        http: The HTTP client; a new one with a two-minute timeout when left out.
    """

    def __init__(self, rest: str, tenant: str, key: str, http: Optional[httpx.Client] = None) -> None:
        self.rest = rest.rstrip("/")
        self.tenant = tenant
        self.headers = {"X-API-Key": key}
        self.http = http or httpx.Client(timeout=120)

    @property
    def t(self) -> str:
        """``/v1/tenants/{tenant}``."""
        return f"/v1/tenants/{self.tenant}"

    def call(self, method: str, path: str, *, ok: Sequence[int] = (200, 201), **kw: Any) -> httpx.Response:
        """One REST call.

        Args:
            method: HTTP method.
            path: Path under the REST base URL.
            ok: Statuses that are not an error.
            **kw: Passed to ``httpx.Client.request``.

        Returns:
            The response.

        Raises:
            SeedError: The status is not in ``ok``.
        """
        headers = {**self.headers, **kw.pop("headers", {})}
        response = self.http.request(method, f"{self.rest}{path}", headers=headers, **kw)
        if response.status_code not in ok:
            raise SeedError(f"{method} {path} → {response.status_code}: {response.text[:500]}")
        return response

    def json(self, method: str, path: str, **kw: Any) -> Any:
        """The JSON body of one REST call (arguments as :meth:`call`)."""
        return self.call(method, path, **kw).json()

    def find(self, path: str, **kw: Any) -> Optional[Any]:
        """The JSON body of a ``GET``, or ``None`` when there is nothing there (``404``)."""
        response = self.call("GET", path, ok=(200, 404), **kw)
        return response.json() if response.status_code == 200 else None


def say(text: str) -> None:
    """Print one thing a step did."""
    print(f"   · {text}")


def _import(
    api: Api, *, content: bytes, filename: str, kind: str, project: Dict[str, str], version: str, into: Optional[str]
) -> None:
    """Import one document and commit it.

    Args:
        api: The REST client.
        content: The document, or a zip of it and the files it names.
        filename: Its file name, which says how to read it.
        kind: The import source kind (``openapi-3``, ``arazzo``).
        project: The project's ``name`` and ``slug``.
        version: The version label to create.
        into: The id of the existing project to add the version to; ``None`` creates the project.

    Raises:
        SeedError: The import did not complete.
    """
    metadata: Dict[str, Any] = {
        "source_kind": kind,
        "project": {"name": project["name"], "slug": project["slug"]},
        "version": {"version_id": version},
        "options": {},
    }
    if into:
        metadata["existing_project_id"] = into
    body = {
        "metadata": metadata,
        "document_base64": base64.b64encode(content).decode("ascii"),
        "filename": filename,
        "content_type": "application/zip" if filename.endswith(".zip") else "application/yaml",
    }
    job = api.json("POST", f"{api.t}/imports", json=body, ok=(202,))["job_id"]
    final: Dict[str, Any] = {}
    for _ in range(240):
        final = api.json("GET", f"{api.t}/imports/{job}")
        if final["state"] in ("completed", "failed", "pending-approval", "canceled", "rolled-back"):
            break
        time.sleep(0.5)
    if final.get("state") != "completed":
        raise SeedError(f"import of {filename} ended {final.get('state')}: {final.get('events')}")
    api.call("POST", f"{api.t}/imports/{job}/commit", ok=(200, 409))
    say(f"imported {filename} as {project['slug']} {version}")


def _project(api: Api, slug: str) -> Optional[Dict[str, Any]]:
    """The project with this slug, if there is one."""
    return api.find(f"/v1/projects/{api.tenant}/by-slug/{slug}")


def _version(api: Api, project_id: str, label: str) -> Optional[Dict[str, Any]]:
    """The project's version with this label, if there is one."""
    return api.find(f"/v1/versions/{api.tenant}/{project_id}/by-version/{label}")


def step_versions(api: Api) -> None:
    """Payments API with a published 1.0.0 and a draft 2.0.0 that changes what the mobile app relies on."""
    for label in (PUBLISHED, DRAFT):
        project = _project(api, PROJECT["slug"])
        if project is None or _version(api, project["id"], label) is None:
            document = SPECS / f"payments-{label}.openapi.yaml"
            _import(
                api,
                content=document.read_bytes(),
                filename=document.name,
                kind="openapi-3",
                project=PROJECT,
                version=label,
                into=project["id"] if project else None,
            )
        else:
            say(f"{PROJECT['slug']} {label} already exists")
    project = _project(api, PROJECT["slug"])
    assert project is not None
    published = _version(api, project["id"], PUBLISHED)
    if published is None:
        raise SeedError(f"{PROJECT['slug']} has no version {PUBLISHED}")
    if not published.get("published"):
        api.call(
            "POST",
            f"/v1/versions/{api.tenant}/{project['id']}/{published['id']}/publish",
            json={
                "visibility": "public",
                "short_message": f"{PROJECT['name']} {PUBLISHED}",
                "changelog": "Published for the Contracts demo.",
            },
        )
        say(f"published {PROJECT['slug']} {PUBLISHED} (public); {DRAFT} stays a draft")


def _workflow_zip() -> bytes:
    """The Arazzo file and the API description its ``sourceDescriptions`` names, as one upload."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(SPECS / "payment-flows.arazzo.yaml", "payment-flows.arazzo.yaml")
        archive.write(SPECS / f"payments-{PUBLISHED}.openapi.yaml", "payments.openapi.yaml")
    return buffer.getvalue()


def step_workflow(api: Api) -> None:
    """Payment Flows: the Arazzo workflow the trace case and the Workflows tab check against.

    The project is created first and the workflow imported into it. An Arazzo file imported as a new
    project becomes a catalog item, which the Workflows tab does not list.
    """
    project = _project(api, FLOWS["slug"])
    if project is None:
        api.call("POST", f"/v1/projects/{api.tenant}", json=FLOWS)
        say(f"created project {FLOWS['slug']}")
        project = _project(api, FLOWS["slug"])
        assert project is not None
    if _version(api, project["id"], PUBLISHED) is not None:
        say(f"{FLOWS['slug']} {PUBLISHED} already exists")
        return
    _import(
        api,
        content=_workflow_zip(),
        filename="payment-flows.zip",
        kind="arazzo",
        project=FLOWS,
        version=PUBLISHED,
        into=project["id"],
    )


def step_teams(api: Api) -> None:
    """The two teams the contracts are owned by."""
    for slug, team in TEAMS.items():
        response = api.call("POST", f"{api.t}/teams", json={"slug": slug, **team}, ok=(201, 409))
        say(f"team {team['name']}" + (" already exists" if response.status_code == 409 else ""))


def step_settings(api: Api) -> None:
    """Add the demo's ignore rule to the workspace settings, leaving every other setting as it is."""
    url = f"{api.t}/contracts/settings"
    current = api.json("GET", url)
    rules = current["ignore"]
    if any(rule.get("code") == IGNORE_RULE["code"] for rule in rules):
        say(f"ignore rule for {IGNORE_RULE['code']} already exists")
        return
    body = {key: current[key] for key in SETTING_KEYS}
    body["ignore"] = [*rules, IGNORE_RULE]
    api.call("PUT", url, json=body)
    say(f"ignore rule for {IGNORE_RULE['code']} on {IGNORE_RULE['operation']}")


def step_contracts(api: Api) -> None:
    """Save the three contract files beside this script."""
    for slug in STORY:
        path = CONTRACTS / f"{slug}.contract.yaml"
        text = path.read_text(encoding="utf-8")
        url = f"{api.t}/contracts/{slug}"
        file_headers = {"Content-Type": "application/yaml"}
        if api.find(url) is None:
            plan = api.json(
                "PUT", f"{url}/file", params={"dry_run": "true"}, content=text.encode(), headers=file_headers
            )
            # The plan's body holds the settings; the cases are the file's own.
            cases = yaml.safe_load(text)["cases"]
            if slug in TWO_REVISIONS:
                cases = cases[:-1]
            api.call("POST", f"{api.t}/contracts", json={**plan["create"], "cases": cases}, ok=(201,))
            say(f"created contract {slug}")
        written = api.json("PUT", f"{url}/file", content=text.encode(), headers=file_headers)
        say(f"{slug}: {'new revision' if written.get('revision_created') else 'unchanged'}")


def _finished_run(api: Api, slug: str, number: int) -> Dict[str, Any]:
    """Wait for a run to end.

    Args:
        api: The REST client.
        slug: The contract.
        number: The run number.

    Returns:
        The finished run.

    Raises:
        SeedError: It is still running after two minutes.
    """
    for _ in range(240):
        run = api.json("GET", f"{api.t}/contracts/{slug}/runs/{number}")["run"]
        if run["state"] not in ("queued", "running"):
            return run
        time.sleep(0.5)
    raise SeedError(f"run {number} of {slug} did not finish")


def step_runs(api: Api) -> None:
    """Run each contract against 1.0.0, then against the 2.0.0 draft, once per contract revision."""
    wrong: List[str] = []
    for slug, expected in STORY.items():
        contract = api.json("GET", f"{api.t}/contracts/{slug}")
        revision = contract["revision"]["number"]
        for label, verdict in expected.items():
            listed = api.json("GET", f"{api.t}/contracts/{slug}/runs", params={"version": label, "limit": 1})
            run = listed["items"][0] if listed["items"] else None
            if run is None or run["revision_number"] != revision:
                started = api.json("POST", f"{api.t}/contracts/{slug}/runs", json={"version": label}, ok=(201, 202))
                run = _finished_run(api, slug, started["number"])
                say(f"{slug} run {run['number']} against {label}: {run['verdict']}")
            else:
                say(f"{slug} already run against {label} (run {run['number']}: {run['verdict']})")
            if run["verdict"] != verdict:
                wrong.append(f"{slug} against {label} is {run['verdict']}, expected {verdict}")
    if wrong:
        raise SeedError("; ".join(wrong))


STEPS = {
    "versions": step_versions,
    "workflow": step_workflow,
    "teams": step_teams,
    "settings": step_settings,
    "contracts": step_contracts,
    "runs": step_runs,
}


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run every step in order.

    Args:
        argv: Command-line arguments (``sys.argv`` when ``None``).

    Returns:
        ``0`` when every step did its work, ``1`` otherwise.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--rest", default="http://localhost:8000", help="REST base URL")
    parser.add_argument("--tenant", default="acme-corp", help="workspace slug")
    parser.add_argument("--api-key", default=DEFAULT_KEY, help="a workspace admin's API key (default: the dev seed key)")
    args = parser.parse_args(argv)

    api = Api(args.rest, args.tenant, args.api_key)
    for name, step in STEPS.items():
        print(f"\n▸ {name}")
        try:
            step(api)
        except (SeedError, httpx.HTTPError, yaml.YAMLError) as exc:
            print(f"   ✗ {exc}", file=sys.stderr)
            return 1
    print(f"\nDone. Open /ade/dashboard/contracts in workspace {args.tenant}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
