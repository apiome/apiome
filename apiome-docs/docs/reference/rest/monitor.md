---
title: "Monitor"
description: "REST endpoints tagged monitor: 2 operations."
sidebar_position: 67
tags: [rest, reference]
generated: apiome-rest/scripts/generate_rest_reference_docs.py
---

<!-- GENERATED FILE — do not edit by hand.
     Regenerate with: cd apiome-rest && uv run python scripts/generate_rest_reference_docs.py -->

Generated from `apiome-rest/openapi.yaml` (API version **1.805.0**) — do not edit by hand. How to authenticate is on the [REST API reference](./index.mdx#authentication).

Tag: `monitor` · 2 operations

## `GET /v1/monitor/session` {#get-monitor-session-v1-monitor-session-get}

**Check a monitor session**

Return the presented monitor session's subject and expiry.

The session is read from the ``monitor_session`` cookie or the ``X-Monitor-Session`` header.
Works with PostgreSQL stopped.

Args:
    claims: The verified session (dependency).

Returns:
    The session's subject and expiry.

Operation id: `get_monitor_session_v1_monitor_session_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `X-Monitor-Session` | header | string or null | no | Header parameter: X Monitor Session. |
| `monitor_session` | cookie | string or null | no | Cookie parameter: monitor session. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for check a monitor session. | `application/json` [`MonitorSessionView`](#schema-monitorsessionview) |
| 401 | No monitor session | — |
| 403 | Forged, expired, signed out, or not a monitor session | — |
| 404 | The monitor site is off (MONITOR_PASSWORD unset) | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `DELETE /v1/monitor/session` {#delete-monitor-session-v1-monitor-session-delete}

**Sign a monitor session out**

Sign the presented monitor session out, at once and on the server.

Its token id goes on the sign-out list in this process's memory and in PostgreSQL (later, if
PostgreSQL is down). Signing out a session that is already signed out is not an error.

Args:
    token: The ``monitor_session`` cookie or ``X-Monitor-Session`` header (dependency).

Returns:
    Whether a session was signed out, and whether PostgreSQL has it.

Raises:
    HTTPException: ``401`` when no session is presented.

Operation id: `delete_monitor_session_v1_monitor_session_delete`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `X-Monitor-Session` | header | string or null | no | Header parameter: X Monitor Session. |
| `monitor_session` | cookie | string or null | no | Cookie parameter: monitor session. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for sign a monitor session out. | `application/json` [`MonitorSignOutResult`](#schema-monitorsignoutresult) |
| 401 | No monitor session | — |
| 404 | The monitor site is off (MONITOR_PASSWORD unset) | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## Schemas used {#schemas-used}

### `HTTPValidationError` {#schema-httpvalidationerror}

Validation error response emitted when request data fails schema checks.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `detail` | array of `ValidationError` | no | Detail. |

### `MonitorSessionView` {#schema-monitorsessionview}

A valid monitor session.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `subject` | string | yes | Always `monitor`. |
| `expires_at` | string (date-time) | yes | When the session ends by itself. |

### `MonitorSignOutResult` {#schema-monitorsignoutresult}

What signing out did.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `signed_out` | boolean | yes | Whether a session was signed out (`false`: the token was no session). |
| `database` | boolean | yes | Whether PostgreSQL has the sign-out too. `false` while PostgreSQL is down: the sign-out holds in this process and is written once PostgreSQL answers. |
