"""Field-usage report rules — PFX-9.8 (#7326)."""

from __future__ import annotations

import pytest

from app import pact_field_usage as fu


class TestOperationKeys:
    def test_each_protocol_has_its_own_key(self) -> None:
        assert fu.http_operation_key("get", "/invoices/{id}") == "GET /invoices/{id}"
        assert fu.graphql_operation_key("query", "GetInvoice") == "graphql query GetInvoice"
        assert fu.grpc_operation_key("billing.Invoices/Get") == "grpc /billing.Invoices/Get"
        assert fu.message_operation_key("invoice-created") == "message invoice-created"

    @pytest.mark.parametrize(
        ("key", "protocol"),
        [
            ("GET /invoices", "http"),
            ("graphql query GetInvoice", "graphql"),
            ("grpc /a.B/C", "grpc"),
            ("message created", "message"),
        ],
    )
    def test_protocol_of_operation(self, key: str, protocol: str) -> None:
        assert fu.protocol_of_operation(key) == protocol

    def test_graphql_operation_names_a_named_operation(self) -> None:
        assert fu.graphql_operation("query GetInvoice { invoice(id: 1) { id } }") == ("query", "GetInvoice")

    def test_graphql_anonymous_operation_is_named_by_its_first_root_field(self) -> None:
        assert fu.graphql_operation("{ invoice(id: 1) { id } }") == ("query", "invoice")

    def test_graphql_operation_name_picks_one_of_several(self) -> None:
        doc = "query A { a } mutation B { b }"
        assert fu.graphql_operation(doc, "B") == ("mutation", "B")
        assert fu.graphql_operation(doc) is None
        assert fu.graphql_operation(doc, "C") is None

    def test_graphql_operation_refuses_what_does_not_parse(self) -> None:
        assert fu.graphql_operation("query {") is None
        assert fu.graphql_operation("") is None


class TestPaths:
    def test_indexes_are_widened(self) -> None:
        assert fu.normalise_path("$.lines[0].amount") == "$.lines[*].amount"
        assert fu.normalise_path("$['a-b'].c") == "$['a-b'].c"
        assert fu.normalise_path("$") == "$"

    def test_non_paths_are_refused(self) -> None:
        assert fu.normalise_path("lines.amount") is None
        assert fu.normalise_path("$." + "a" * 600) is None

    def test_read_steps(self) -> None:
        assert fu.read_steps(["$.a", "$.lines[*].x", "junk"]) == frozenset({("a",), ("lines", None, "x")})

    def test_merge_paths_is_a_bounded_sorted_union(self) -> None:
        merged, left = fu.merge_paths(["$.b"], ["$.a", "$.b"])
        assert merged == ["$.a", "$.b"] and left == 0
        full = [f"$.f{i}" for i in range(fu.MAX_PATHS_PER_OPERATION)]
        merged, left = fu.merge_paths(full, ["$.new", "$.f1"])
        assert len(merged) == fu.MAX_PATHS_PER_OPERATION and left == 1

    def test_operations_by_key_folds_pairs(self) -> None:
        assert fu.operations_by_key([("GET /a", ["$.y"]), ("GET /a", ["$.x", "$.y"])]) == {"GET /a": ("$.x", "$.y")}


