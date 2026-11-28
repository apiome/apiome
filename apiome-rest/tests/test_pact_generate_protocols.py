"""Field usage and other protocols in the pact generation engine — PFX-9.8 (#7326).

Each protocol is taken round the loop the issue asks for: calls shaped as the hosted mock stores
them → a generated pact → read back by the readers verification uses (the PFX-3.7 GraphQL and
protobuf-plugin readers, the PFX-3.6 AsyncAPI comparison, the verifier's value matching).
"""

from __future__ import annotations

import base64
from typing import Any, Dict, List

import pytest
from google.protobuf import descriptor_pb2
from pact_generate_support import call, mismatches

from app.contract_suite_pact import compile_pact_suite
from app.pact_asyncapi_compare import compare_pact_to_asyncapi
from app.pact_field_usage import read_steps
from app.pact_generate import (
    NO_USAGE_REASON,
    NOT_READ_REASON,
    FieldOverride,
    GenerateOptions,
    generate_pact,
    override_problem,
)
from app.pact_generate_grpc import GrpcDescriptors
from app.pact_generate_spec import SpecView
from app.pact_graphql import read_graphql_request
from app.pact_plugin_grpc import DescriptorCatalog, read_grpc_interaction

EMPTY_SPEC = SpecView(None)


def _generate(calls: List[Dict[str, Any]], **options: Any) -> Any:
    grpc = options.pop("grpc", None)
    return generate_pact(
        calls,
        spec=EMPTY_SPEC,
        consumer="Orders UI",
        provider="Billing",
        options=GenerateOptions(**options),
        grpc=grpc,
    )


def _with(stored: Dict[str, Any], **fields: Any) -> Dict[str, Any]:
    return {**stored, **fields}


# =================================================================================================
# Only what was read
# =================================================================================================

INVOICE = {"id": 42, "amount": 1250, "customer": {"id": 7, "name": "Ada"}, "lines": [{"sku": "A", "qty": 1}]}


def _invoice_calls() -> List[Dict[str, Any]]:
    return [
        call(1, "/invoices/42", 200, dict(INVOICE), template="/invoices/{id}"),
        call(2, "/invoices/43", 200, {**INVOICE, "id": 43}, template="/invoices/{id}"),
        call(3, "/customers/7", 200, {"id": 7, "name": "Ada"}, template="/customers/{id}"),
    ]


class TestOnlyWhatWasRead:
    def test_only_read_fields_and_their_containers_are_kept(self) -> None:
        usage = {"GET /invoices/{id}": read_steps(["$.id", "$.lines[*].sku"])}
        generation = _generate(_invoice_calls(), fields="read", field_usage=usage)
        by_op = {row["operation"]: (row, i) for i, row in enumerate(generation.interactions)}
        row, index = by_op["GET /invoices/{id}"]
        body = generation.pact["interactions"][index]["response"]["body"]["content"]
        assert body == {"id": 42, "lines": [{"sku": "A"}]}
        assert row["fields"] == "read"
        not_read = {item["path"] for item in row["left_out"] if item["reason"] == NOT_READ_REASON}
        assert not_read == {"$.amount", "$.customer", "$.lines[*].qty"}
        rules = generation.pact["interactions"][index]["response"]["matchingRules"]["body"]
        assert not any(path.startswith(("$.amount", "$.customer")) for path in rules)
        # the response the mock sent still satisfies the narrower interaction
        assert mismatches(generation.pact, index, _invoice_calls()[0]) == []

    def test_reading_an_object_keeps_everything_under_it(self) -> None:
        usage = {"GET /invoices/{id}": read_steps(["$.customer"])}
        generation = _generate(_invoice_calls()[:2], fields="read", field_usage=usage)
        body = generation.pact["interactions"][0]["response"]["body"]["content"]
        assert body == {"customer": {"id": 7, "name": "Ada"}}

    def test_reading_the_root_keeps_the_whole_body(self) -> None:
        usage = {"GET /invoices/{id}": read_steps(["$"])}
        generation = _generate(_invoice_calls()[:2], fields="read", field_usage=usage)
        assert generation.pact["interactions"][0]["response"]["body"]["content"] == INVOICE

    def test_an_operation_no_report_covers_keeps_every_field_and_says_so(self) -> None:
        usage = {"GET /invoices/{id}": read_steps(["$.id"])}
        generation = _generate(_invoice_calls(), fields="read", field_usage=usage)
        row = next(r for r in generation.interactions if r["operation"] == "GET /customers/{id}")
        assert row["fields"] == "all"
        assert NO_USAGE_REASON in row["notes"]

    def test_a_read_path_the_response_lacks_is_noted(self) -> None:
        usage = {"GET /invoices/{id}": read_steps(["$.id", "$.discount"])}
        generation = _generate(_invoice_calls()[:2], fields="read", field_usage=usage)
        assert any("$.discount" in note for note in generation.interactions[0]["notes"])

    def test_all_fields_ignores_usage(self) -> None:
        usage = {"GET /invoices/{id}": read_steps(["$.id"])}
        generation = _generate(_invoice_calls()[:2], fields="all", field_usage=usage)
        assert generation.pact["interactions"][0]["response"]["body"]["content"] == INVOICE
        assert generation.interactions[0]["fields"] == "all"

    def test_an_override_on_a_field_that_was_not_read_is_not_applied(self) -> None:
        usage = {"GET /invoices/{id}": read_steps(["$.id"])}
        generation = _generate(
            _invoice_calls()[:2],
            fields="read",
            field_usage=usage,
            overrides=(FieldOverride("GET /invoices/{id}", "$.amount", "integer"),),
        )
        assert generation.overrides[0]["applied_to"] == []
        assert "No field at $.amount" in generation.overrides[0]["not_applied"][0]["reason"]

    def test_an_unknown_fields_mode_is_refused(self) -> None:
        with pytest.raises(ValueError, match="fields must be one of"):
            _generate(_invoice_calls(), fields="some")


