"""Consumer capture for GraphQL, gRPC and event channels — PFX-9.8 (#7326).

PFX-9.1 records REST calls tagged ``X-Mock-Capture: <consumer>@<version>`` (or made through a
private capture URL). The mock also speaks GraphQL, gRPC and event channels, and this module
records those the same way, into the same capture session, so the generation engine can turn them
into the matching pact kinds:

* **GraphQL** — an operation on ``/{t}/{p}/{v}/graphql`` (or through a capture URL) is stored with
  ``protocol: graphql`` and the operation key ``graphql <type> <name>``. Chaos-injected answers are
  ``chaos``; a document the mock refused (does not parse, too deep, a subscription) is ``rejected``.
* **gRPC** — a unary call carrying the ``x-mock-capture`` metadata entry is stored with
  ``protocol: grpc``, its request and reply as protobuf-JSON and its gRPC status code. The reply's
  ``x-mock-capture`` trailing metadata says ``queued`` or ``not-recorded`` (with the reason).
* **Event messages** — on a WebSocket or SSE subscription opened with the tag (or through a capture
  URL), the first :data:`MAX_MESSAGES_PER_SUBSCRIPTION` messages the mock delivers are stored with
  ``protocol: message``. A record a consumer reads straight from Kafka cannot be told apart from
  any other reader's, so it is not captured.

Whether a tag may be recorded at all is decided in :func:`consumer_for`, for every protocol and for
REST alike, from who is calling (:class:`apiome_mock.capture_access.CaptureCaller`, RMK-6, #7730).

A call is queued exactly like a REST one (:class:`app…ConsumerCaptureRecorder`, no I/O on the
request path) and stored after the version's redaction rules.
"""

from __future__ import annotations

import json
from typing import Any, Mapping
from uuid import UUID

from app.pact_capture import (
    CAPTURE_HEADER,
    CAPTURE_SESSION_HEADER,
    REFUSAL_REASONS,
    CaptureHeaderProblem,
    ConsumerTag,
    classify_capture_header,
)
from app.pact_field_usage import message_operation_key
from fastapi.responses import Response

from apiome_mock.capture import CAPTURE_REASON_HEADER
from apiome_mock.capture_access import CaptureCaller
from apiome_mock.consumer_capture import (
    CaptureLink,
    ConsumerCaptureRecorder,
    PendingCall,
    capture_status,
    captured_now,
)

__all__ = [
    "GRPC_CAPTURE_METADATA",
    "MAX_MESSAGES_PER_SUBSCRIPTION",
    "CaptureOutcome",
    "MessageCapture",
    "consumer_for",
    "mark_capture_outcome",
    "submit_protocol_call",
]

#: The gRPC metadata key that tags a call (metadata keys are lower case).
GRPC_CAPTURE_METADATA = CAPTURE_HEADER.lower()

#: Messages recorded per WebSocket / SSE subscription; a periodic stream repeats the same shapes.
MAX_MESSAGES_PER_SUBSCRIPTION = 20

#: Request headers never stored with a protocol capture (redaction drops them too; belt and braces).
_DROPPED_HEADERS = frozenset({"x-api-key", "authorization", "cookie"})

#: ``(status, detail)``: ``("queued", "<consumer>@<version>")``, or the ``X-Mock-Capture`` value that
#: says it was not (``not-recorded``, ``refused; reason=not-allowed``) with the reason.
CaptureOutcome = tuple[str, str]


def consumer_for(
    tag_value: str | None,
    link: CaptureLink | CaptureHeaderProblem | None = None,
    *,
    caller: CaptureCaller | None,
) -> CaptureLink | ConsumerTag | CaptureHeaderProblem | None:
    """Whether a call is to be recorded, and for whom.

    Args:
        tag_value: The ``X-Mock-Capture`` header or metadata value, if any.
        link: For a call through a capture URL, its link (or the problem with its token); it wins,
            and its token is all the permission the call needs.
        caller: Who sent the call; ``None`` may record nothing by tag.

    Returns:
        The link, the tag, a problem to report, or ``None`` (not tagged, or the proxy's own values).
    """
    if link is not None:
        return link
    classified = classify_capture_header(tag_value)
    if isinstance(classified, ConsumerTag) and (caller is None or not caller.may_record):
        return CaptureHeaderProblem("not-allowed", REFUSAL_REASONS["not-allowed"])
    return classified if isinstance(classified, (ConsumerTag, CaptureHeaderProblem)) else None


