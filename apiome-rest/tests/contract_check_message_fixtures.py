"""The message fixtures of the contract check engine — SCT-8.1 (#7418).

``tests/fixtures/contract_check_message/`` holds one AsyncAPI document per binding — Kafka, AMQP
and WebSocket — each declaring a JSON Schema, an Avro and a Protobuf payload, with messages that
pass, fail and stay unresolved. A fixture is a YAML file::

    description: What the fixture pins.
    spec: {asyncapi: 3.0.0, ...}          # the AsyncAPI document
    messages:                              # messages as people write them (the `message` source)
      - name: JSON Schema payload that fits
        verdict: passed                    # passed | failed | unchecked — asserted by the test
        channel: orders.eu.created
        payload: {orderId: 42, status: new}

Each fixture's report entries are pinned by ``tests/golden/contract_check_message/<binding>.json``,
regenerated with ``pytest tests/test_contract_check_message.py --update-golden``.

The Protobuf payloads are compiled by :func:`fake_proto_compiler`, which builds the fixtures' one
``.proto`` file by hand, so the goldens do not depend on ``buf`` being installed; a separate test
runs the same messages through ``buf`` where it is.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Dict, List

import yaml
from google.protobuf import descriptor_pb2

from app.contract_check_service import CheckSpec, check_exchanges
from app.contract_exchange_message import parse_messages

#: The fixtures directory.
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "contract_check_message"
#: Where the goldens live.
GOLDEN = Path(__file__).resolve().parent / "golden" / "contract_check_message"

#: The bindings SCT-8.1 names; each has a fixture.
BINDINGS = ("kafka", "amqp", "websocket")

#: The day every fixture check runs on, so an ignore rule's expiry never moves a golden.
FIXTURE_DAY = date(2026, 12, 2)


@dataclass(frozen=True)
class MessageFixture:
    """One fixture file.

    Attributes:
        binding: The fixture's name (``kafka``).
        data: The parsed file.
    """

    binding: str
    data: Dict[str, Any]

    @property
    def spec(self) -> Dict[str, Any]:
        """The AsyncAPI document."""
        return self.data["spec"]

    @property
    def cases(self) -> List[Dict[str, Any]]:
        """The messages, each with its declared ``verdict``."""
        return list(self.data["messages"])

    @property
    def golden_path(self) -> Path:
        """Where the fixture's golden lives."""
        return GOLDEN / f"{self.binding}.json"

    def exchanges(self) -> List[Dict[str, Any]]:
        """The messages as canonical ``protocol: message`` exchanges (read by the ``message`` source)."""
        loose = [{key: value for key, value in case.items() if key != "verdict"} for case in self.cases]
        return list(parse_messages(json.dumps(loose))["exchanges"])


def load_fixture(binding: str) -> MessageFixture:
    """Read one fixture.

    Args:
        binding: ``kafka``, ``amqp`` or ``websocket``.

    Returns:
        The fixture.
    """
    return MessageFixture(binding, yaml.safe_load((FIXTURES / f"{binding}.yaml").read_text(encoding="utf-8")))


def fake_proto_compiler(text: str) -> bytes:
    """The descriptor set of the fixtures' ``.proto`` file, built without ``buf``.

    Args:
        text: The ``.proto`` text (the fixtures all declare ``orders.v1.OrderCancelled``).

    Returns:
        A serialized ``FileDescriptorSet`` holding ``payload.proto``.
    """
    assert "message OrderCancelled" in text, "the fake compiler knows the fixtures' .proto file only"
    file_proto = descriptor_pb2.FileDescriptorProto(name="payload.proto", package="orders.v1", syntax="proto3")
    message = file_proto.message_type.add(name="OrderCancelled")
    field = descriptor_pb2.FieldDescriptorProto
    message.field.add(name="order_id", number=1, type=field.TYPE_INT64, label=field.LABEL_OPTIONAL, json_name="orderId")
    message.field.add(name="reason", number=2, type=field.TYPE_STRING, label=field.LABEL_OPTIONAL, json_name="reason")
    message.field.add(
        name="item_ids", number=3, type=field.TYPE_STRING, label=field.LABEL_REPEATED, json_name="itemIds"
    )
    return descriptor_pb2.FileDescriptorSet(file=[file_proto]).SerializeToString()


def check_fixture(
    fixture: MessageFixture, *, mode: str = "provider", proto_compiler: Any = fake_proto_compiler
) -> Dict[str, Any]:
    """Run a fixture's messages through the whole engine.

    Args:
        fixture: The fixture.
        mode: ``provider`` or ``consumer``.
        proto_compiler: The ``.proto`` compiler (``None`` for ``buf``).

    Returns:
        The check report.
    """
    spec = CheckSpec(ref=f"fixture/{fixture.binding}", document={}, asyncapi=fixture.spec)
    return check_exchanges(spec, fixture.exchanges(), mode=mode, today=FIXTURE_DAY, proto_compiler=proto_compiler)


def golden_document(fixture: MessageFixture, report: Dict[str, Any]) -> Dict[str, Any]:
    """What a golden pins: each message's verdict, resolution, findings and unchecked parts.

    Args:
        fixture: The fixture.
        report: Its report.

    Returns:
        The golden document.
    """
    return {
        "fixture": fixture.binding,
        "asyncapi": fixture.spec["asyncapi"],
        "verdict": report["verdict"],
        "byVerdict": report["summary"]["byVerdict"],
        "coverage": {key: report["coverage"][key] for key in ("total", "touched")},
        "messages": [
            {
                "name": entry.get("name"),
                "verdict": entry["verdict"],
                "outcome": entry["resolution"]["outcome"],
                "message": (entry["resolution"].get("operation") or {}).get("message"),
                "reason": entry.get("reason") or entry["resolution"]["reason"],
                "findings": entry["findings"],
                "unchecked": entry["unchecked"],
            }
            for entry in report["exchanges"]
        ],
    }


def dump_golden(document: Dict[str, Any]) -> str:
    """Canonical golden text: two-space indent, UTF-8, a trailing newline."""
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"