# =================================================================================================
# GraphQL
# =================================================================================================

QUERY = "query GetInvoice($id: ID!) { invoice(id: $id) { id amount customer { name } } }"


def _graphql_call(call_id: int, invoice_id: str, amount: int, **extra: Any) -> Dict[str, Any]:
    stored = call(
        call_id,
        "/graphql",
        200,
        {"data": {"invoice": {"id": invoice_id, "amount": amount, "customer": {"name": "Ada"}}}},
        method="POST",
        template="/graphql",
        request_body={"query": QUERY, "variables": {"id": invoice_id}, "operationName": "GetInvoice"},
        **extra,
    )
    return _with(stored, protocol="graphql", operation_key="graphql query GetInvoice")


class TestGraphql:
    def test_calls_group_by_operation_into_a_graphql_over_http_interaction(self) -> None:
        other = _with(
            call(
                3,
                "/graphql",
                200,
                {"data": {"me": {"id": "u1"}}},
                method="POST",
                template="/graphql",
                request_body={"query": "{ me { id } }"},
            ),
            protocol="graphql",
            operation_key="graphql query me",
        )
        generation = _generate([_graphql_call(1, "1", 10), _graphql_call(2, "2", 20), other])
        assert [row["operation"] for row in generation.interactions] == [
            "graphql query GetInvoice",
            "graphql query me",
        ]
        first = generation.pact["interactions"][0]
        assert first["type"] == "Synchronous/HTTP"
        assert first["description"] == "graphql query GetInvoice returns 200"
        assert first["request"]["method"] == "POST" and first["request"]["path"] == "/graphql"
        assert generation.interactions[0]["protocol"] == "graphql"
        assert generation.interactions[0]["calls"] == 2

    def test_round_trip_the_pact_reads_as_graphql_and_the_mocks_answer_satisfies_it(self) -> None:
        calls = [_graphql_call(1, "1", 10), _graphql_call(2, "2", 20)]
        generation = _generate(calls)
        request = generation.pact["interactions"][0]["request"]
        operation, problem = read_graphql_request(
            "POST", request["path"], request["body"]["content"], "application/json", {}
        )
        assert problem is None and operation is not None and operation.operation_name == "GetInvoice"
        for stored in calls:
            assert mismatches(generation.pact, 0, stored) == []
        manifest = compile_pact_suite(generation.pact, consumer="c", provider="p")
        assert manifest.cases and manifest.cases[0].graphql is not None

    def test_only_what_was_read_under_data(self) -> None:
        usage = {"graphql query GetInvoice": read_steps(["$.data.invoice.id"])}
        generation = _generate([_graphql_call(1, "1", 10)], fields="read", field_usage=usage)
        assert generation.pact["interactions"][0]["response"]["body"]["content"] == {"data": {"invoice": {"id": "1"}}}

    def test_a_scenario_answer_is_a_provider_state(self) -> None:
        stored = _graphql_call(1, "1", 10, origin="scenario", scenario="overdue")
        generation = _generate([stored])
        assert generation.pact["interactions"][0]["providerStates"] == [{"name": "overdue"}]

    def test_an_override_names_the_operation(self) -> None:
        override = FieldOverride("graphql query GetInvoice", "$.data.invoice.amount", "integer")
        assert override_problem(override) is None
        generation = _generate([_graphql_call(1, "1", 10)], overrides=(override,))
        assert generation.overrides[0]["applied_to"] == ["graphql query GetInvoice returns 200"]

    def test_chaos_and_rejected_operations_are_excluded_with_the_reason(self) -> None:
        generation = _generate(
            [_graphql_call(1, "1", 10, origin="chaos"), _graphql_call(2, "1", 10, origin="rejected")]
        )
        assert generation.pact is None
        assert [row["origin"] for row in generation.excluded] == ["chaos", "rejected"]