def mark_capture_outcome(response: Response, outcome: CaptureOutcome) -> None:
    """Say on an HTTP response what happened to the capture (as REST captures do)."""
    status, detail = outcome
    response.headers[CAPTURE_HEADER] = status
    if status == "queued":
        response.headers[CAPTURE_SESSION_HEADER] = detail
    else:
        response.headers[CAPTURE_REASON_HEADER] = detail


def _json_bytes(value: Any) -> bytes | None:
    return None if value is None else json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def submit_protocol_call(
    recorder: ConsumerCaptureRecorder | None,
    consumer: CaptureLink | ConsumerTag | CaptureHeaderProblem,
    *,
    version_id: UUID,
    project: str,
    version: str,
    protocol: str,
    method: str,
    path: str,
    template: str | None,
    operation_key: str | None,
    status: int,
    origin: str,
    origin_detail: str | None = None,
    scenario: str | None = None,
    request_body: Any = None,
    request_headers: Mapping[str, str] | None = None,
    response_body: Any = None,
    response_media_type: str | None = "application/json",
    api_key_id: UUID | None = None,
    client_address: str | None = None,
    policy: Mapping[str, Any] | None = None,
) -> CaptureOutcome:
    """Queue one GraphQL operation, gRPC call or event message for its consumer.

    Args:
        recorder: The recorder; ``None`` on a runtime without consumer capture.
        consumer: From :func:`consumer_for` (not ``None``).
        version_id: The mock version that served it.
        project: Project slug.
        version: Version label.
        protocol: ``graphql``, ``grpc`` or ``message``.
        method: ``POST`` / ``GET`` (GraphQL), ``GRPC``, ``MESSAGE``.
        path: ``/graphql``, ``/pkg.Service/Method`` or the channel address.
        template: The matching spec location (``None`` when nothing matched: off-spec).
        operation_key: ``graphql query GetInvoice``, ``grpc /pkg.Service/Method``, ``message <channel>``.
        status: HTTP status (GraphQL, messages: 200) or the gRPC code.
        origin: Where the answer came from (:data:`app.pact_capture.ORIGINS`).
        origin_detail: One sentence about it.
        scenario: The scenario in effect, if any.
        request_body: The request as JSON (GraphQL body, gRPC request message, message routing).
        request_headers: Request headers / metadata (credentials are never stored).
        response_body: The answer as JSON (GraphQL result, gRPC reply, message payload).
        response_media_type: The answer's content type.
        api_key_id: The caller's key, when it sent one.
        client_address: The caller's address (:attr:`CaptureCaller.bucket_address`).
        policy: The version's capture policy (its redaction rules apply); none for canonical versions.

    Returns:
        The :data:`CaptureOutcome`.
    """
    if isinstance(consumer, CaptureHeaderProblem):
        return capture_status(consumer.code), consumer.message
    if isinstance(consumer, CaptureLink):
        if consumer.version_id != version_id:
            return "not-recorded", "This capture URL belongs to another mock version."
        tag, via, link_id = consumer.tag, "url", consumer.id
    else:
        tag, via, link_id = consumer, "header", None
    if recorder is None:
        return "not-recorded", "Consumer capture is not available on this runtime."
    headers = {k: v for k, v in (request_headers or {}).items() if k.lower() not in _DROPPED_HEADERS}
    call = PendingCall(
        version_id=version_id,
        project_slug=project,
        version_label=version,
        tag=tag,
        via=via,
        link_id=link_id,
        api_key_id=api_key_id,
        captured_at=captured_now(),
        method=method,
        path=path,
        query=(),
        request_headers=headers,
        request_body=_json_bytes(request_body),
        request_media_type="application/json" if request_body is not None else None,
        status=status,
        response_headers={"content-type": response_media_type} if response_media_type else {},
        response_body=_json_bytes(response_body),
        response_media_type=response_media_type,
        path_template=template,
        operation_key=operation_key,
        origin=origin,
        origin_detail=origin_detail,
        scenario=scenario,
        mock_session=None,
        policy=dict(policy or {}),
        protocol=protocol,
        client_address=client_address,
    )
    if not recorder.submit(call):
        return "not-recorded", "Too many calls are waiting to be written; this one was not recorded."
    return "queued", tag.label


