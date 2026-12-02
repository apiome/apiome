"""The Payments contracts demo seed (SCT-7.6, #7417).

``scripts/demo/contracts-payments/seed.py`` drives the real REST API, so what it computes is checked
by running it against a stack. These tests cover what needs none: that its data files say what the
story needs, and that a second run makes nothing twice (against an in-memory stand-in for REST).

Run with: ``uv run --project apiome-cli python -m unittest scripts/tests/test_contracts_payments_seed.py``.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import re
import unittest
from pathlib import Path
from typing import Any, Dict, List

import httpx
import yaml
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "scripts" / "demo" / "contracts-payments"
SCHEMA = ROOT / "apiome-rest" / "src" / "app" / "data" / "contract_file_v1_schema.json"

_spec = importlib.util.spec_from_file_location("contracts_payments_seed", DEMO / "seed.py")
assert _spec is not None and _spec.loader is not None
seed = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(seed)


def _contract(slug: str) -> Dict[str, Any]:
    """A contract file of the demo, parsed."""
    return yaml.safe_load((DEMO / "contracts" / f"{slug}.contract.yaml").read_text(encoding="utf-8"))


class FakeRest:
    """Just enough of the REST API to answer the seed, recording what each run creates.

    Attributes:
        writes: One line per call that made or changed something.
    """

    def __init__(self) -> None:
        self.projects: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self.teams: List[str] = []
        self.settings: Dict[str, Any] = {
            "default_profile": "strict",
            "default_mode": "provider",
            "run_keep_count": 50,
            "run_keep_days": 30,
            "ignore": [],
            "agent_run_start": True,
            "gate_policy": "block",
            "configured": True,
        }
        self.contracts: Dict[str, Dict[str, Any]] = {}
        self.runs: Dict[str, List[Dict[str, Any]]] = {}
        self.writes: List[str] = []
        self._jobs: List[Dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Answer one request."""
        method, path = request.method, request.url.path
        params = request.url.params
        body = request.content
        t = "/v1/tenants/acme-corp"
        if path == "/v1/projects/acme-corp":
            slug = json.loads(body)["slug"]
            self.projects[slug] = {}
            self.writes.append(f"project {slug}")
            return httpx.Response(200, json={})
        if match := re.fullmatch(r"/v1/projects/acme-corp/by-slug/([\w-]+)", path):
            slug = match[1]
            return httpx.Response(200, json={"id": slug}) if slug in self.projects else httpx.Response(404)
        if match := re.fullmatch(r"/v1/versions/acme-corp/([\w-]+)/by-version/([\w.]+)", path):
            version = self.projects.get(match[1], {}).get(match[2])
            return httpx.Response(200, json=version) if version else httpx.Response(404)
        if match := re.fullmatch(r"/v1/versions/acme-corp/([\w-]+)/([\w.-]+)/publish", path):
            self.projects[match[1]][match[2]]["published"] = True
            self.writes.append(f"publish {match[1]} {match[2]}")
            return httpx.Response(200, json={})
        if path == f"{t}/imports":
            metadata = json.loads(body)["metadata"]
            self._jobs.append(metadata)
            return httpx.Response(202, json={"job_id": "job"})
        if path == f"{t}/imports/job":
            return httpx.Response(200, json={"state": "completed"})
        if path == f"{t}/imports/job/commit":
            metadata = self._jobs.pop()
            slug, label = metadata["project"]["slug"], metadata["version"]["version_id"]
            self.projects.setdefault(slug, {})[label] = {"id": label, "published": False}
            self.writes.append(f"import {slug} {label}")
            return httpx.Response(200, json={})
        if path == f"{t}/teams":
            slug = json.loads(body)["slug"]
            if slug in self.teams:
                return httpx.Response(409)
            self.teams.append(slug)
            self.writes.append(f"team {slug}")
            return httpx.Response(201, json={})
        if path == f"{t}/contracts/settings":
            if method == "PUT":
                self.settings.update(json.loads(body))
                self.writes.append("settings")
            return httpx.Response(200, json=self.settings)
        if path == f"{t}/contracts":
            created = json.loads(body)
            self.contracts[created["slug"]] = {"cases": created["cases"], "revision": 1}
            self.writes.append(f"contract {created['slug']}")
            return httpx.Response(201, json={})
        if match := re.fullmatch(rf"{t}/contracts/([\w-]+)(/file|/runs(?:/(\d+))?)?", path):
            slug, tail, number = match[1], match[2], match[3]
            if tail == "/file":
                if params.get("dry_run"):
                    return httpx.Response(200, json={"create": {"slug": slug}})
                cases = yaml.safe_load(body)["cases"]
                changed = cases != self.contracts[slug]["cases"]
                if changed:
                    self.contracts[slug] = {"cases": cases, "revision": self.contracts[slug]["revision"] + 1}
                    self.writes.append(f"revision {slug}")
                return httpx.Response(200, json={"revision_created": changed})
            if slug not in self.contracts:
                return httpx.Response(404)
            revision = self.contracts[slug]["revision"]
            runs = self.runs.setdefault(slug, [])
            if tail is None:
                return httpx.Response(200, json={"revision": {"number": revision}})
            if number:
                return httpx.Response(200, json={"run": runs[int(number) - 1]})
            if method == "GET":
                found = [run for run in runs if run["version_label"] == params["version"]]
                return httpx.Response(200, json={"items": found[::-1][:1]})
            label = json.loads(body)["version"]
            run = {
                "number": len(runs) + 1,
                "state": "complete",
                "verdict": seed.STORY[slug][label],
                "version_label": label,
                "revision_number": revision,
            }
            runs.append(run)
            self.writes.append(f"run {slug} {label}")
            return httpx.Response(201, json=run)
        raise AssertionError(f"unexpected call: {method} {path}")