# =================================================================================================
# gRPC
# =================================================================================================


def _descriptor_set() -> bytes:
    """``billing.Invoices`` with a unary ``Get`` and a server-streaming ``Watch``."""
    fds = descriptor_pb2.FileDescriptorSet()
    proto = fds.file.add(name="billing.proto", package="billing", syntax="proto3")
    request = proto.message_type.add(name="GetInvoiceRequest")
    request.field.add(name="invoice_id", number=1, type=9, label=1, json_name="invoiceId")
    reply = proto.message_type.add(name="Invoice")
    reply.field.add(name="invoice_id", number=1, type=9, label=1, json_name="invoiceId")
    reply.field.add(name="amount_cents", number=2, type=3, label=1, json_name="amountCents")
    reply.field.add(name="currency", number=3, type=9, label=1, json_name="currency")
    service = proto.service.add(name="Invoices")
    service.method.add(name="Get", input_type=".billing.GetInvoiceRequest", output_type=".billing.Invoice")
    service.method.add(
        name="Watch", input_type=".billing.GetInvoiceRequest", output_type=".billing.Invoice", server_streaming=True
    )
    return fds.SerializeToString()


def _grpc_call(call_id: int, invoice_id: str, *, method: str = "Get", status: int = 0) -> Dict[str, Any]:
    procedure = f"/billing.Invoices/{method}"
    stored = call(
        call_id,
        procedure,
        status if status else 200,
        {"invoiceId": invoice_id, "amountCents": "1250", "currency": "EUR"},
        method="GRPC",
        template=procedure,
        request_body={"invoiceId": invoice_id},
    )
    return _with(stored, protocol="grpc", operation_key=f"grpc {procedure}", status=status)


class TestGrpc:
    def test_round_trip_the_plugin_reader_decodes_what_the_mock_answered(self) -> None:
        descriptors = GrpcDescriptors(_descriptor_set())
        calls = [_grpc_call(1, "inv-1"), _grpc_call(2, "inv-2")]
        generation = _generate(calls, grpc=descriptors)
        interaction = generation.pact["interactions"][0]
        assert interaction["type"] == "Synchronous/Messages" and interaction["transport"] == "grpc"
        assert interaction["description"] == "grpc /billing.Invoices/Get returns OK"
        assert interaction["pluginConfiguration"]["protobuf"] == {
            "descriptorKey": descriptors.key,
            "service": "Invoices/Get",
        }
        plugins = generation.pact["metadata"]["plugins"]
        assert plugins[0]["name"] == "protobuf" and descriptors.key in plugins[0]["configuration"]
        read, problem = read_grpc_interaction(interaction, "/interactions/0", DescriptorCatalog(generation.pact))
        assert problem is None and read is not None
        assert read.procedure == "/billing.Invoices/Get"
        assert read.message == {"invoiceId": "inv-1"}
        assert read.body == {"invoiceId": "inv-1", "amountCents": "1250", "currency": "EUR"}
        manifest = compile_pact_suite(generation.pact, consumer="c", provider="p")
        assert manifest.cases and not [f for f in manifest.findings if f.severity == "error"]

    def test_only_what_was_read_drops_unread_fields_from_the_reply(self) -> None:
        descriptors = GrpcDescriptors(_descriptor_set())
        usage = {"grpc /billing.Invoices/Get": read_steps(["$.invoiceId"])}
        generation = _generate([_grpc_call(1, "inv-1")], grpc=descriptors, fields="read", field_usage=usage)
        interaction = generation.pact["interactions"][0]
        read, _ = read_grpc_interaction(interaction, "/interactions/0", DescriptorCatalog(generation.pact))
        assert read is not None and read.body == {"invoiceId": "inv-1"}

    def test_a_streaming_method_is_excluded_with_the_reason(self) -> None:
        generation = _generate([_grpc_call(1, "inv-1", method="Watch")], grpc=GrpcDescriptors(_descriptor_set()))
        assert generation.pact is None
        assert "streams" in generation.excluded[0]["reason"]

    def test_without_descriptors_grpc_calls_are_excluded_with_the_reason(self) -> None:
        generation = _generate([_grpc_call(1, "inv-1")])
        assert "descriptors could not be built" in generation.excluded[0]["reason"]

    def test_an_unknown_method_is_excluded_with_the_reason(self) -> None:
        stored = _with(
            _grpc_call(1, "inv-1"), path_template="/billing.Invoices/Delete", path="/billing.Invoices/Delete"
        )
        stored["operation_key"] = "grpc /billing.Invoices/Delete"
        generation = _generate([stored], grpc=GrpcDescriptors(_descriptor_set()))
        assert "declare no method" in generation.excluded[0]["reason"]

    def test_a_request_that_no_longer_fits_is_excluded_with_the_reason(self) -> None:
        stored = _grpc_call(1, "inv-1")
        stored["request"]["body"] = {"nope": 1}
        generation = _generate([stored], grpc=GrpcDescriptors(_descriptor_set()))
        assert "cannot be encoded" in generation.excluded[0]["reason"]

    def test_an_error_status_is_recorded_without_a_reply(self) -> None:
        generation = _generate([_grpc_call(1, "inv-1", status=5)], grpc=GrpcDescriptors(_descriptor_set()))
        interaction = generation.pact["interactions"][0]
        assert interaction["description"].endswith("returns NOT_FOUND")
        assert interaction["response"] == [{"metadata": {"grpc-status": "NOT_FOUND"}}]

    def test_descriptors_that_do_not_load_are_refused(self) -> None:
        with pytest.raises(Exception):
            GrpcDescriptors(b"not a descriptor set")


