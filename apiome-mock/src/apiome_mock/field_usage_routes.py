"""Field-usage reports and the browser recorder on the hosted mock — PFX-9.8 (#7326).

``POST /{tenant}/{project}/{version}/__capture__/field-usage``
    One report of which response fields a consumer read (:func:`app.pact_field_usage.parse_report`
    gives the shape). The consumer is named exactly as for a captured call: the ``X-Mock-Capture``
    header, a ``capture`` member in the body (for a ``text/plain`` post with no pre-flight), or a
    private capture URL (``…/~capture/{token}/__capture__/field-usage``). A ``method`` + ``path``
    item is resolved to the spec's path template here; ``graphql`` and ``operation`` items name
    their operation themselves.

    ``202`` with ``accepted`` and ``refused`` (each refused item with its index and reason) when at
    least one item was queued; ``422`` with the same body when none was; ``400`` when the report is
    not tagged or not JSON; ``403`` when the caller may not record (as for a captured call, RMK-6,
    #7730: an API key of the workspace, an allow-listed address or a capture URL); ``404`` / ``503``
    as the version's other mock routes answer for access.
    Items are queued and written with the next capture flush; a report for a consumer version with
    no captured call is counted on the workspace (``usage-without-session``), never stored.

``GET /{tenant}/{project}/{version}/__capture__/recorder.js``
    The browser recorder (:data:`app.pact_field_usage_recorder.RECORDER_JS`).

Both answer cross-origin requests (``Access-Control-Allow-Origin: *``): a report carries field
paths only — no values, no credentials — and the recorder runs on the consumer's own origin.
"""

from __future__ import annotations

import json
from typing import Any

from app.pact_capture import CAPTURE_HEADER, CAPTURE_REFUSED, CaptureHeaderProblem, ConsumerTag
from app.pact_field_usage import http_operation_key, parse_report
from app.pact_field_usage_recorder import RECORDER_JS
from fastapi.responses import JSONResponse, Response
from psycopg_pool import AsyncConnectionPool
from starlette.requests import Request

from apiome_mock.api_key import ValidatedApiKey
from apiome_mock.capture_access import CaptureCaller
from apiome_mock.consumer_capture import CaptureLink, ConsumerCaptureRecorder, PendingUsage, captured_now
from apiome_mock.problems import bad_request, mock_disabled, not_found
from apiome_mock.protocol_capture import consumer_for
from apiome_mock.spec_loader import _fetch_access_row, access_status_from_row
from apiome_mock.tenant_limits import TenantLimits

__all__ = ["CORS_HEADERS", "MAX_REPORT_BYTES", "handle_field_usage_report", "recorder_script", "preflight"]

#: Largest report body read.
MAX_REPORT_BYTES = 256 * 1024

#: Sent on every answer of these two routes.
CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "content-type, x-mock-capture, x-api-key",
    "Access-Control-Max-Age": "600",
}


def _with_cors(response: Response) -> Response:
    response.headers.update(CORS_HEADERS)
    return response


def preflight() -> Response:
    """Answer a CORS pre-flight for either route."""
    return _with_cors(Response(status_code=204))


def recorder_script() -> Response:
    """The browser recorder script."""
    return _with_cors(
        Response(
            RECORDER_JS,
            media_type="application/javascript; charset=utf-8",
            headers={"Cache-Control": "public, max-age=3600"},
        )
    )


def _tag(
    request: Request, body: Any, link: CaptureLink | CaptureHeaderProblem | None, caller: CaptureCaller
) -> CaptureLink | ConsumerTag | CaptureHeaderProblem | None:
    """The consumer a report is for: the capture URL's link, the header's tag, or the body's ``capture``."""
    value = request.headers.get(CAPTURE_HEADER)
    if value is None and isinstance(body, dict) and isinstance(body.get("capture"), str):
        value = body["capture"]
    return consumer_for(value, link, caller=caller)