class MessageCapture:
    """Records the messages one event subscription delivers to a tagged consumer (PFX-9.8).

    Only the first :data:`MAX_MESSAGES_PER_SUBSCRIPTION` are recorded: a periodic stream repeats
    the same shapes, and the session's call cap is better spent on other channels. What the
    consumer is told at subscription time is :meth:`header_pairs`.

    Args:
        recorder: The recorder (``None`` answers ``not-recorded``).
        consumer: From :func:`consumer_for` (not ``None``).
        version_id: The mock version.
        project: Project slug.
        version: Version label.
        channel_key: The channel's key (the spec location).
        address: The channel's address (where the consumer subscribed).
        transport: ``ws``, ``sse`` or ``kafka`` (recorded in the routing details).
        api_key_id: The subscriber's key, when it sent one.
        client_address: The subscriber's address (:attr:`CaptureCaller.bucket_address`).
    """

    def __init__(
        self,
        recorder: ConsumerCaptureRecorder | None,
        consumer: CaptureLink | ConsumerTag | CaptureHeaderProblem,
        *,
        version_id: UUID,
        project: str,
        version: str,
        channel_key: str,
        address: str,
        transport: str,
        api_key_id: UUID | None = None,
        client_address: str | None = None,
    ) -> None:
        self.recorder = recorder
        self.consumer = consumer
        self.version_id = version_id
        self.project = project
        self.version = version
        self.channel_key = channel_key
        self.address = address
        self.transport = transport
        self.api_key_id = api_key_id
        self.client_address = client_address
        self.recorded = 0
        self.last: CaptureOutcome = self._precheck()

    def _precheck(self) -> CaptureOutcome:
        """What can be told before any message: the tag's problem, a foreign link, no recorder."""
        if isinstance(self.consumer, CaptureHeaderProblem):
            return capture_status(self.consumer.code), self.consumer.message
        if isinstance(self.consumer, CaptureLink) and self.consumer.version_id != self.version_id:
            return "not-recorded", "This capture URL belongs to another mock version."
        if self.recorder is None:
            return "not-recorded", "Consumer capture is not available on this runtime."
        tag = self.consumer.tag if isinstance(self.consumer, CaptureLink) else self.consumer
        return "queued", tag.label

    @property
    def active(self) -> bool:
        """Whether messages are still being recorded."""
        return self.last[0] == "queued" and self.recorded < MAX_MESSAGES_PER_SUBSCRIPTION

    def header_pairs(self) -> list[tuple[str, str]]:
        """The ``X-Mock-Capture`` headers for the subscription's opening response."""
        status, detail = self.last
        name = CAPTURE_SESSION_HEADER if status == "queued" else CAPTURE_REASON_HEADER
        return [(CAPTURE_HEADER, status), (name, detail)]

    def record(
        self,
        message_name: str,
        payload: Any,
        *,
        media_type: str | None = "application/json",
        scenario: str | None = None,
    ) -> None:
        """Queue one delivered message (a no-op once :attr:`active` is false)."""
        if not self.active:
            return
        self.recorded += 1
        self.last = submit_protocol_call(
            self.recorder,
            self.consumer,
            version_id=self.version_id,
            project=self.project,
            version=self.version,
            protocol="message",
            method="MESSAGE",
            path=self.address,
            template=self.channel_key,
            operation_key=message_operation_key(self.channel_key),
            status=200,
            origin="scenario" if scenario else "spec",
            origin_detail=f"Delivered over {self.transport}.",
            scenario=scenario,
            request_body={"channel": self.address, "message": message_name, "transport": self.transport},
            response_body=payload,
            response_media_type=media_type or "application/json",
            api_key_id=self.api_key_id,
            client_address=self.client_address,
        )