# =================================================================================================
# Event messages
# =================================================================================================

ASYNCAPI = {
    "asyncapi": "2.6.0",
    "info": {"title": "Ledger events", "version": "1.2.0"},
    "channels": {
        "invoice-created": {
            "subscribe": {
                "message": {
                    "name": "InvoiceCreated",
                    "contentType": "application/json",
                    "payload": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "integer"},
                            "amount": {"type": "integer"},
                            "note": {"type": "string"},
                        },
                    },
                }
            }
        }
    },
}


def _message_call(call_id: int, payload: Dict[str, Any], **extra: Any) -> Dict[str, Any]:
    stored = call(
        call_id,
        "invoice-created",
        200,
        payload,
        method="MESSAGE",
        template="invoice-created",
        request_body={"channel": "invoice-created", "message": "InvoiceCreated", "transport": "ws"},
        **extra,
    )
    return _with(stored, protocol="message", operation_key="message invoice-created")


class TestMessages:
    def test_round_trip_the_message_pact_satisfies_the_asyncapi_document(self) -> None:
        calls = [
            _message_call(1, {"id": 1, "amount": 10, "note": "a"}),
            _message_call(2, {"id": 2, "amount": 20, "note": "b"}),
        ]
        generation = _generate(calls)
        interaction = generation.pact["interactions"][0]
        assert interaction["type"] == "Asynchronous/Messages"
        assert interaction["description"] == "message invoice-created"
        assert interaction["contents"]["content"] == {"id": 1, "amount": 10, "note": "a"}
        assert interaction["metadata"] == {"contentType": "application/json", "channel": "invoice-created"}
        assert interaction["matchingRules"]["content"]["$"]["matchers"] == [{"match": "type"}]
        assert "request" not in interaction and "response" not in interaction
        result = compare_pact_to_asyncapi(generation.pact, ASYNCAPI)
        assert result.success, [f.message for i in result.interactions for f in i.failures]

    def test_only_what_was_read(self) -> None:
        usage = {"message invoice-created": read_steps(["$.id"])}
        generation = _generate([_message_call(1, {"id": 1, "amount": 10})], fields="read", field_usage=usage)
        assert generation.pact["interactions"][0]["contents"]["content"] == {"id": 1}
        assert compare_pact_to_asyncapi(generation.pact, ASYNCAPI).success

    def test_a_scenario_message_is_a_provider_state(self) -> None:
        generation = _generate([_message_call(1, {"id": 1}, origin="scenario", scenario="refund")])
        interaction = generation.pact["interactions"][0]
        assert interaction["providerStates"] == [{"name": "refund"}]
        assert interaction["description"] == "message invoice-created given refund"


def test_protocols_are_ordered_rest_first_and_never_mixed_up() -> None:
    calls = [_message_call(1, {"id": 1}), _graphql_call(2, "1", 10), _invoice_calls()[0]]
    generation = _generate(calls)
    assert [row["protocol"] for row in generation.interactions] == ["http", "graphql", "message"]


def test_rows_captured_before_protocols_are_rest() -> None:
    stored = _invoice_calls()[0]
    stored.pop("protocol", None)
    assert _generate([stored]).interactions[0]["protocol"] == "http"


def test_grpc_descriptor_key_is_the_md5_of_the_bytes() -> None:
    raw = _descriptor_set()
    import hashlib

    assert GrpcDescriptors(raw).key == hashlib.md5(raw).hexdigest()
    entry = GrpcDescriptors(raw).plugin_metadata()["configuration"][GrpcDescriptors(raw).key]
    assert base64.b64decode(entry["protoDescriptors"]) == raw