async def handle_field_usage_report(
    request: Request,
    *,
    tenant: str,
    project: str,
    version: str,
    pool: AsyncConnectionPool,
    api_key: ValidatedApiKey | None,
    recorder: ConsumerCaptureRecorder | None,
    resolve_templates: Any,
    capture_link: CaptureLink | CaptureHeaderProblem | None = None,
    limits: TenantLimits | None = None,
) -> Response:
    """Answer ``POST …/__capture__/field-usage``.

    Args:
        request: The request.
        tenant: Tenant slug.
        project: Project slug.
        version: Version label.
        pool: Database pool (the cached access row only; nothing is written on the request path).
        api_key: The caller's validated key, if any (a private draft needs it).
        recorder: The capture recorder; ``None`` answers 503.
        resolve_templates: ``async (method, path) -> template | None`` over the version's REST spec,
            or ``None`` when the version has none (then ``method`` + ``path`` items are refused).
        capture_link: For a report through a capture URL, its link or the problem with its token.
        limits: The tenant's limits, which hold the capture allow-list; ``None`` allows no address.

    Returns:
        The answer (always with CORS headers).
    """
    instance = request.url.path
    raw = await request.body()
    if len(raw) > MAX_REPORT_BYTES:
        return _with_cors(bad_request(f"A report may be at most {MAX_REPORT_BYTES} bytes.", instance=instance))
    try:
        body = json.loads(raw or b"null")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _with_cors(bad_request("The report is not JSON.", instance=instance))

    consumer = _tag(request, body, capture_link, CaptureCaller.of(request, api_key=api_key, limits=limits))
    if consumer is None:
        return _with_cors(
            bad_request(
                "Name the consumer with X-Mock-Capture: <consumer>@<version>, a 'capture' member, or a capture URL.",
                instance=instance,
            )
        )
    if isinstance(consumer, CaptureHeaderProblem) and consumer.code != "not-allowed":
        return _with_cors(bad_request(consumer.message, instance=instance))

    row = await _fetch_access_row(pool, tenant=tenant, project=project, version=version)
    access = access_status_from_row(row, tenant=tenant, api_key=api_key)
    if access == "disabled":
        return _with_cors(mock_disabled(f"Mock is disabled for {tenant}/{project}/{version}.", instance=instance))
    if access != "ok" or row is None:
        return _with_cors(not_found(f"No published spec for {tenant}/{project}/{version}.", instance=instance))
    if isinstance(consumer, CaptureHeaderProblem):
        return _with_cors(
            JSONResponse(
                {"status": "refused", "reason": consumer.message},
                status_code=403,
                headers={CAPTURE_HEADER: CAPTURE_REFUSED},
            )
        )
    version_id = row["version_id"]
    if isinstance(consumer, CaptureLink):
        if consumer.version_id != version_id:
            return _with_cors(bad_request("This capture URL belongs to another mock version.", instance=instance))
        tag = consumer.tag
    else:
        tag = consumer
    if recorder is None:
        return _with_cors(
            JSONResponse({"status": "not-recorded", "reason": "Consumer capture is not available."}, status_code=503)
        )

    report = parse_report(body)
    refused = list(report.problems)
    accepted = 0
    now = captured_now()
    for item in report.items:
        operation = item.operation
        if operation is None:
            template = await resolve_templates(item.method, item.path) if resolve_templates is not None else None
            if template is None:
                refused.append(
                    {
                        "index": item.index,
                        "reason": f"{item.method} {item.path} matches no operation of this version's spec; "
                        "name the operation instead.",
                    }
                )
                continue
            operation = http_operation_key(str(item.method), template)
        usage = PendingUsage(
            version_id=version_id,
            tag=tag,
            operation=operation,
            paths=item.read,
            source=report.source,
            reported_at=now,
        )
        if recorder.submit_usage(usage):
            accepted += 1
        else:
            refused.append(
                {"index": item.index, "reason": "Too many reports are waiting to be written; send it again."}
            )
    answer = {
        "status": "queued" if accepted else "not-recorded",
        "session": tag.label,
        "accepted": accepted,
        "refused": refused,
    }
    return _with_cors(JSONResponse(answer, status_code=202 if accepted else 422))