class TestParseReport:
    def test_every_item_form(self) -> None:
        report = fu.parse_report(
            {
                "source": "browser",
                "reports": [
                    {"method": "get", "path": "/invoices/42?x=1", "read": ["$.id", "$.lines[3].amount", "$.id"]},
                    {"graphql": {"query": "query GetInvoice { invoice { id } }"}, "read": ["$.data.invoice.id"]},
                    {"operation": "message invoice-created", "read": []},
                ],
            }
        )
        assert report.source == "browser"
        assert report.problems == []
        http, graphql, message = report.items
        assert (http.method, http.path, http.read) == ("GET", "/invoices/42", ("$.id", "$.lines[*].amount"))
        assert graphql.operation == "graphql query GetInvoice"
        assert message.operation == "message invoice-created" and message.read == ()

    def test_source_defaults_to_api(self) -> None:
        assert fu.parse_report({"reports": [{"operation": "GET /a", "read": ["$"]}]}).source == "api"

    @pytest.mark.parametrize(
        "body",
        [[], {"source": "robot", "reports": [{}]}, {"reports": []}, {"reports": "x"}],
    )
    def test_a_body_that_is_no_report_is_one_problem(self, body: object) -> None:
        report = fu.parse_report(body)
        assert report.items == []
        assert len(report.problems) == 1 and report.problems[0]["index"] is None

    @pytest.mark.parametrize(
        ("item", "fragment"),
        [
            ("x", "must be an object"),
            ({"operation": "GET /a"}, "read must be a list"),
            ({"operation": "GET /a", "read": ["id"]}, "is not a Pact path"),
            ({"operation": "GET /a", "method": "GET", "path": "/a", "read": []}, "exactly one"),
            ({"read": []}, "exactly one"),
            ({"operation": " ", "read": []}, "operation must be"),
            ({"method": "FETCH", "path": "/a", "read": []}, "method must be"),
            ({"method": "GET", "path": "a", "read": []}, "path must be"),
            ({"graphql": "query { a }", "read": []}, "graphql must be"),
            ({"graphql": {"query": "query {"}, "read": []}, "does not parse"),
        ],
    )
    def test_each_unusable_item_is_reported_with_its_reason(self, item: object, fragment: str) -> None:
        report = fu.parse_report({"reports": [{"operation": "GET /ok", "read": ["$"]}, item]})
        assert [i.operation for i in report.items] == ["GET /ok"]
        assert report.problems[0]["index"] == 1
        assert fragment in report.problems[0]["reason"]

    def test_too_many_items_are_reported_not_dropped(self) -> None:
        items = [{"operation": f"GET /a{i}", "read": []} for i in range(fu.MAX_REPORT_ITEMS + 2)]
        report = fu.parse_report({"reports": items})
        assert len(report.items) == fu.MAX_REPORT_ITEMS
        assert [p["index"] for p in report.problems] == [fu.MAX_REPORT_ITEMS, fu.MAX_REPORT_ITEMS + 1]

    def test_too_many_paths_in_one_item(self) -> None:
        paths = [f"$.f{i}" for i in range(fu.MAX_PATHS_PER_OPERATION + 1)]
        report = fu.parse_report({"reports": [{"operation": "GET /a", "read": paths}]})
        assert report.items == [] and "at most" in report.problems[0]["reason"]


# ---------------------------------------------------------------------------------------------
# The recorder script (run under node when it is installed)
# ---------------------------------------------------------------------------------------------

_NODE_CHECK = r"""
const { recordFieldUsage } = require(process.argv[2]);
const posted = [];
const body = {
  id: 42, amount: 10, customer: { id: 7, name: 'Ada' }, lines: [{ sku: 'A', qty: 1 }, { sku: 'B', qty: 2 }],
};
const fake = async (input, init) => {
  const url = typeof input === 'string' ? input : input.url;
  if (url.endsWith('/__capture__/field-usage')) {
    posted.push({ init, body: JSON.parse(init.body) });
    return new Response('{}');
  }
  if (url.includes('/graphql')) return new Response(JSON.stringify({ data: { invoice: { id: '1', amount: 3 } } }));
  return new Response(JSON.stringify(body));
};
(async () => {
  const usage = recordFieldUsage({
    mockUrl: 'https://mock.test/acme/billing/2.7.0', capture: 'orders-ui@3.4.0', fetch: fake, flushMs: 0,
  });
  const invoice = await (await usage.fetch('https://mock.test/acme/billing/2.7.0/invoices/42?x=1')).json();
  void invoice.id; void invoice.customer.name; invoice.lines.forEach((line) => void line.sku);
  const other = await (await usage.fetch('https://elsewhere.test/invoices/1')).json();
  void other.amount;
  const graphql = await (await usage.fetch('https://mock.test/acme/billing/2.7.0/graphql', {
    method: 'POST', body: JSON.stringify({ query: 'query GetInvoice { invoice { id } }', operationName: 'GetInvoice' }),
  })).json();
  void graphql.data.invoice.id;
  await usage.flush();
  await usage.flush();
  process.stdout.write(JSON.stringify(posted));
})();
"""


def test_the_recorder_reports_only_reads_of_mock_responses(tmp_path: object) -> None:
    import json
    import shutil
    import subprocess
    from pathlib import Path

    from app.pact_field_usage_recorder import RECORDER_JS

    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    folder = Path(str(tmp_path))
    (folder / "fieldUsage.js").write_text(RECORDER_JS)
    (folder / "check.js").write_text(_NODE_CHECK)
    done = subprocess.run(
        [node, str(folder / "check.js"), str(folder / "fieldUsage.js")], capture_output=True, text=True, timeout=30
    )
    assert done.returncode == 0, done.stderr
    posted = json.loads(done.stdout)
    assert len(posted) == 1, "a second flush with nothing new sends nothing"
    report = posted[0]["body"]
    assert posted[0]["init"]["headers"] == {"content-type": "text/plain"}
    assert report["capture"] == "orders-ui@3.4.0" and report["source"] == "sdk"
    http, graphql = report["reports"]
    assert http == {"method": "GET", "path": "/invoices/42", "read": ["$.id", "$.customer.name", "$.lines[*].sku"]}
    assert graphql["graphql"]["operationName"] == "GetInvoice" and graphql["read"] == ["$.data.invoice.id"]
    parsed = fu.parse_report(report)
    assert parsed.problems == [] and [item.operation for item in parsed.items] == [None, "graphql query GetInvoice"]