def _seed(rest: FakeRest) -> None:
    """Run every step of the seed against the stand-in."""
    api = seed.Api("http://rest", "acme-corp", "key", httpx.Client(transport=httpx.MockTransport(rest)))
    with contextlib.redirect_stdout(io.StringIO()):
        for step in seed.STEPS.values():
            step(api)


class TestDemoData(unittest.TestCase):
    def test_every_contract_of_the_story_has_a_valid_file(self) -> None:
        validator = Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
        files = sorted(path.name.removesuffix(".contract.yaml") for path in (DEMO / "contracts").iterdir())
        self.assertEqual(files, sorted(seed.STORY))
        for slug in seed.STORY:
            document = _contract(slug)
            self.assertEqual([error.message for error in validator.iter_errors(document)], [], slug)
            self.assertEqual(document["project"], seed.PROJECT["slug"], slug)
            self.assertIn(document["owner"], seed.TEAMS, slug)

    def test_one_contract_breaks_on_the_draft_and_one_holds_a_trace(self) -> None:
        broken = [slug for slug, verdicts in seed.STORY.items() if verdicts[seed.DRAFT] == "failed"]
        self.assertEqual(broken, ["mobile-checkout"])
        traces = [slug for slug in seed.STORY if any(c.get("kind") == "trace" for c in _contract(slug)["cases"])]
        self.assertEqual(traces, ["refund-flow"])

    def test_the_draft_differs_only_by_what_the_mobile_app_relies_on(self) -> None:
        old = yaml.safe_load((seed.SPECS / "payments-1.0.0.openapi.yaml").read_text(encoding="utf-8"))
        new = yaml.safe_load((seed.SPECS / "payments-2.0.0.openapi.yaml").read_text(encoding="utf-8"))
        schemas = old["components"]["schemas"]
        old["info"]["version"] = "2.0.0"
        schemas["NewPayment"]["required"].append("merchantId")
        schemas["NewPayment"]["properties"]["merchantId"] = {"type": "string"}
        schemas["Payment"]["properties"]["status"]["enum"] = ["authorised", "settled", "refunded"]
        self.assertEqual(new, old)

    def test_the_samples_are_the_calls_the_contracts_hold(self) -> None:
        trace = json.loads((DEMO / "samples" / "refund.trace.json").read_text(encoding="utf-8"))
        held = _contract("refund-flow")["cases"][0]["trace"]
        self.assertEqual(trace["steps"], held["steps"])
        self.assertEqual(trace["workflow"], held["workflow"]["id"])
        payment = json.loads((DEMO / "samples" / "take-a-payment.json").read_text(encoding="utf-8"))
        case = _contract("mobile-checkout")["cases"][0]
        self.assertEqual(payment, {"request": case["request"], "response": case["response"]})


class TestSeedIsRerunnable(unittest.TestCase):
    def test_the_first_run_makes_everything_and_the_second_makes_nothing(self) -> None:
        rest = FakeRest()
        _seed(rest)
        self.assertIn("publish payments-api 1.0.0", rest.writes)
        # The project exists before the workflow is imported into it, so it is not a catalog item.
        self.assertLess(rest.writes.index("project payment-flows"), rest.writes.index("import payment-flows 1.0.0"))
        self.assertFalse(rest.projects["payments-api"]["2.0.0"]["published"])
        self.assertEqual(len([w for w in rest.writes if w.startswith("run ")]), 6)
        self.assertEqual(rest.contracts["mobile-checkout"]["revision"], 2)
        self.assertEqual(rest.contracts["merchant-reporting"]["revision"], 1)

        rest.writes.clear()
        _seed(rest)
        self.assertEqual(rest.writes, [])

    def test_the_ignore_rule_leaves_the_other_settings_alone(self) -> None:
        rest = FakeRest()
        _seed(rest)
        self.assertEqual(rest.settings["ignore"], [seed.IGNORE_RULE])
        self.assertEqual((rest.settings["default_profile"], rest.settings["gate_policy"]), ("strict", "block"))

    def test_a_verdict_that_breaks_the_story_fails_the_seed(self) -> None:
        rest = FakeRest()
        _seed(rest)
        rest.runs["mobile-checkout"][-1]["verdict"] = "passed"
        with self.assertRaisesRegex(seed.SeedError, "mobile-checkout against 2.0.0 is passed, expected failed"):
            _seed(rest)


if __name__ == "__main__":
    unittest.main()
