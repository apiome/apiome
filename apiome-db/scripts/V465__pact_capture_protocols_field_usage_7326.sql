-- Field usage and other protocols — PFX-9.8 (#7326).
--
-- Two additions to the PFX-9.1 consumer capture store (V461):
--
--   * `mock_consumer_capture_call.protocol` — the hosted mock now records GraphQL operations, gRPC
--     calls and event-channel messages for a consumer as well as REST calls, and the pact
--     generation engine turns each into the matching pact kind (GraphQL over HTTP, a protobuf
--     plugin `Synchronous/Messages` interaction, an `Asynchronous/Messages` interaction). A gRPC
--     call stores its gRPC status code (0–16), so the status check now depends on the protocol.
--     Existing rows are REST calls (`http`, the default).
--   * `mock_consumer_capture_field_usage` — which response fields a consumer actually read, per
--     operation of a capture session, as reported by the opt-in field-usage hook of the SDK's npm
--     package or the mock's browser recorder (`POST …/__capture__/field-usage`). Reports are
--     merged: `paths` is the union of every report for the operation. "Only what was read" is
--     offered for a session only when it has at least one row here.
--
-- Rules kept by the database:
--
--   1. **Nothing crosses a tenant.** A usage row carries `tenant_id` and goes with the tenant; it
--      goes with its session (and so with its version).
--   2. **Bounded.** One row per session and operation; at most 500 read paths per row (the mock
--      refuses more with a reason); every row has `expires_at` from the tenant's retention.
--   3. **Known values only.** `protocol` is one of `http`, `graphql`, `grpc`, `message`; `source`
--      is `sdk`, `browser` or `api`.
--
-- Online: one column with a constant default (no rewrite), one CHECK swapped, one new table.
--
-- Rollback notes:
--   DROP TABLE IF EXISTS apiome.mock_consumer_capture_field_usage;
--   ALTER TABLE apiome.mock_consumer_capture_call DROP CONSTRAINT IF EXISTS mock_consumer_capture_call_status_check;
--   DELETE FROM apiome.mock_consumer_capture_call WHERE protocol <> 'http';
--   ALTER TABLE apiome.mock_consumer_capture_call ADD CONSTRAINT mock_consumer_capture_call_status_check
--     CHECK (status >= 100 AND status < 600);
--   ALTER TABLE apiome.mock_consumer_capture_call DROP COLUMN IF EXISTS protocol;

SET search_path TO apiome, public;

ALTER TABLE mock_consumer_capture_call
    ADD COLUMN IF NOT EXISTS protocol VARCHAR(8) NOT NULL DEFAULT 'http';

ALTER TABLE mock_consumer_capture_call
    DROP CONSTRAINT IF EXISTS mock_consumer_capture_call_protocol_check;
ALTER TABLE mock_consumer_capture_call
    ADD CONSTRAINT mock_consumer_capture_call_protocol_check
        CHECK (protocol IN ('http', 'graphql', 'grpc', 'message'));

ALTER TABLE mock_consumer_capture_call
    DROP CONSTRAINT IF EXISTS mock_consumer_capture_call_status_check;
ALTER TABLE mock_consumer_capture_call
    ADD CONSTRAINT mock_consumer_capture_call_status_check
        CHECK (
            (protocol = 'grpc' AND status BETWEEN 0 AND 16)
            OR (protocol <> 'grpc' AND status >= 100 AND status < 600)
        );

COMMENT ON COLUMN mock_consumer_capture_call.protocol IS
    'What the consumer called: http (REST), graphql, grpc (status is the gRPC code) or message (an event delivered on a channel) — PFX-9.8, #7326';

CREATE TABLE IF NOT EXISTS mock_consumer_capture_field_usage (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_id UUID NOT NULL REFERENCES mock_consumer_capture_session(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,

    operation TEXT NOT NULL
        CONSTRAINT mock_consumer_capture_field_usage_operation_check CHECK (length(operation) BETWEEN 1 AND 500),
    paths JSONB NOT NULL DEFAULT '[]'::jsonb
        CONSTRAINT mock_consumer_capture_field_usage_paths_check
            CHECK (jsonb_typeof(paths) = 'array' AND jsonb_array_length(paths) <= 500),
    reports INTEGER NOT NULL DEFAULT 1
        CONSTRAINT mock_consumer_capture_field_usage_reports_check CHECK (reports >= 1),
    source VARCHAR(16) NOT NULL
        CONSTRAINT mock_consumer_capture_field_usage_source_check CHECK (source IN ('sdk', 'browser', 'api')),

    first_reported_at TIMESTAMP WITH TIME ZONE NOT NULL,
    last_reported_at TIMESTAMP WITH TIME ZONE NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,

    CONSTRAINT mock_consumer_capture_field_usage_key UNIQUE (session_id, operation)
);

CREATE INDEX IF NOT EXISTS idx_mock_consumer_capture_field_usage_tenant
    ON mock_consumer_capture_field_usage (tenant_id);
CREATE INDEX IF NOT EXISTS idx_mock_consumer_capture_field_usage_expires
    ON mock_consumer_capture_field_usage (expires_at);

COMMENT ON TABLE mock_consumer_capture_field_usage IS
    'Response fields a consumer reported reading, per operation of a capture session (PFX-9.8, #7326)';
COMMENT ON COLUMN mock_consumer_capture_field_usage.operation IS
    'The interaction key: "GET /invoices/{id}", "graphql query GetInvoice", "grpc /billing.Invoices/Get" or "message invoice-created"';
COMMENT ON COLUMN mock_consumer_capture_field_usage.paths IS
    'Union of the Pact paths read ($.id, $.items[*].amount) across every report for the operation';
