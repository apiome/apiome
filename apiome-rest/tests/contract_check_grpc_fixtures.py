"""The gRPC fixtures of the contract check engine — SCT-8.3 (#7420).

``tests/fixtures/contract_check_grpc/`` holds one service (``orders.proto``), the same file compiled
(``orders.binpb``, so the tests need no ``buf``) and one YAML file per encoding the issue names:
``json.yaml`` (the proto3 JSON mapping) and ``binary.yaml`` (the wire format, base64). A file lists
calls the way people write them (the ``grpc`` source), each with the ``verdict`` the test asserts.

After a change to ``orders.proto``, recompile it from ``apiome-rest/`` with ``buf`` installed::

    PYTHONPATH=src:tests python -c "import contract_check_grpc_fixtures as f; f.recompile()"

Each file's report entries are pinned by ``tests/golden/contract_check_grpc/<encoding>.json``,
regenerated with ``pytest tests/test_contract_check_grpc.py --update-golden``.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path
from typing import Any, Dict, List

import yaml
from google.protobuf import descriptor_pb2

from app.canonical_model import CanonicalApi
from app.contract_check_grpc import GrpcSource, grpc_source_of_model
from app.contract_check_service import CheckSpec, check_exchanges
from app.contract_exchange_grpc import parse_grpc_calls
from app.proto_descriptor import ProtoFile, compile_proto_descriptor_set, read_file_descriptor_set
from app.proto_normalizer import ProtoNormalizer

#: The fixtures directory.
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "contract_check_grpc"
#: Where the goldens live.
GOLDEN = Path(__file__).resolve().parent / "golden" / "contract_check_grpc"

#: The encodings SCT-8.3 names; each has a fixture file.
ENCODINGS = ("json", "binary")

_PROTO = "orders.proto"

#: The day every fixture check runs on.
FIXTURE_DAY = date(2026, 12, 2)


def compile_fixture() -> bytes:
    """Compile ``orders.proto`` with ``buf``, without source locations (no check reads them)."""
    text = (FIXTURES / _PROTO).read_text(encoding="utf-8")
    compiled = asyncio.run(compile_proto_descriptor_set([ProtoFile(path=_PROTO, content=text)]))
    parsed = descriptor_pb2.FileDescriptorSet.FromString(compiled.descriptor_set_bytes)
    for item in parsed.file:
        item.ClearField("source_code_info")
    return parsed.SerializeToString(deterministic=True)


def recompile() -> None:
    """Write ``orders.binpb`` anew."""
    (FIXTURES / "orders.binpb").write_bytes(compile_fixture())


def model(descriptor_set: bytes) -> CanonicalApi:
    """The canonical model the protobuf importer makes of the compiled fixture."""
    return ProtoNormalizer().normalize(read_file_descriptor_set(descriptor_set, target_files=[_PROTO]))


#: The canonical model and the descriptors every fixture call is checked against.
MODEL = model((FIXTURES / "orders.binpb").read_bytes())
SOURCE: GrpcSource = grpc_source_of_model(MODEL) or GrpcSource()


def load_calls(encoding: str) -> List[Dict[str, Any]]:
    """The calls of one fixture file, each with its declared ``verdict``."""
    return list(yaml.safe_load((FIXTURES / f"{encoding}.yaml").read_text(encoding="utf-8"))["calls"])


def check_calls(calls: List[Dict[str, Any]], *, source: Any = SOURCE, **options: Any) -> Dict[str, Any]:
    """Run loosely written calls through the whole engine.

    Args:
        calls: The calls (a ``verdict`` key is left out).
        source: The descriptors to check against.
        **options: Passed to :func:`app.contract_check_service.check_exchanges`.

    Returns:
        The check report.
    """
    loose = [
        {"service": "acme.orders.v1.Orders", **{key: value for key, value in call.items() if key != "verdict"}}
        for call in calls
    ]
    spec = CheckSpec(ref="fixture/orders", document={}, grpc=source)
    return check_exchanges(spec, parse_grpc_calls(json.dumps(loose))["exchanges"], today=FIXTURE_DAY, **options)


def golden_text(encoding: str, report: Dict[str, Any]) -> str:
    """What a golden pins: each call's verdict, operation, findings and unchecked parts."""
    document = {
        "fixture": encoding,
        "byVerdict": report["summary"]["byVerdict"],
        "coverage": {key: report["coverage"][key] for key in ("total", "touched")},
        "calls": [
            {
                "name": entry["name"],
                "verdict": entry["verdict"],
                "operation": entry["resolution"].get("operation"),
                "findings": entry["findings"],
                "unchecked": entry["unchecked"],
            }
            for entry in report["exchanges"]
        ],
    }
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"
