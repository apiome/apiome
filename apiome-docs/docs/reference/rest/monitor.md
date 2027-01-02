---
title: "Monitor"
description: "REST endpoints tagged monitor: 8 operations."
sidebar_position: 67
tags: [rest, reference]
generated: apiome-rest/scripts/generate_rest_reference_docs.py
---

<!-- GENERATED FILE — do not edit by hand.
     Regenerate with: cd apiome-rest && uv run python scripts/generate_rest_reference_docs.py -->

Generated from `apiome-rest/openapi.yaml` (API version **1.821.0**) — do not edit by hand. How to authenticate is on the [REST API reference](./index.mdx#authentication).

Tag: `monitor` · 8 operations

## `GET /v1/monitor/batch` {#get-monitor-batch-v1-monitor-batch-get}

**Read the panels in view**

Read several panels over one time range, in one request.

Each panel answers on its own, in the order asked for: a panel whose source did not answer is
`unavailable` and the others are unaffected; a name that is no panel is `unavailable` too. A
panel still unanswered after twice the time limit of a query is `unavailable`; one that reads
PostgreSQL (`timeline`, and the track record), after 2 seconds.

Operation id: `get_monitor_batch_v1_monitor_batch_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `panel` | query | array of string | yes | A panel's name; repeat it for each panel in view. |
| `range` | query | string or null | no | A named range that ends now: 1h, 6h, 24h, 7d, 30d. Default `6h`. |
| `start` | query | string (date-time) or null | no | Start of a zoomed range (ISO 8601 or epoch seconds). Give `end` too, and no `range`. |
| `end` | query | string (date-time) or null | no | End of a zoomed range. A time after now is now. |
| `compare` | query | boolean | no | Also return the period of the same length before the range. |
| `X-Monitor-Session` | header | string or null | no | Header parameter: X Monitor Session. |
| `monitor_session` | cookie | string or null | no | Cookie parameter: monitor session. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for read the panels in view. | `application/json` [`MonitorBatchAnswer`](#schema-monitorbatchanswer) |
| 401 | No monitor session | — |
| 403 | Forged, expired, signed out, or not a monitor session | — |
| 404 | The monitor site is off (MONITOR_PASSWORD unset) | — |
| 422 | The time range cannot be answered | — |

## `GET /v1/monitor/events/{panel}` {#get-monitor-events-v1-monitor-events-panel-get}

**Read an events panel**

Read the events of a named panel in the time range, oldest first.

`timeline` is the operations timeline: deploys, changes and threshold marks, with the notes
administrators added. It is read from PostgreSQL, and is `unavailable` while that is down.

Operation id: `get_monitor_events_v1_monitor_events__panel__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `panel` | path | string | yes | The panel's name, as `GET /v1/monitor/panels` lists it. |
| `range` | query | string or null | no | A named range that ends now: 1h, 6h, 24h, 7d, 30d. Default `6h`. |
| `start` | query | string (date-time) or null | no | Start of a zoomed range (ISO 8601 or epoch seconds). Give `end` too, and no `range`. |
| `end` | query | string (date-time) or null | no | End of a zoomed range. A time after now is now. |
| `compare` | query | boolean | no | Also return the period of the same length before the range. |
| `X-Monitor-Session` | header | string or null | no | Header parameter: X Monitor Session. |
| `monitor_session` | cookie | string or null | no | Cookie parameter: monitor session. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for read an events panel. | `application/json` [`MonitorPanelAnswer`](#schema-monitorpanelanswer) |
| 401 | No monitor session | — |
| 403 | Forged, expired, signed out, or not a monitor session | — |
| 404 | The monitor site is off (MONITOR_PASSWORD unset), or no panel of this kind has this name | — |
| 422 | The time range cannot be answered | — |

## `GET /v1/monitor/heatmap/{panel}` {#get-monitor-heatmap-v1-monitor-heatmap-panel-get}

**Read a heatmap panel**

Read the counts per time and bucket of a named heatmap panel. `compare` changes nothing here.

Operation id: `get_monitor_heatmap_v1_monitor_heatmap__panel__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `panel` | path | string | yes | The panel's name, as `GET /v1/monitor/panels` lists it. |
| `range` | query | string or null | no | A named range that ends now: 1h, 6h, 24h, 7d, 30d. Default `6h`. |
| `start` | query | string (date-time) or null | no | Start of a zoomed range (ISO 8601 or epoch seconds). Give `end` too, and no `range`. |
| `end` | query | string (date-time) or null | no | End of a zoomed range. A time after now is now. |
| `compare` | query | boolean | no | Also return the period of the same length before the range. |
| `X-Monitor-Session` | header | string or null | no | Header parameter: X Monitor Session. |
| `monitor_session` | cookie | string or null | no | Cookie parameter: monitor session. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for read a heatmap panel. | `application/json` [`MonitorPanelAnswer`](#schema-monitorpanelanswer) |
| 401 | No monitor session | — |
| 403 | Forged, expired, signed out, or not a monitor session | — |
| 404 | The monitor site is off (MONITOR_PASSWORD unset), or no panel of this kind has this name | — |
| 422 | The time range cannot be answered | — |

## `GET /v1/monitor/panels` {#list-monitor-panels-v1-monitor-panels-get}

**List the dashboard's panels**

List every panel a caller can ask for, with how it is drawn, and the ranges.

A panel's query is never part of the answer.

Operation id: `list_monitor_panels_v1_monitor_panels_get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `X-Monitor-Session` | header | string or null | no | Header parameter: X Monitor Session. |
| `monitor_session` | cookie | string or null | no | Cookie parameter: monitor session. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for list the dashboard's panels. | `application/json` [`MonitorPanelList`](#schema-monitorpanellist) |
| 401 | No monitor session | — |
| 403 | Forged, expired, signed out, or not a monitor session | — |
| 404 | The monitor site is off (MONITOR_PASSWORD unset) | — |
| 422 | Validation Error | `application/json` [`HTTPValidationError`](#schema-httpvalidationerror) |

## `GET /v1/monitor/series/{panel}` {#get-monitor-series-v1-monitor-series-panel-get}

**Read a series panel**

Read the lines, stack or health strip of a named panel over a time range.

The step is chosen from the range, so a series has about 300 points at most. A time without a
reading is ``null``.

Operation id: `get_monitor_series_v1_monitor_series__panel__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `panel` | path | string | yes | The panel's name, as `GET /v1/monitor/panels` lists it. |
| `range` | query | string or null | no | A named range that ends now: 1h, 6h, 24h, 7d, 30d. Default `6h`. |
| `start` | query | string (date-time) or null | no | Start of a zoomed range (ISO 8601 or epoch seconds). Give `end` too, and no `range`. |
| `end` | query | string (date-time) or null | no | End of a zoomed range. A time after now is now. |
| `compare` | query | boolean | no | Also return the period of the same length before the range. |
| `X-Monitor-Session` | header | string or null | no | Header parameter: X Monitor Session. |
| `monitor_session` | cookie | string or null | no | Cookie parameter: monitor session. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for read a series panel. | `application/json` [`MonitorPanelAnswer`](#schema-monitorpanelanswer) |
| 401 | No monitor session | — |
| 403 | Forged, expired, signed out, or not a monitor session | — |
| 404 | The monitor site is off (MONITOR_PASSWORD unset), or no panel of this kind has this name | — |
| 422 | The time range cannot be answered | — |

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

## `GET /v1/monitor/table/{panel}` {#get-monitor-table-v1-monitor-table-panel-get}

**Read a table panel**

Read the rows of a named table panel, worked out over the time range as a whole.

`backups` has no range: it is always today and the 29 nights before it (UTC days), one row a night.
`state` is `taken` (a full backup was made; the row has its size and how long it took), `missed`
(the night is over and none was) or `none` (before the first backup, or today with none yet).
`restore` is the last practised restore. It is read from the backup directory, and is
`unavailable` when none is set or it cannot be read.

`track_record`, `days_on_target`, `deploys_per_week` and `incidents` have no range either: they are
always the last 90 days. They are read from PostgreSQL, and are `unavailable` while that is down.

Operation id: `get_monitor_table_v1_monitor_table__panel__get`

**Parameters**

| Name | In | Type | Required | Description |
| --- | --- | --- | --- | --- |
| `panel` | path | string | yes | The panel's name, as `GET /v1/monitor/panels` lists it. |
| `range` | query | string or null | no | A named range that ends now: 1h, 6h, 24h, 7d, 30d. Default `6h`. |
| `start` | query | string (date-time) or null | no | Start of a zoomed range (ISO 8601 or epoch seconds). Give `end` too, and no `range`. |
| `end` | query | string (date-time) or null | no | End of a zoomed range. A time after now is now. |
| `compare` | query | boolean | no | Also return the period of the same length before the range. |
| `X-Monitor-Session` | header | string or null | no | Header parameter: X Monitor Session. |
| `monitor_session` | cookie | string or null | no | Cookie parameter: monitor session. |

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | Successful response for read a table panel. | `application/json` [`MonitorPanelAnswer`](#schema-monitorpanelanswer) |
| 401 | No monitor session | — |
| 403 | Forged, expired, signed out, or not a monitor session | — |
| 404 | The monitor site is off (MONITOR_PASSWORD unset), or no panel of this kind has this name | — |
| 422 | The time range cannot be answered | — |

## Schemas used {#schemas-used}

### `HTTPValidationError` {#schema-httpvalidationerror}

Validation error response emitted when request data fails schema checks.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `detail` | array of `ValidationError` | no | Detail. |

### `MonitorBatchAnswer` {#schema-monitorbatchanswer}

The panels of one batch request, in the order asked for.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `panels` | array of [`MonitorPanelAnswer`](#schema-monitorpanelanswer) | yes | Panels. |

### `MonitorPanelAnswer` {#schema-monitorpanelanswer}

One panel's answer. The fields after `step` depend on `kind`.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `panel` | string | yes | The name asked for. |
| `kind` | string | yes | `series`, `heatmap`, `table`, `events`; `unknown` for a name that is no panel. |
| `status` | string | yes | `ok`; `no_data`: the range holds no reading; `unavailable`: the panel's source did not answer (`detail` says which). |
| `detail` | string or null | no | With `unavailable`: why, in words. |
| `title` | string or null | no | Title. |
| `unit` | string or null | no | Unit. |
| `start` | integer or null | no | The first time of the grid, in epoch milliseconds. |
| `end` | integer or null | no | The last time of the grid: the step in progress. |
| `step` | integer or null | no | Milliseconds between two times, chosen from the range. |
| `chart` | string or null | no | Chart. |
| `limit` | `MonitorLimit` or null | no | Limit. |
| `previous_offset` | integer or null | no | With `compare`: how many milliseconds earlier the period before is. |
| `stopped_at` | integer or null | no | `series` fed by PostgreSQL, while PostgreSQL cannot be reached: its last reading, in epoch milliseconds. Every value after it is `null`. |
| `counted_at` | integer or null | no | Product use, counted once an hour: when the last good count was made, in epoch milliseconds. |
| `old` | boolean or null | no | Product use: a run has failed since the last good count, or the next one is overdue. The numbers are still that count's. |
| `of` | number or null | no | `active_workspaces_did`: how many workspaces were active, which each row's share is of. Absent when that is too few to say. |
| `times` | array of integer or null | no | `series`, `heatmap`: the times, in epoch milliseconds. |
| `series` | array of `MonitorSeries` or null | no | `series`: the series. |
| `uppers` | array of number or null | no | `heatmap`: each bucket's upper bound, ascending. |
| `counts` | array of array of number or null or null | no | `heatmap`: `counts[time][bucket]`; a `null` column is a gap. |
| `over` | array of number or null or null | no | `heatmap`: per time, the count above the last upper bound. |
| `columns` | array of `MonitorColumn` or null | no | `table`: the columns. |
| `rows` | array of `MonitorRow` or null | no | `table`: the rows. |
| `events` | array of `MonitorEvent` or null | no | `events`: the events, oldest first. |
| `restore` | `MonitorRestore` or null | no | `backups`: the last practised restore; absent when none was ever practised. |

### `MonitorPanelList` {#schema-monitorpanellist}

The panels and the ranges.

| Property | Type | Required | Description |
| --- | --- | --- | --- |
| `panels` | array of `MonitorPanelInfo` | yes | Panels. |
| `ranges` | array of string | yes | The named ranges, shortest first. |
| `default_range` | string | yes | Default Range. |
| `max_points` | integer | yes | About the most points a series has, whatever the range. |
| `retention_days` | integer | yes | Days of history kept; a range may not start before it. |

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
