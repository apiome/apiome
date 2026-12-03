"""Findings of a contract check, rule codes and strictness profiles (SCT-2.4, #7381). Pure.

A contract check (SCT-EPIC-2) compares one recorded exchange with one operation of a spec and
reports what does not fit as **findings**. Every finding carries:

* ``code`` — stable and namespaced (``request.query.undeclared``); a pipeline may parse it, so a
  code never changes meaning once released. Every code is registered in :data:`RULES`.
* ``severity`` — ``error`` | ``warning`` | ``info``. A check reports the ``balanced`` severity;
  :func:`apply_profile` re-reads every finding under another strictness profile.
* ``part`` — the part of the exchange it is about (``query``, ``header``, ``body``, …).
* ``exchangePointer`` — a JSON Pointer into the exchange document (SCT-1.3).
* ``specPointer`` — a JSON Pointer into the spec, where the rule that was broken is written.
* ``expected`` / ``actual`` — what the spec asked for and what was sent, rendered short. A
  credential is never rendered: ``actual`` is left out for any value that carries one.
* ``message`` — one sentence a person can act on.

What could not be checked is not a finding: it is an :class:`Unchecked` entry with its reason,
so a body the engine cannot parse is ``unchecked``, never ``failed`` and never ``passed``.

Verdict (:func:`verdict_of`): ``failed`` when any finding that is not ignored is an ``error``;
otherwise ``passed`` when anything was checked; otherwise ``unchecked``. Never guessed.

**Strictness profiles.** ``strict``, ``balanced`` (the default) and ``lenient`` each map every
code to a severity (:data:`PROFILE_SEVERITIES`). Applying a profile changes a finding's
``severity`` and nothing else — not its order, not its pointers, not its message.
:func:`profile_table` is the machine-readable codes × profiles table; the docs page and the
published JSON file are generated from it (``scripts/generate_contract_check_rules_doc.py``).

**Ignored findings** stay in the report: a finding an ignore rule matches (SCT-2.4,
:mod:`app.contract_check_policy`) carries an :class:`Ignored` marker with the rule's reason and
no longer counts toward the verdict.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

__all__ = [
    "DEFAULT_PROFILE",
    "PROFILES",
    "PROFILE_BALANCED",
    "PROFILE_LENIENT",
    "PROFILE_SEVERITIES",
    "PROFILE_STRICT",
    "RULES",
    "RULE_TABLE_SCHEMA",
    "SEVERITIES",
    "SEVERITY_ERROR",
    "SEVERITY_INFO",
    "SEVERITY_OFF",
    "SEVERITY_WARNING",
    "VERDICTS",
    "VERDICT_FAILED",
    "VERDICT_PASSED",
    "VERDICT_UNCHECKED",
    "Finding",
    "Ignored",
    "Rule",
    "Unchecked",
    "apply_profile",
    "profile_table",
    "render_value",
    "rule_table",
    "severity_for",
    "sort_findings",
    "verdict_of",
]

SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"
SEVERITY_INFO = "info"
#: A profile's cell for a code it does not report at all (``payload.undeclared`` outside ``strict``).
#: No reported finding has it: :meth:`app.contract_check_policy.CheckPolicy.apply` drops such findings.
SEVERITY_OFF = "off"
#: Every severity a reported finding can have, most severe first.
SEVERITIES = (SEVERITY_ERROR, SEVERITY_WARNING, SEVERITY_INFO)

VERDICT_PASSED = "passed"
VERDICT_FAILED = "failed"
VERDICT_UNCHECKED = "unchecked"
#: Every verdict an exchange (or one side of it) can get.
VERDICTS = (VERDICT_PASSED, VERDICT_FAILED, VERDICT_UNCHECKED)

PROFILE_STRICT = "strict"
PROFILE_BALANCED = "balanced"
PROFILE_LENIENT = "lenient"
#: Every strictness profile, strictest first.
PROFILES = (PROFILE_STRICT, PROFILE_BALANCED, PROFILE_LENIENT)
#: The profile a check uses when none is chosen.
DEFAULT_PROFILE = PROFILE_BALANCED

#: The version tag of :func:`profile_table`'s JSON form.
RULE_TABLE_SCHEMA = "apiome.contract.rules/v1"

#: The longest rendering of ``expected`` / ``actual``, in characters.
_MAX_RENDERED = 200


@dataclass(frozen=True)
class Rule:
    """One registered rule code.

    Attributes:
        code: The stable code (``request.query.undeclared``).
        part: The part of the exchange it is about.
        severity: Its default (``balanced``) severity.
        summary: What it means, in one sentence (the docs page lists the same text).
    """

    code: str
    part: str
    severity: str
    summary: str


def _rules(*rules: Rule) -> Dict[str, Rule]:
    """Index rules by code, refusing a duplicate.

    Args:
        rules: The rules.

    Returns:
        Code → rule, in the order given.
    """
    out: Dict[str, Rule] = {}
    for rule in rules:
        if rule.code in out:  # pragma: no cover - a programming error caught by the tests
            raise ValueError(f"duplicate rule code {rule.code}")
        out[rule.code] = rule
    return out


#: Every rule code a check can report. The request rules are SCT-2.2's; SCT-2.3 adds the
#: response rules, SCT-8.1 the ``message.*`` rules of an event message
#: (:mod:`app.contract_check_message`), SCT-8.2 the ``graphql.*`` rules of a GraphQL call
#: (:mod:`app.contract_check_graphql`), SCT-8.3 the ``grpc.*`` rules of a gRPC call
#: (:mod:`app.contract_check_grpc`), SCT-8.4 the ``live.*`` rules of a live run
#: (:mod:`app.contract_live_compare`), SCT-9.2 the ``payload.*`` rules of a bare payload checked against
#: a schema (:mod:`app.contract_check_schema`) and SCT-4.2 the ``workflow.*`` rules of a trace check
#: (:mod:`app.contract_trace_check`). A test fails when a code is used without being registered here, or when a
#: registered code is missing from the docs page (``ship/contracts/contract-findings.mdx``).
RULES: Dict[str, Rule] = _rules(
    Rule("request.path.schema", "path", SEVERITY_ERROR, "A path parameter does not satisfy its schema."),
    Rule("request.query.required", "query", SEVERITY_ERROR, "A required query parameter is missing."),
    Rule("request.query.schema", "query", SEVERITY_ERROR, "A query parameter does not satisfy its schema."),
    Rule(
        "request.query.undeclared",
        "query",
        SEVERITY_WARNING,
        "The request sends a query parameter the operation does not declare.",
    ),
    Rule(
        "request.query.reserved",
        "query",
        SEVERITY_WARNING,
        "A query value carries a reserved character unencoded, and the parameter does not set allowReserved.",
    ),
    Rule("request.header.required", "header", SEVERITY_ERROR, "A required header is missing."),
    Rule("request.header.schema", "header", SEVERITY_ERROR, "A header does not satisfy its schema."),
    Rule(
        "request.header.undeclared",
        "header",
        SEVERITY_WARNING,
        "The request sends a header the operation does not declare (standard HTTP headers excepted).",
    ),
    Rule("request.cookie.required", "cookie", SEVERITY_ERROR, "A required cookie is missing."),
    Rule("request.cookie.schema", "cookie", SEVERITY_ERROR, "A cookie does not satisfy its schema."),
    Rule(
        "request.security.missing",
        "security",
        SEVERITY_ERROR,
        "No credential the operation's security requires is present where the spec says it goes.",
    ),
    Rule("request.body.required", "body", SEVERITY_ERROR, "The operation requires a request body and none was sent."),
    Rule(
        "request.body.undeclared",
        "body",
        SEVERITY_ERROR,
        "The request sends a body, but the operation declares no request body.",
    ),
    Rule(
        "request.content-type.missing",
        "body",
        SEVERITY_WARNING,
        "The request sends a body without a Content-Type.",
    ),
    Rule(
        "request.content-type.undeclared",
        "body",
        SEVERITY_ERROR,
        "The request's Content-Type is not one the operation declares, directly or by a range.",
    ),
    Rule("request.body.schema", "body", SEVERITY_ERROR, "The request body does not satisfy its schema."),
    Rule(
        "request.body.read-only",
        "body",
        SEVERITY_ERROR,
        "The request body sends a property the schema marks readOnly.",
    ),
    Rule(
        "request.body.encoding",
        "body",
        SEVERITY_ERROR,
        "A multipart part's Content-Type is not one its encoding allows.",
    ),
    Rule(
        "response.status.undeclared",
        "status",
        SEVERITY_ERROR,
        "The response's status is not declared by the operation: no exact code, no range (2XX) and no default.",
    ),
    Rule(
        "response.header.required",
        "header",
        SEVERITY_ERROR,
        "A header the response declares as required is missing (provider reading only).",
    ),
    Rule("response.header.schema", "header", SEVERITY_ERROR, "A response header does not satisfy its schema."),
    Rule(
        "response.body.undeclared",
        "body",
        SEVERITY_ERROR,
        "The response carries a body, but its status declares none (or its status, or HEAD, never has one).",
    ),
    Rule(
        "response.body.missing",
        "body",
        SEVERITY_ERROR,
        "The response's status declares a body and none was returned (provider reading only).",
    ),
    Rule(
        "response.content-type.missing",
        "body",
        SEVERITY_WARNING,
        "The response carries a body without a Content-Type.",
    ),
    Rule(
        "response.content-type.undeclared",
        "body",
        SEVERITY_ERROR,
        "The response's Content-Type is not one its status declares, directly or by a range.",
    ),
    Rule("response.body.schema", "body", SEVERITY_ERROR, "The response body does not satisfy its schema."),
    Rule(
        "response.body.write-only",
        "body",
        SEVERITY_ERROR,
        "The response body carries a property the schema marks writeOnly.",
    ),
    Rule(
        "message.content-type.undeclared",
        "body",
        SEVERITY_ERROR,
        "The message's content type is not the one the message (or the document's default) declares.",
    ),
    Rule("message.header.required", "header", SEVERITY_ERROR, "A header the message requires is missing."),
    Rule("message.header.schema", "header", SEVERITY_ERROR, "A message header does not satisfy its schema."),
    Rule(
        "message.header.undeclared",
        "header",
        SEVERITY_WARNING,
        "The message carries a header its headers schema does not declare.",
    ),
    Rule("message.key.schema", "key", SEVERITY_ERROR, "The message key does not satisfy the Kafka binding's schema."),
    Rule(
        "message.correlation-id.missing",
        "header",
        SEVERITY_WARNING,
        "The message carries no value where its correlation id is declared.",
    ),
    Rule("message.payload.missing", "body", SEVERITY_ERROR, "The message declares a payload and none was sent."),
    Rule(
        "message.payload.schema",
        "body",
        SEVERITY_ERROR,
        "The payload does not satisfy its schema (JSON Schema, Avro or Protobuf).",
    ),
    Rule(
        "graphql.document.syntax",
        "document",
        SEVERITY_ERROR,
        "The request's GraphQL document does not parse.",
    ),
    Rule(
        "graphql.document.invalid",
        "document",
        SEVERITY_ERROR,
        "The document breaks a GraphQL validation rule that has no code of its own.",
    ),
    Rule(
        "graphql.document.operation",
        "document",
        SEVERITY_ERROR,
        "No operation of the document can be run: `operationName` picks none, or the schema has no such operations.",
    ),
    Rule(
        "graphql.field.unknown",
        "document",
        SEVERITY_ERROR,
        "The document selects a field its type does not declare.",
    ),
    Rule(
        "graphql.field.deprecated",
        "document",
        SEVERITY_WARNING,
        "The document uses a deprecated field, argument or enum value.",
    ),
    Rule(
        "graphql.argument.unknown",
        "document",
        SEVERITY_ERROR,
        "The document passes an argument the field or directive does not declare.",
    ),
    Rule(
        "graphql.argument.required",
        "document",
        SEVERITY_ERROR,
        "A required argument is not passed.",
    ),
    Rule(
        "graphql.argument.type",
        "document",
        SEVERITY_ERROR,
        "An argument's value, or the variable passed for it, does not fit the argument's type.",
    ),
    Rule(
        "graphql.variable.type",
        "variables",
        SEVERITY_ERROR,
        "A variable does not fit the type the operation declares for it, or is required and missing.",
    ),
    Rule(
        "graphql.variable.undeclared",
        "variables",
        SEVERITY_WARNING,
        "A variable was sent that the operation does not declare.",
    ),
    Rule(
        "graphql.response.shape",
        "response",
        SEVERITY_ERROR,
        "The response is not a GraphQL response: an object of `data`, `errors` and `extensions`.",
    ),
    Rule(
        "graphql.errors.shape",
        "errors",
        SEVERITY_ERROR,
        "`errors` is empty, or an error in it is not shaped as GraphQL asks.",
    ),
    Rule(
        "graphql.data.missing",
        "data",
        SEVERITY_ERROR,
        "`data` leaves out a field the document selects.",
    ),
    Rule(
        "graphql.data.undeclared",
        "data",
        SEVERITY_ERROR,
        "`data` carries a field the document does not select.",
    ),
    Rule(
        "graphql.data.type",
        "data",
        SEVERITY_ERROR,
        "A value in `data` does not fit its field's type.",
    ),
    Rule(
        "graphql.data.null",
        "data",
        SEVERITY_ERROR,
        "A value in `data` is null where its type does not allow null.",
    ),
    Rule(
        "grpc.message.encoding",
        "message",
        SEVERITY_ERROR,
        "The bytes are not the wire encoding of the message type.",
    ),
    Rule(
        "grpc.message.missing",
        "message",
        SEVERITY_ERROR,
        "A call that ends with `OK` has no reply message.",
    ),
    Rule(
        "grpc.field.unknown",
        "message",
        SEVERITY_ERROR,
        "The message carries a field name or number its type does not declare.",
    ),
    Rule(
        "grpc.field.reserved",
        "message",
        SEVERITY_ERROR,
        "The message carries a field name or number its type reserves: the field was removed.",
    ),
    Rule(
        "grpc.field.type",
        "message",
        SEVERITY_ERROR,
        "A value does not fit its field's type, or a field was sent with another wire type.",
    ),
    Rule(
        "grpc.field.required",
        "message",
        SEVERITY_ERROR,
        "A field the language requires is left out (proto2 `required`, Editions `LEGACY_REQUIRED`).",
    ),
    Rule(
        "grpc.field.expected",
        "message",
        SEVERITY_WARNING,
        "A field or oneof required by convention (Protovalidate `required`) is not set.",
    ),
    Rule(
        "grpc.oneof.multiple",
        "message",
        SEVERITY_ERROR,
        "Two members of one `oneof` are set.",
    ),
    Rule(
        "grpc.enum.undeclared",
        "message",
        SEVERITY_WARNING,
        "An enum field holds a number its enum does not declare.",
    ),
    Rule(
        "live.status.changed",
        "status",
        SEVERITY_ERROR,
        "The target answers with another status than the response the case stores.",
    ),
    Rule(
        "live.field.missing",
        "body",
        SEVERITY_ERROR,
        "A field of the stored response is not in the target's answer.",
    ),
    Rule(
        "live.field.type",
        "body",
        SEVERITY_ERROR,
        "A value of the target's answer has another JSON type than in the stored response.",
    ),
    Rule(
        "payload.schema",
        "body",
        SEVERITY_ERROR,
        "The payload does not satisfy the schema it is checked against.",
    ),
    Rule(
        "payload.undeclared",
        "body",
        SEVERITY_OFF,
        "The payload has a property the schema neither declares nor rules on (`strict`, provider reading only).",
    ),
    Rule(
        "payload.convention",
        "body",
        SEVERITY_WARNING,
        "The payload breaks a rule its schema's language keeps by convention: a field Protovalidate requires is "
        "not set, or an enum field holds a number its enum does not declare (Protobuf types).",
    ),
    Rule(
        "payload.target",
        "schema",
        SEVERITY_ERROR,
        "The version no longer has the schema the saved case checks.",
    ),
    Rule(
        "workflow.step.operation",
        "step",
        SEVERITY_ERROR,
        "A call named as a workflow step is not the operation that step calls.",
    ),
    Rule("workflow.step.unknown", "step", SEVERITY_ERROR, "A call names a step the workflow does not have."),
    Rule("workflow.step.missing", "step", SEVERITY_ERROR, "No call of the trace reached a step of the workflow."),
    Rule(
        "workflow.criteria.failed",
        "criteria",
        SEVERITY_ERROR,
        "A success criterion of the step does not hold for the recorded response.",
    ),
    Rule(
        "workflow.dataflow.mismatch",
        "dataflow",
        SEVERITY_ERROR,
        "A request value the step takes from the inputs or an earlier step is not the value that was sent.",
    ),
    Rule(
        "workflow.outputs.unresolved",
        "outputs",
        SEVERITY_ERROR,
        "An output the step declares cannot be read from the recorded exchange.",
    ),
    Rule(
        "workflow.order.out-of-order",
        "order",
        SEVERITY_ERROR,
        "A call is a step of the workflow, but not one that may come next.",
    ),
    Rule(
        "workflow.order.extra-call",
        "order",
        SEVERITY_WARNING,
        "A call is no step of the workflow, or came after the workflow ended.",
    ),
)


_E, _W, _I, _O = SEVERITY_ERROR, SEVERITY_WARNING, SEVERITY_INFO, SEVERITY_OFF

#: Code → severity in each profile (``strict``, ``balanced``, ``lenient``). One row per code of
#: :data:`RULES`; the ``balanced`` column is each rule's default severity. ``strict`` fails every
#: finding; ``lenient`` keeps what breaks a client an error and turns what a client usually
#: tolerates (undeclared parameters, a missing Content-Type, extra or access-marked properties)
#: into a warning or an info. ``off`` means the profile does not report the code. A registry test
#: fails when a code has no row here.
PROFILE_SEVERITIES: Dict[str, Dict[str, str]] = {
    "request.path.schema": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "request.query.required": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "request.query.schema": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "request.query.undeclared": {PROFILE_STRICT: _E, PROFILE_BALANCED: _W, PROFILE_LENIENT: _I},
    "request.query.reserved": {PROFILE_STRICT: _E, PROFILE_BALANCED: _W, PROFILE_LENIENT: _I},
    "request.header.required": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "request.header.schema": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "request.header.undeclared": {PROFILE_STRICT: _E, PROFILE_BALANCED: _W, PROFILE_LENIENT: _I},
    "request.cookie.required": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "request.cookie.schema": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "request.security.missing": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "request.body.required": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "request.body.undeclared": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _W},
    "request.content-type.missing": {PROFILE_STRICT: _E, PROFILE_BALANCED: _W, PROFILE_LENIENT: _I},
    "request.content-type.undeclared": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "request.body.schema": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "request.body.read-only": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _W},
    "request.body.encoding": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _W},
    "response.status.undeclared": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "response.header.required": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _W},
    "response.header.schema": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _W},
    "response.body.undeclared": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _W},
    "response.body.missing": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "response.content-type.missing": {PROFILE_STRICT: _E, PROFILE_BALANCED: _W, PROFILE_LENIENT: _I},
    "response.content-type.undeclared": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "response.body.schema": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "response.body.write-only": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _W},
    "message.content-type.undeclared": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _W},
    "message.header.required": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _W},
    "message.header.schema": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _W},
    "message.header.undeclared": {PROFILE_STRICT: _E, PROFILE_BALANCED: _W, PROFILE_LENIENT: _I},
    "message.key.schema": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _W},
    "message.correlation-id.missing": {PROFILE_STRICT: _E, PROFILE_BALANCED: _W, PROFILE_LENIENT: _I},
    "message.payload.missing": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "message.payload.schema": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "graphql.document.syntax": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "graphql.document.invalid": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "graphql.document.operation": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "graphql.field.unknown": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "graphql.field.deprecated": {PROFILE_STRICT: _W, PROFILE_BALANCED: _W, PROFILE_LENIENT: _I},
    "graphql.argument.unknown": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "graphql.argument.required": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "graphql.argument.type": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "graphql.variable.type": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "graphql.variable.undeclared": {PROFILE_STRICT: _E, PROFILE_BALANCED: _W, PROFILE_LENIENT: _I},
    "graphql.response.shape": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _W},
    "graphql.errors.shape": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _W},
    "graphql.data.missing": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "graphql.data.undeclared": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _W},
    "graphql.data.type": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "graphql.data.null": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "grpc.message.encoding": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "grpc.message.missing": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _W},
    "grpc.field.unknown": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _W},
    "grpc.field.reserved": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "grpc.field.type": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "grpc.field.required": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "grpc.field.expected": {PROFILE_STRICT: _E, PROFILE_BALANCED: _W, PROFILE_LENIENT: _I},
    "grpc.oneof.multiple": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "grpc.enum.undeclared": {PROFILE_STRICT: _E, PROFILE_BALANCED: _W, PROFILE_LENIENT: _I},
    "live.status.changed": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "live.field.missing": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "live.field.type": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _W},
    "payload.schema": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "payload.undeclared": {PROFILE_STRICT: _E, PROFILE_BALANCED: _O, PROFILE_LENIENT: _O},
    "payload.convention": {PROFILE_STRICT: _E, PROFILE_BALANCED: _W, PROFILE_LENIENT: _I},
    "payload.target": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "workflow.step.operation": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "workflow.step.unknown": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "workflow.step.missing": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "workflow.criteria.failed": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "workflow.dataflow.mismatch": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "workflow.outputs.unresolved": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _W},
    "workflow.order.out-of-order": {PROFILE_STRICT: _E, PROFILE_BALANCED: _E, PROFILE_LENIENT: _E},
    "workflow.order.extra-call": {PROFILE_STRICT: _E, PROFILE_BALANCED: _W, PROFILE_LENIENT: _I},
}


def severity_for(code: str, profile: str = DEFAULT_PROFILE) -> str:
    """The severity of a code under a strictness profile.

    Args:
        code: A code registered in :data:`RULES`.
        profile: One of :data:`PROFILES`.

    Returns:
        ``error``, ``warning``, ``info`` or ``off`` (the profile does not report the code).

    Raises:
        ValueError: When ``profile`` is not one of :data:`PROFILES`.
        KeyError: When ``code`` is not registered.
    """
    if profile not in PROFILES:
        raise ValueError(f"unknown strictness profile {profile!r}: use one of {', '.join(PROFILES)}")
    return PROFILE_SEVERITIES[code][profile]


def render_value(value: Any) -> Any:
    """Render ``expected`` / ``actual`` short enough for a report.

    Args:
        value: Any JSON value.

    Returns:
        The value itself when its JSON is at most 200 characters; otherwise its JSON text cut to
        200 characters and ending in ``…``.
    """
    try:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        text = repr(value)
    if len(text) <= _MAX_RENDERED:
        return value
    return text[: _MAX_RENDERED - 1] + "…"


@dataclass(frozen=True)
class Ignored:
    """Why a finding is ignored: the ignore rule that matched it.

    Attributes:
        reason: The rule's reason, as its author wrote it.
        rule: The rule's position in the policy's list of ignore rules (0-based).
        expires: The rule's expiry date (``YYYY-MM-DD``), when it has one.
    """

    reason: str
    rule: int
    expires: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """The JSON form used in reports.

        Returns:
            ``reason`` and ``rule`` always; ``expires`` when set.
        """
        data: Dict[str, Any] = {"reason": self.reason, "rule": self.rule}
        if self.expires is not None:
            data["expires"] = self.expires
        return data


@dataclass(frozen=True)
class Finding:
    """One way an exchange does not fit its operation.

    Attributes:
        code: A code registered in :data:`RULES`.
        severity: ``error`` | ``warning`` | ``info``.
        part: The part of the exchange (``path``, ``query``, ``header``, ``cookie``,
            ``security``, ``body`` — and ``status`` on the response side).
        exchange_pointer: JSON Pointer into the exchange document.
        spec_pointer: JSON Pointer into the spec.
        message: One sentence a person can act on.
        expected: What the spec asked for (rendered short), or ``None``.
        actual: What was sent (rendered short), or ``None`` — always ``None`` for a credential.
        keyword: The JSON Schema keyword that failed, for schema findings.
        ignored: Set when an ignore rule matched the finding; it then stays in the report but no
            longer counts toward the verdict.
        step: The workflow step the finding is about (its ``stepId``), for a ``workflow.*``
            finding of a trace check (SCT-4.2); ``None`` otherwise.
    """

    code: str
    severity: str
    part: str
    exchange_pointer: str
    spec_pointer: str
    message: str
    expected: Any = None
    actual: Any = None
    keyword: Optional[str] = None
    ignored: Optional[Ignored] = None
    step: Optional[str] = None

    @classmethod
    def of(
        cls,
        code: str,
        message: str,
        *,
        exchange_pointer: str,
        spec_pointer: str,
        expected: Any = None,
        actual: Any = None,
        keyword: Optional[str] = None,
        step: Optional[str] = None,
    ) -> "Finding":
        """A finding for a registered code, with the code's part and default severity.

        Args:
            code: A code registered in :data:`RULES`.
            message: One sentence a person can act on.
            exchange_pointer: JSON Pointer into the exchange document.
            spec_pointer: JSON Pointer into the spec.
            expected: What the spec asked for.
            actual: What was sent (pass ``None`` for a credential).
            keyword: The failing JSON Schema keyword, for schema findings.
            step: The workflow step the finding is about, for a ``workflow.*`` finding.

        Returns:
            The finding, with ``expected`` / ``actual`` rendered short.

        Raises:
            KeyError: When ``code`` is not registered.
        """
        rule = RULES[code]
        return cls(
            code=code,
            severity=rule.severity,
            part=rule.part,
            exchange_pointer=exchange_pointer,
            spec_pointer=spec_pointer,
            message=message,
            expected=None if expected is None else render_value(expected),
            actual=None if actual is None else render_value(actual),
            keyword=keyword,
            step=step,
        )

    def to_dict(self) -> Dict[str, Any]:
        """The JSON form used in reports.

        Returns:
            ``code``, ``severity``, ``part``, ``exchangePointer``, ``specPointer`` and
            ``message`` always; ``step``, ``expected``, ``actual``, ``keyword`` and ``ignored``
            when set.
        """
        data: Dict[str, Any] = {
            "code": self.code,
            "severity": self.severity,
            "part": self.part,
            "exchangePointer": self.exchange_pointer,
            "specPointer": self.spec_pointer,
            "message": self.message,
        }
        if self.step is not None:
            data["step"] = self.step
        if self.expected is not None:
            data["expected"] = self.expected
        if self.actual is not None:
            data["actual"] = self.actual
        if self.keyword is not None:
            data["keyword"] = self.keyword
        if self.ignored is not None:
            data["ignored"] = self.ignored.to_dict()
        return data


@dataclass(frozen=True)
class Unchecked:
    """A part of the exchange that could not be checked, and why.

    Attributes:
        part: The part (``body``, ``query``, …).
        exchange_pointer: JSON Pointer into the exchange document.
        reason: One sentence: what was not checked and why.
        spec_pointer: JSON Pointer into the spec, when one is relevant.
    """

    part: str
    exchange_pointer: str
    reason: str
    spec_pointer: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """The JSON form used in reports.

        Returns:
            ``part``, ``exchangePointer``, ``reason`` and, when set, ``specPointer``.
        """
        data: Dict[str, Any] = {"part": self.part, "exchangePointer": self.exchange_pointer, "reason": self.reason}
        if self.spec_pointer is not None:
            data["specPointer"] = self.spec_pointer
        return data


def _sort_key(finding: Finding) -> Tuple[Any, ...]:
    """The deterministic order of findings: by exchange pointer, then code, then spec pointer.

    Args:
        finding: A finding.

    Returns:
        The sort key.
    """
    return (finding.exchange_pointer, finding.code, finding.spec_pointer, finding.message)


def sort_findings(findings: Iterable[Finding]) -> List[Finding]:
    """Findings in their deterministic order, exact duplicates dropped.

    Args:
        findings: The findings.

    Returns:
        A new, sorted list.
    """
    unique: Dict[str, Finding] = {}
    for finding in findings:
        unique.setdefault(json.dumps(finding.to_dict(), sort_keys=True, default=str), finding)
    return sorted(unique.values(), key=_sort_key)


def verdict_of(findings: Iterable[Finding], *, checked: bool) -> str:
    """The verdict of a set of findings — never guessed.

    Args:
        findings: The findings.
        checked: Whether anything was actually checked.

    Returns:
        ``failed`` when any finding that is not ignored is an error, else ``passed`` when
        something was checked, else ``unchecked``.
    """
    if any(finding.severity == SEVERITY_ERROR and finding.ignored is None for finding in findings):
        return VERDICT_FAILED
    return VERDICT_PASSED if checked else VERDICT_UNCHECKED


def apply_profile(findings: Iterable[Finding], profile: str = DEFAULT_PROFILE) -> List[Finding]:
    """Re-read findings under a strictness profile.

    Only ``severity`` changes: each finding gets its code's severity in ``profile``, whatever
    profile it was read under before, so applying profiles one after the other is the same as
    applying the last one. Order and every other field are kept.

    Args:
        findings: The findings (any profile).
        profile: One of :data:`PROFILES`.

    Returns:
        A new list, in the same order.

    Raises:
        ValueError: When ``profile`` is not one of :data:`PROFILES`.
    """
    return [replace(finding, severity=severity_for(finding.code, profile)) for finding in findings]


def rule_table(rules: Mapping[str, Rule] = RULES) -> List[Dict[str, Any]]:
    """The registered rules as rows, for the docs and for tooling.

    Args:
        rules: The registry (defaults to :data:`RULES`).

    Returns:
        ``{"code", "part", "severity", "summary", "profiles"}`` rows, in registry order;
        ``severity`` is the default (``balanced``) one and ``profiles`` maps each profile to its
        severity.
    """
    return [
        {
            "code": rule.code,
            "part": rule.part,
            "severity": rule.severity,
            "summary": rule.summary,
            "profiles": {profile: PROFILE_SEVERITIES[rule.code][profile] for profile in PROFILES},
        }
        for rule in rules.values()
    ]


def profile_table() -> Dict[str, Any]:
    """The machine-readable codes × profiles table — the source of the docs page's table.

    Returns:
        ``{"schema", "profiles", "defaultProfile", "severities", "rules"}``: the schema tag
        :data:`RULE_TABLE_SCHEMA`, the profiles strictest first, the default profile, the
        severities most severe first, and one row per code (``code``, ``part``, ``summary``,
        ``severities`` — profile → severity), sorted by code so the file diffs cleanly.
    """
    rows = sorted(rule_table(), key=lambda row: row["code"])
    return {
        "schema": RULE_TABLE_SCHEMA,
        "profiles": list(PROFILES),
        "defaultProfile": DEFAULT_PROFILE,
        "severities": [*SEVERITIES, SEVERITY_OFF],
        "rules": [
            {"code": row["code"], "part": row["part"], "summary": row["summary"], "severities": row["profiles"]}
            for row in rows
        ],
    }
