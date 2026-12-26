#!/usr/bin/env python3
"""Seed a workspace with Pet Store contract data for a Pacts demo.

Drives the real REST API and hosted mock (no SQL), so every screen shows states the product itself
computed: verdicts, comparisons, generated pacts, held pacts, can-i-deploy answers. See
``README.md`` beside this file for what each step creates and ``VIDEO_SCRIPTS.md`` for the demo.

Run against a stack with the dev seed applied (tenant ``acme-corp``, the dev API key)::

    python scripts/demo/pacts-petstore/seed.py \\
        --rest http://localhost:8000 --mock http://localhost:8775

Re-runnable: what exists is left alone (pacts are republished with identical content, which the
broker treats as a no-op). Two things accumulate on purpose — verification results and capture
sessions — because the health trends and the "past traffic" source read history; pass
``--fresh-captures`` to restart the recorded sessions.

Steps (each prints what it did; ``--only`` runs a subset, e.g. ``--only mock,captures``):

  provider     import the Pet Store OpenAPI (UI example) and Pet Store Events AsyncAPI, publish them
  mock         turn the hosted mocks on and add scenarios (not-found, empty, adopted)
  people       teams, pacticipants bound to the projects, owners and labels
  environments test, staging, production
  contracts    the provider contract (OpenAPI + self-verification evidence) and the AsyncAPI one
  pacts        every consumer version's pacts (branches, tags, build URLs)
  verify       provider branches, hand-reported results, and a hosted verification against the mock
  deploy       deployments and a release, then can-i-deploy questions
  webhooks     a CI secret, an HTTP webhook, a GitHub Actions webhook (disabled), a test run
  captures     consumer-tagged mock traffic, a field-usage report, generated pacts
  recording    the CI recording policy, a published recording and a held (looser) one
  stub         a pact stub that serves the published pacts
  setup        marks the guided set-up's pipeline and gate sections done
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence
from urllib.parse import quote

import httpx

import demo_pacts as cast

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
OPENAPI = REPO / "apiome-ui" / "examples" / "openapi" / "30-openapi-3.0-petstore.yaml"
ASYNCAPI = HERE / "pet-events.asyncapi.yaml"

PROJECT = {"name": "Pet Store API", "slug": "petstore-api", "version": "1.0.0"}
EVENTS_PROJECT = {"name": "Pet Store Events", "slug": "pet-events", "version": "1.0.0"}
DEFAULT_KEY = "sk_devseed00000000000000000000000000000000000000000000000000000000"

STEPS = (
    "provider",
    "mock",
    "people",
    "environments",
    "contracts",
    "pacts",
    "verify",
    "deploy",
    "webhooks",
    "captures",
    "recording",
    "stub",
    "setup",
)


class SeedError(RuntimeError):
    """A step could not do what the demo needs."""


# =================================================================================================
# HTTP glue
# =================================================================================================


class Api:
    """REST and mock calls with the workspace's API key.

    Args:
        rest: REST base URL.
        mock: Hosted mock base URL.
        tenant: Workspace slug.
        key: API key (a workspace admin's, so every step is allowed).
    """

    def __init__(self, rest: str, mock: str, tenant: str, key: str) -> None:
        self.rest = rest.rstrip("/")
        self.mock = mock.rstrip("/")
        self.tenant = tenant
        self.headers = {"X-API-Key": key}
        self.http = httpx.Client(timeout=120)
        self.warnings: List[str] = []

    @property
    def t(self) -> str:
        """``/v1/tenants/{tenant}``."""
        return f"/v1/tenants/{self.tenant}"

    @property
    def broker(self) -> str:
        """The Pact Broker base path."""
        return f"{self.t}/pact-broker"

    def call(self, method: str, path: str, *, ok: Sequence[int] = (200, 201), **kw: Any) -> httpx.Response:
        """One REST call; raises :class:`SeedError` for a status outside ``ok``."""
        url = path if path.startswith("http") else f"{self.rest}{path}"
        response = self.http.request(method, url, headers={**self.headers, **kw.pop("headers", {})}, **kw)
        if response.status_code not in ok:
            raise SeedError(f"{method} {path} → {response.status_code}: {response.text[:500]}")
        return response

    def json(self, method: str, path: str, **kw: Any) -> Any:
        """One REST call's JSON body."""
        response = self.call(method, path, **kw)
        return response.json() if response.content else {}

    def warn(self, text: str) -> None:
        """Note something the demo will lack, and carry on."""
        self.warnings.append(text)
        print(f"   ! {text}")


def say(text: str) -> None:
    print(f"   · {text}")


def b64(data: bytes | str) -> str:
    return base64.b64encode(data.encode() if isinstance(data, str) else data).decode("ascii")


def enc(value: str) -> str:
    """A path segment."""
    return quote(value, safe="")


# =================================================================================================
# Steps
# =================================================================================================


def _project(api: Api, slug: str) -> Optional[Dict[str, Any]]:
    response = api.call("GET", f"/v1/projects/{api.tenant}/by-slug/{slug}", ok=(200, 404))
    return response.json() if response.status_code == 200 else None


def _version(api: Api, project_id: str, label: str) -> Optional[Dict[str, Any]]:
    response = api.call("GET", f"/v1/versions/{api.tenant}/{project_id}/by-version/{label}", ok=(200, 404))
    return response.json() if response.status_code == 200 else None


def _import(api: Api, document: Path, kind: str, project: Dict[str, str]) -> Dict[str, str]:
    """Import one document as a new project (or find it), describe its classes, publish it."""
    found = _project(api, project["slug"])
    if found is None:
        body = {
            "metadata": {
                "source_kind": kind,
                "project": {"name": project["name"], "slug": project["slug"]},
                "version": {"version_id": project["version"]},
                "options": {},
            },
            "document_base64": b64(document.read_bytes()),
            "filename": document.name,
            "content_type": "application/yaml",
        }
        job = api.json("POST", f"{api.t}/imports", json=body, ok=(202,))["job_id"]
        state, final = "queued", {}
        for _ in range(240):
            final = api.json("GET", f"{api.t}/imports/{job}")
            state = final["state"]
            if state in ("completed", "failed", "pending-approval", "canceled", "rolled-back"):
                break
            time.sleep(0.5)
        if state != "completed":
            raise SeedError(f"import of {document.name} ended {state}: {final.get('events')}")
        api.call("POST", f"{api.t}/imports/{job}/commit", ok=(200, 409))
        found = _project(api, project["slug"])
        say(f"imported {document.name} as {project['slug']}")
    else:
        say(f"{project['slug']} already exists")
    assert found is not None
    version = _version(api, found["id"], project["version"])
    if version is None:
        raise SeedError(f"{project['slug']} has no version {project['version']}")
    if not version.get("published"):
        for cls in api.json("GET", f"/v1/classes/{api.tenant}", params={"version_id": version["id"]}):
            if not cls.get("description"):
                api.call("PUT", f"/v1/classes/{api.tenant}/{cls['id']}", json={"description": f"A {cls['name']}."})
        published = api.call(
            "POST",
            f"/v1/versions/{api.tenant}/{found['id']}/{version['id']}/publish",
            json={"visibility": "public", "short_message": f"{project['name']} {project['version']}",
                  "changelog": "Published for the Pacts demo."},
            ok=(200, 409),
        )
        if published.status_code == 409:
            # A non-OpenAPI import (AsyncAPI) is a catalog item: it is not a publish candidate. Message
            # pacts and its provider contract do not need it published; its mock runs as a private draft.
            say(f"{project['slug']} is a catalog item, so it stays a draft")
            return {"project_id": found["id"], "version_record_id": version["id"], "slug": project["slug"],
                    "published": False}
        say(f"published {project['slug']} {project['version']} (public)")
    return {"project_id": found["id"], "version_record_id": version["id"], "slug": project["slug"],
            "published": True}


def step_provider(api: Api, ctx: Dict[str, Any], *, skip_events: bool = False) -> None:
    ctx["api_project"] = _import(api, OPENAPI, "openapi-3", PROJECT)
    if skip_events:
        say("Pet Store Events project not imported (--skip-events-import); its pacts and contract still are")
        ctx["events_project"] = None
        return
    ctx["events_project"] = _import(api, ASYNCAPI, "asyncapi", EVENTS_PROJECT)


def _ensure_projects(api: Api, ctx: Dict[str, Any]) -> None:
    """Find the two projects when ``provider`` did not run in this invocation."""
    for key, project in (("api_project", PROJECT), ("events_project", EVENTS_PROJECT)):
        if key in ctx:
            continue
        found = _project(api, project["slug"])
        if found is None and key == "events_project":
            ctx[key] = None  # optional: only the events mock needs it
            continue
        if found is None:
            raise SeedError(f"run the 'provider' step first: {project['slug']} does not exist")
        version = _version(api, found["id"], project["version"])
        ctx[key] = {"project_id": found["id"], "version_record_id": version["id"], "slug": project["slug"]}


STORE_DATA = "store-data"

#: Mock scenarios on the Pet Store API mock: each becomes a provider state in generated pacts.
SCENARIOS = {
    "not-found": {
        "description": "The pet asked for does not exist.",
        "operations": {
            "GET /pets/{petId}": {
                "responses": [
                    {"status": 404, "headers": {}, "body": {"code": "not_found", "message": "No such pet"},
                     "mediaType": "application/json"}
                ]
            }
        },
    },
    "empty-store": {
        "description": "No pets in the store yet.",
        "operations": {
            "GET /pets": {"responses": [{"status": 200, "headers": {}, "body": [], "mediaType": "application/json"}]}
        },
    },
    # Active only while Apiome verifies against the mock: it behaves like a provider with real data,
    # where pet 999 does not exist. Every other request is answered from the spec.
    STORE_DATA: {
        "description": "The store's own data: pets 42 and 999 do not exist.",
        "operations": {
            "GET /pets/{petId}": {
                "rules": [
                    {"when": {"path": {"petId": {"equals": missing}}},
                     "responses": [{"status": 404, "headers": {},
                                    "body": {"code": "not_found", "message": f"No pet {missing}"},
                                    "mediaType": "application/json"}]}
                    for missing in ("42", "999")
                ]
            }
        },
    },
}


def step_mock(api: Api, ctx: Dict[str, Any]) -> None:
    _ensure_projects(api, ctx)
    for key in ("api_project", "events_project"):
        project = ctx[key]
        if project is None:
            continue
        toggled = api.call(
            "PUT",
            f"/v1/versions/{api.tenant}/{project['project_id']}/{project['version_record_id']}/mock",
            json={"enabled": True},
            ok=(200, 409, 422),
        )
        if toggled.status_code != 200:
            api.warn(f"mock not turned on for {project['slug']}: {toggled.text[:160]}")
            continue
        body = toggled.json()
        say(f"mock on for {project['slug']}: {body.get('mockBaseUrl') or body.get('mock_base_url') or '(private draft)'}")
    _set_scenarios(api, ctx, active=None)
    say(f"scenarios on the Pet Store API mock: {', '.join(SCENARIOS)}")


def _set_scenarios(api: Api, ctx: Dict[str, Any], *, active: Optional[str]) -> None:
    """Save the Pet Store mock's scenarios with ``active`` as the active one, and wait until it serves."""
    project = ctx["api_project"]
    api.call(
        "PUT",
        f"/v1/versions/{api.tenant}/{project['project_id']}/{project['version_record_id']}/mock/scenarios",
        json={"scenarios": SCENARIOS, "activeScenario": active, "chaos": None},
    )
    want = 404 if active == STORE_DATA else None
    for _ in range(30):  # the mock reloads the version on its change notification
        status = api.http.get(f"{_mock_base(api, ctx)}/pets/999").status_code
        if (want is None and status != 404) or status == want:
            return
        time.sleep(1)
    api.warn(f"the mock did not pick up the active scenario {active!r} in 30 s")


def step_people(api: Api, ctx: Dict[str, Any]) -> None:
    _ensure_projects(api, ctx)
    for slug, team in cast.TEAMS.items():
        response = api.call("POST", f"{api.t}/teams", json={"slug": slug, **team}, ok=(201, 409, 403))
        if response.status_code == 403:
            api.warn("the key may not create teams; pacticipants will have no owner")
            break
        say(f"team {team['name']}" + (" (exists)" if response.status_code == 409 else ""))
    bound = {cast.PROVIDER: ctx["api_project"]["slug"]}
    if ctx.get("events_project"):
        bound[cast.EVENTS_PROVIDER] = ctx["events_project"]["slug"]
    for name, info in cast.PACTICIPANTS.items():
        body = {
            "name": name,
            "display_name": info["display_name"],
            "repository_url": info["repository_url"],
            "main_branch": "main",
        }
        if name in bound:
            body["project"] = bound[name]
        existing = api.call("GET", f"{api.t}/pacticipants/{enc(name)}", ok=(200, 404))
        if existing.status_code == 404:
            record = api.json("POST", f"{api.t}/pacticipants", json=body, ok=(201,))
        else:
            record = api.json("PATCH", f"{api.t}/pacticipants/{enc(name)}", json={k: v for k, v in body.items() if k != "name"})
        for label in info["labels"]:
            api.call("PUT", f"{api.t}/pacticipants/{enc(name)}/labels/{enc(label)}")
        owner = api.call("PUT", f"{api.t}/owners/pacticipant/{record['id']}", json={"team": info["team"]}, ok=(200, 201, 404, 422))
        note = "" if owner.status_code in (200, 201) else " (no owner: team missing)"
        say(f"pacticipant {name} · labels {', '.join(info['labels'])} · owner {info['team']}{note}")


def _environments(api: Api) -> Dict[str, str]:
    listed = api.json("GET", f"{api.broker}/environments")
    return {row["name"]: row["uuid"] for row in (listed.get("_embedded") or {}).get("environments", [])}


def step_environments(api: Api, ctx: Dict[str, Any]) -> None:
    existing = _environments(api)
    for name, (display, production, required) in cast.ENVIRONMENTS.items():
        if name in existing:
            say(f"environment {name} exists")
            continue
        api.call(
            "POST",
            f"{api.broker}/environments",
            json={"name": name, "displayName": display, "production": production, "contractRequired": required,
                  "contacts": [{"name": "Pets on-call", "details": {"email": "oncall@acme.test"}}]},
            ok=(201,),
        )
        say(f"environment {name} created")
    ctx["environments"] = _environments(api)


def step_contracts(api: Api, ctx: Dict[str, Any]) -> None:
    version, branch, build = cast.PROVIDER_VERSIONS[-1]
    response = api.call(
        "PUT",
        f"{api.broker}/contracts/provider/{enc(cast.PROVIDER)}/version/{enc(version)}",
        json={
            "content": b64(OPENAPI.read_bytes()),
            "contractType": "oas",
            "contentType": "application/yaml",
            "branch": branch,
            "tags": [branch],
            "buildUrl": build,
            "verificationResults": {
                "success": True,
                "content": b64(cast.SELF_VERIFICATION_JUNIT),
                "contentType": "application/xml",
                "verifier": "schemathesis",
                "verifierVersion": "3.30.0",
            },
        },
        ok=(200, 201, 409),
    )
    say(f"provider contract (OpenAPI) for {cast.PROVIDER} {version}: HTTP {response.status_code}")
    events = api.call(
        "PUT",
        f"{api.broker}/contracts/provider/{enc(cast.EVENTS_PROVIDER)}/version/1.0.0",
        json={
            "content": b64(ASYNCAPI.read_bytes()),
            "contractType": "asyncapi",
            "contentType": "application/yaml",
            "branch": "main",
            "tags": ["main"],
            "buildUrl": "https://ci.acme.test/pet-store-api/311",
        },
        ok=(200, 201, 409, 422),
    )
    if events.status_code == 422:
        api.warn(f"AsyncAPI provider contract refused: {events.text[:200]}")
    else:
        say(f"provider contract (AsyncAPI) for {cast.EVENTS_PROVIDER} 1.0.0: HTTP {events.status_code}")


def step_pacts(api: Api, ctx: Dict[str, Any]) -> None:
    shas: Dict[tuple, str] = {}
    for row in cast.consumer_pacts():
        body = {
            "pacticipantName": row["consumer"],
            "pacticipantVersionNumber": row["version"],
            "branch": row["branch"],
            "tags": row["tags"],
            "buildUrl": row["build"],
            "contracts": [
                {
                    "consumerName": row["consumer"],
                    "providerName": document["provider"]["name"],
                    "specification": "pact",
                    "contentType": "application/json",
                    "content": b64(json.dumps(document)),
                }
                for document in row["pacts"]
            ],
        }
        response = api.call("POST", f"{api.broker}/contracts/publish", json=body, ok=(200, 409))
        if response.status_code == 409:
            api.warn(f"{row['consumer']} {row['version']} was published earlier with other content; kept as is")
            continue
        for link in (response.json().get("_links") or {}).get("pb:contracts", []):
            shas[(row["consumer"], row["version"], link.get("name") or "")] = link.get("pactVersionSha")
        providers = ", ".join(document["provider"]["name"] for document in row["pacts"])
        say(f"{row['consumer']} {row['version']} ({row['branch']}) → {providers}")
    ctx["pact_shas"] = shas


def _verification_url(api: Api, provider: str, consumer: str, version: str) -> str:
    path = f"{api.broker}/pacts/provider/{enc(provider)}/consumer/{enc(consumer)}/version/{enc(version)}"
    links = api.json("GET", path).get("_links") or {}
    href = (links.get("pb:publish-verification-results") or {}).get("href")
    if not href:
        raise SeedError(f"no verification link for {consumer} {version} → {provider}")
    return href


def step_verify(api: Api, ctx: Dict[str, Any]) -> None:
    for version, branch, _build in cast.PROVIDER_VERSIONS:
        api.call("PUT", f"{api.broker}/pacticipants/{enc(cast.PROVIDER)}/branches/{branch}/versions/{enc(version)}")
    for consumer, consumer_version, provider_version, success, failing in cast.VERIFICATIONS:
        href = _verification_url(api, cast.PROVIDER, consumer, consumer_version)
        pact_doc = api.json(
            "GET",
            f"{api.broker}/pacts/provider/{enc(cast.PROVIDER)}/consumer/{enc(consumer)}/version/{enc(consumer_version)}",
        )
        results = [
            {
                "interactionDescription": item.get("description"),
                "success": item.get("description") != failing,
                **(
                    {"mismatches": [{"attribute": "body", "description": "Expected a microchipId but the response has none",
                                     "identifier": "$.microchipId"}]}
                    if item.get("description") == failing
                    else {}
                ),
            }
            for item in pact_doc.get("interactions", [])
        ]
        build = dict((v, b) for v, _br, b in cast.PROVIDER_VERSIONS)[provider_version]
        api.call(
            "POST",
            href,
            json={
                "success": success,
                "providerApplicationVersion": provider_version,
                "buildUrl": build,
                "testResults": results,
                "verifiedBy": {"implementation": "pact-js", "version": "12.1.0",
                               "clientLanguage": {"name": "node", "version": "20", "testFramework": "jest"}},
            },
            ok=(201,),
        )
        say(f"{'passed' if success else 'FAILED'}: {consumer} {consumer_version} against {cast.PROVIDER} {provider_version}")
    _hosted_verification(api, ctx)


#: Provider states the Pet Store pacts name. The target already holds the data (the mock answers
#: from the spec, with the store-data scenario for pet 999), so each set-up sends no requests.
PROVIDER_STATES = {
    "pets exist": "The store has at least one pet.",
    "pet 1 exists": "Pet 1 is in the store.",
    "pet 999 does not exist": "No pet has id 999.",
}


def _hosted_verification(api: Api, ctx: Dict[str, Any]) -> None:
    """Register the Pet Store mock as a verification target and let Apiome verify the main pacts."""
    _ensure_projects(api, ctx)
    for name, description in PROVIDER_STATES.items():
        api.call(
            "POST",
            f"{api.t}/pact-verifier/providers/{enc(cast.PROVIDER)}/provider-states",
            json={"name": name, "description": description, "setup": {"kind": "fixture", "requests": []}},
            ok=(201, 409),
        )
    say(f"provider states registered: {', '.join(PROVIDER_STATES)}")
    base = f"{api.mock}/{api.tenant}/{ctx['api_project']['slug']}/{PROJECT['version']}"
    target = api.call(
        "POST",
        f"{api.t}/verification-targets",
        json={
            "slug": "pet-store-staging",
            "name": "Pet Store staging (the hosted mock)",
            "environment": "staging",
            "base_url": base,
            "protocol": "http",
            "network_class": "private",
            "approval_reason": "Pacts demo: the hosted mock stands in for the staging provider",
            "auth": {"kind": "none"},
            # The target is the mock, so writes are harmless: let POST interactions be replayed too.
            "policy": {"allow_mutating_methods": True},
            "enabled": True,
        },
        ok=(201, 409, 403, 422),
    )
    if target.status_code in (403, 422):
        api.warn(f"verification target not registered ({target.status_code}): {target.text[:200]}")
        return
    if target.status_code == 409:
        api.call("PATCH", f"{api.t}/verification-targets/pet-store-staging",
                 json={"policy": {"allow_mutating_methods": True}}, ok=(200, 422))
    _set_scenarios(api, ctx, active=STORE_DATA)
    try:
        run = _verify_run(api)
    finally:
        _set_scenarios(api, ctx, active=None)
    if run.status_code != 200 and run.status_code != 201:
        api.warn(f"hosted verification did not run ({run.status_code}): {run.text[:200]}")
        return
    answer = run.json()
    pacts = answer.get("pacts", [])
    passed = sum(1 for p in pacts if p.get("outcome") == "passed")
    say(
        f"hosted verification of {cast.PROVIDER} 1.2.0-rc.1 against the mock: {answer.get('outcome')} · "
        f"{passed}/{len(pacts)} pacts passed, {len(answer.get('skipped', []))} skipped"
    )
    for row in pacts:
        say(f"  {row.get('consumer_name')} {row.get('consumer_version')}: {row.get('outcome')}")


def _verify_run(api: Api) -> httpx.Response:
    """One hosted verification of the main-branch and deployed pacts, results published."""
    return api.call(
        "POST",
        f"{api.t}/pact-verifier/pacts/provider/{enc(cast.PROVIDER)}/verify",
        json={
            "target_ref": "pet-store-staging",
            "provider_version": "1.2.0-rc.1+e6f7a8b",
            "provider_branch": "release/1.2",
            "build_url": "https://ci.acme.test/pet-store-api/322",
            "selection": {"consumerVersionSelectors": [{"mainBranch": True}, {"deployedOrReleased": True}]},
            "verification": {"allow_mutating": True, "replay_without_state_setup": True,
                             "provider_states_setup_url": None, "fixtures": []},
            "publish": True,
            "skip_already_verified": False,
        },
        ok=(200, 201, 403, 422, 429),
    )


def step_deploy(api: Api, ctx: Dict[str, Any]) -> None:
    environments = ctx.get("environments") or _environments(api)
    for pacticipant, version, env, instance in cast.DEPLOYMENTS:
        api.call(
            "POST",
            f"{api.broker}/pacticipants/{enc(pacticipant)}/versions/{enc(version)}/deployed-versions/environment/{environments[env]}",
            params={"overrideCanIDeploy": "true"},
            json={"applicationInstance": instance} if instance else {},
            ok=(200, 201),
        )
        say(f"deployed {pacticipant} {version} to {env}" + (f" ({instance})" if instance else ""))
    for pacticipant, version, env in cast.RELEASES:
        api.call(
            "POST",
            f"{api.broker}/pacticipants/{enc(pacticipant)}/versions/{enc(version)}/released-versions/environment/{environments[env]}",
            json={},
            ok=(200, 201),
        )
        say(f"released {pacticipant} {version} to {env}")
    for pacticipant, version in ((cast.MOBILE, "5.3.0"), (cast.WEB, "2.4.0+b7f0a11")):
        answer = api.json(
            "GET",
            f"{api.broker}/can-i-deploy",
            params={"pacticipant": pacticipant, "version": version, "toEnvironment": "production"},
        )
        summary = answer.get("summary") or {}
        say(f"can-i-deploy {pacticipant} {version} to production → {summary.get('deployable')} ({summary.get('reason', '')[:90]})")


def step_webhooks(api: Api, ctx: Dict[str, Any]) -> None:
    secret = api.call(
        "POST",
        f"{api.t}/pact-secrets",
        json={"name": "PET_CI_TOKEN", "description": "Token the CI trigger webhook sends", "value": "demo-ci-token-not-real"},
        ok=(201, 409, 503),
    )
    has_secret = secret.status_code in (201, 409)
    if not has_secret:
        api.warn("secrets need APIOME_MCP_CREDENTIAL_ENCRYPTION_KEYS on REST; the webhook is saved without one")
    else:
        say("secret PET_CI_TOKEN" + (" (exists)" if secret.status_code == 409 else ""))
    listed = api.json("GET", f"{api.broker}/webhooks")
    have = {
        str(row.get("description"))
        for row in ((listed.get("_embedded") or {}).get("webhooks") or listed.get("webhooks") or [])
    }
    headers = {"Content-Type": "application/json"}
    if has_secret:
        headers["Authorization"] = "Bearer ${user.PET_CI_TOKEN}"
    hooks = [
        {
            "description": "Verify Pet Store API when a pact needs it",
            "provider": {"name": cast.PROVIDER},
            "enabled": True,
            "events": [{"name": "contract_requiring_verification_published"}],
            "request": {
                "method": "POST",
                "url": "https://example.com/hooks/pet-store-api/verify",
                "headers": headers,
                "body": {"pactUrl": "${pactbroker.pactUrl}", "providerVersion": "${pactbroker.providerVersionNumber}",
                         "providerBranch": "${pactbroker.providerVersionBranch}"},
            },
            "signingSecret": "pet-store-demo-signing-secret",
        },
        {
            "description": "Tell Storefront when a mobile verification fails",
            "consumer": {"name": cast.MOBILE},
            "enabled": True,
            "events": [{"name": "provider_verification_failed"}],
            "request": {"method": "POST", "url": "https://example.org/hooks/storefront",
                        "headers": {"Content-Type": "application/json"},
                        "body": {"text": "${pactbroker.consumerName} failed against ${pactbroker.providerName}"}},
        },
        {
            "description": "Start the provider build on GitHub (paused)",
            "provider": {"name": cast.PROVIDER},
            "enabled": False,
            "events": [{"name": "contract_content_changed"}],
            "target": {"type": "github_repository_dispatch", "repository": "acme-pets/pet-store-api",
                       "token": "ghp_demo_not_a_real_token", "eventType": "pact_changed"},
        },
    ]
    for hook in hooks:
        if hook["description"] in have:
            say(f"webhook “{hook['description']}” exists")
            continue
        response = api.call("POST", f"{api.broker}/webhooks", json=hook, ok=(201, 422))
        if response.status_code == 422:
            api.warn(f"webhook “{hook['description']}” refused: {response.text[:200]}")
            continue
        uuid = response.json().get("uuid")
        say(f"webhook “{hook['description']}”")
        if hook["enabled"] and uuid:
            run = api.call("POST", f"{api.broker}/webhooks/{uuid}/execute", ok=(200, 201, 422, 429, 502))
            say(f"  test run: HTTP {run.status_code} (the demo URLs do not answer, so it shows as a failed delivery)")


# -------------------------------------------------------------------------------------------------
# Pacts from the mock
# -------------------------------------------------------------------------------------------------

RECORDED_WEB = "2.6.0+c3d4e5f"
LOOSER_WEB = "2.7.0+d4e5f60"
TRAFFIC_MOBILE = "5.4.0"


def _mock_base(api: Api, ctx: Dict[str, Any]) -> str:
    return f"{api.mock}/{api.tenant}/{ctx['api_project']['slug']}/{PROJECT['version']}"


def _sessions(api: Api, ctx: Dict[str, Any], consumer: str) -> List[Dict[str, Any]]:
    return api.json(
        "GET",
        f"{api.t}/pact-captures/sessions",
        params={"project": ctx["api_project"]["slug"], "version": PROJECT["version"], "consumer": consumer},
    ).get("sessions", [])


def _session(api: Api, ctx: Dict[str, Any], consumer: str, version: str, *, calls: int) -> Dict[str, Any]:
    """Wait until the mock has written ``calls`` calls for one consumer version (it flushes every 2 s)."""
    for _ in range(30):
        found = next((s for s in _sessions(api, ctx, consumer) if s["consumer_version"] == version), None)
        if found and found["call_count"] >= calls:
            return found
        time.sleep(1)
    raise SeedError(f"the mock did not record {calls} calls for {consumer}@{version}")


def _record_traffic(api: Api, ctx: Dict[str, Any], consumer: str, version: str, calls: List[tuple]) -> None:
    """Send tagged calls to the Pet Store mock: (method, path, scenario or None, body or None)."""
    base = _mock_base(api, ctx)
    tag = {"X-Mock-Capture": f"{consumer}@{version}", **api.headers}  # a tag alone is not recorded (#7730)
    for method, path, scenario, body in calls:
        headers = dict(tag)
        if scenario:
            headers["X-Mock-Scenario"] = scenario
        response = api.http.request(method, f"{base}{path}", headers=headers, json=body)
        if response.headers.get("x-mock-capture") != "queued":
            api.warn(f"{method} {path} not recorded: {response.headers.get('x-mock-capture-reason')}")


def step_captures(api: Api, ctx: Dict[str, Any], *, fresh: bool = False) -> None:
    _ensure_projects(api, ctx)
    web_calls = [
        ("GET", "/pets?limit=10", None, None),
        ("GET", "/pets/1", None, None),
        ("GET", "/pets/2", None, None),
        ("GET", "/pets/42", "not-found", None),
        ("GET", "/pets", "empty-store", None),
        ("POST", "/pets", None, {"id": 7, "name": "Biscuit", "tag": "cat"}),
        ("GET", "/nowhere", None, None),  # off-spec: listed as left out, never in the pact
    ]
    mobile_calls = [("GET", "/pets", None, None), ("GET", "/pets/3", None, None), ("GET", "/pets/4", None, None)]
    for consumer, version, calls in ((cast.WEB, RECORDED_WEB, web_calls), (cast.MOBILE, TRAFFIC_MOBILE, mobile_calls)):
        existing = next((s for s in _sessions(api, ctx, consumer) if s["consumer_version"] == version), None)
        if existing and fresh:
            api.call("DELETE", f"{api.t}/pact-captures/sessions/{existing['id']}", ok=(200, 204))
            existing = None
        if existing and existing["call_count"] >= len(calls):
            say(f"capture session {consumer}@{version} exists ({existing['call_count']} calls)")
            continue
        _record_traffic(api, ctx, consumer, version, calls)
        session = _session(api, ctx, consumer, version, calls=len(calls))
        say(f"recorded {session['call_count']} calls for {consumer}@{version} (session {session['id']})")

    # The web app reports which fields it reads, so "Only what was read" switches on for its session.
    report = {
        "source": "browser",
        "capture": f"{cast.WEB}@{RECORDED_WEB}",
        "reports": [
            {"method": "GET", "path": "/pets", "read": ["$[*].id", "$[*].name", "$[*].tag"]},
            {"method": "GET", "path": "/pets/1", "read": ["$.id", "$.name", "$.age", "$.category.name"]},
        ],
    }
    answer = api.http.post(f"{_mock_base(api, ctx)}/__capture__/field-usage", content=json.dumps(report),
                           headers={"content-type": "text/plain", **api.headers})
    if answer.status_code == 404:
        api.warn("this mock has no field-usage route (needs apiome-mock 0.26.0+)")
    else:
        say(f"field-usage report for {cast.WEB}@{RECORDED_WEB}: HTTP {answer.status_code} {answer.json().get('accepted')} accepted")
    time.sleep(3)  # the mock writes reports with its next flush

    session = _session(api, ctx, cast.WEB, RECORDED_WEB, calls=len(web_calls))
    for fields in ("all", "read"):
        body = {"session": session["id"], "provider": cast.PROVIDER, "matching": "type", "fields": fields}
        generated = api.call("POST", f"{api.broker}/pacts/generate", json=body, ok=(200, 422))
        if generated.status_code == 422:
            api.warn(f"generate (fields {fields}) refused: {generated.json().get('detail')}")
            continue
        report_body = generated.json()["report"]
        say(
            f"generated from the session (fields {fields}): {report_body['summary']['interactions']} interactions, "
            f"{report_body['summary']['excluded']} calls left out"
        )
        if fields == "all":
            ctx["recorded_pact"] = generated.json()["pact"]
    scenarios = api.json(
        "POST",
        f"{api.broker}/pacts/generate",
        json={
            "scenarios": {"project": ctx["api_project"]["slug"], "version": PROJECT["version"], "consumer": cast.VET,
                          "consumer_version": "1.0.0", "pairs": [
                              {"operation": "GET /pets/{petId}", "scenario": "not-found"},
                              {"operation": "GET /pets", "scenario": "empty-store"}]},
            "provider": cast.PROVIDER,
            "matching": "spec",
        },
    )
    say(f"generated from scenarios (no traffic): {scenarios['report']['summary']['interactions']} interactions")
    ctx["web_session"] = session


def step_recording(api: Api, ctx: Dict[str, Any]) -> None:
    """The CI policy: run 440 is published (owners told it got looser); run 441 asks for less and is held."""
    _ensure_projects(api, ctx)
    policy = {"project": ctx["api_project"]["slug"], "version": PROJECT["version"], "consumer": cast.WEB,
              "publish_when": "tests-pass", "if_looser": "publish-notify"}
    api.call("PUT", f"{api.t}/pact-recording/settings", json=policy)
    say("recording policy for Pet Store Web: publish when the tests pass; publish a looser pact and tell its owners")
    session = ctx.get("web_session") or _session(api, ctx, cast.WEB, RECORDED_WEB, calls=1)
    pact_doc = ctx.get("recorded_pact") or api.json(
        "POST", f"{api.broker}/pacts/generate", json={"session": session["id"], "provider": cast.PROVIDER}
    )["pact"]
    first = api.json(
        "POST",
        f"{api.broker}/pacts/record",
        json={"session": session["id"], "pact": pact_doc, "tests_passed": True, "test_exit_code": 0,
              "branch": "main", "tags": ["main"], "build_url": "https://ci.acme.test/pet-store-web/440"},
    )
    say(f"CI run 440 recorded {cast.WEB} {RECORDED_WEB}: {first.get('outcome')} — {first.get('reason')}")
    api.call("PUT", f"{api.t}/pact-recording/settings", json={**policy, "if_looser": "hold"})
    say("recording policy changed: hold a looser pact for review")

    held = api.json("GET", f"{api.t}/pact-recording/held", params={"status": "held"})
    if any(row.get("consumer_version") == LOOSER_WEB for row in held.get("held", [])):
        say(f"a held pact for {LOOSER_WEB} is already waiting for review")
        return
    # The next build only lists pets: the pact asks for less than the published one, so it is held.
    _record_traffic(api, ctx, cast.WEB, LOOSER_WEB, [("GET", "/pets", None, None)])
    looser_session = _session(api, ctx, cast.WEB, LOOSER_WEB, calls=1)
    looser = api.json("POST", f"{api.broker}/pacts/generate",
                      json={"session": looser_session["id"], "provider": cast.PROVIDER})["pact"]
    second = api.json(
        "POST",
        f"{api.broker}/pacts/record",
        json={"session": looser_session["id"], "pact": looser, "tests_passed": True, "test_exit_code": 0,
              "branch": "main", "tags": ["main"], "build_url": "https://ci.acme.test/pet-store-web/441"},
    )
    say(f"CI run 441 recorded {cast.WEB} {LOOSER_WEB}: {second.get('outcome')} — {second.get('reason')}")


def step_stub(api: Api, ctx: Dict[str, Any]) -> None:
    _ensure_projects(api, ctx)
    stub = api.json(
        "PUT",
        f"{api.t}/pact-stubs/{enc(cast.PROVIDER)}/main",
        json={"sources": [{"kind": "main"}], "fallback": "spec",
              "fallback_mock": {"project": ctx["api_project"]["slug"], "version": PROJECT["version"]}},
    )
    say(f"pact stub: {stub.get('url') or stub.get('path')}")


def step_setup(api: Api, ctx: Dict[str, Any]) -> None:
    api.call("PUT", f"{api.t}/pact-setup", json={"mark": {"pipelines": True, "gates": True}, "first_pact_path": "mock"},
             ok=(200, 403))
    setup = api.json("GET", f"{api.t}/pact-setup")
    left = [s.get("id", "?") for s in setup.get("sections", []) if s.get("state") != "done"]
    say("guided set-up: " + ("complete" if not left else "sections left: " + ", ".join(left)))
    if {"pipelines", "gates"} & set(left):
        api.warn(
            "the guided set-up did not keep the pipeline / gate marks (PUT …/pact-setup answered without saving); "
            "Set up pacts will show those two sections as Next / To do"
        )


# =================================================================================================
# Main
# =================================================================================================


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--rest", default="http://localhost:8000", help="REST base URL")
    parser.add_argument("--mock", default="http://localhost:8775", help="hosted mock base URL")
    parser.add_argument("--tenant", default="acme-corp", help="workspace slug")
    parser.add_argument("--api-key", default=DEFAULT_KEY, help="a workspace admin's API key (default: the dev seed key)")
    parser.add_argument("--only", default="", help=f"comma-separated steps: {', '.join(STEPS)}")
    parser.add_argument("--fresh-captures", action="store_true", help="delete the demo's capture sessions first")
    parser.add_argument(
        "--skip-events-import",
        action="store_true",
        help="do not import the AsyncAPI project (its import runs the bundled asyncapi-parser tool); the "
        "message pacts and the AsyncAPI provider contract are still published",
    )
    args = parser.parse_args(argv)

    api = Api(args.rest, args.mock, args.tenant, args.api_key)
    chosen = [s.strip() for s in args.only.split(",") if s.strip()] or list(STEPS)
    unknown = [s for s in chosen if s not in STEPS]
    if unknown:
        parser.error(f"unknown step(s): {', '.join(unknown)}")
    runners: Dict[str, Callable[[Api, Dict[str, Any]], None]] = {
        "provider": lambda a, c: step_provider(a, c, skip_events=args.skip_events_import),
        "mock": step_mock,
        "people": step_people,
        "environments": step_environments,
        "contracts": step_contracts,
        "pacts": step_pacts,
        "verify": step_verify,
        "deploy": step_deploy,
        "webhooks": step_webhooks,
        "captures": lambda a, c: step_captures(a, c, fresh=args.fresh_captures),
        "recording": step_recording,
        "stub": step_stub,
        "setup": step_setup,
    }
    ctx: Dict[str, Any] = {}
    for name in STEPS:
        if name not in chosen:
            continue
        print(f"\n▸ {name}")
        try:
            runners[name](api, ctx)
        except SeedError as exc:
            print(f"   ✗ {exc}", file=sys.stderr)
            return 1
    print("\nDone." + (f" {len(api.warnings)} warning(s):" if api.warnings else ""))
    for text in api.warnings:
        print(f"  - {text}")
    print(f"\nOpen the UI at /ade/dashboard/pacts in workspace {args.tenant}.")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    raise SystemExit(main())
