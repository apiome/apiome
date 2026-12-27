-- A role for apiome-mcp and one for apiome-mock (REL-17, #8107; the second slice of #7788).
--
-- Both answer calls from the internet, and both signed in as the owner of every table, in the Compose
-- deployment the database's superuser. This script creates apiome_mcp and apiome_mock, which may do
-- what their service's statements need and nothing else.
--
-- * The roles have no password and cannot sign in (NOLOGIN) until an operator turns that on. See
--   "The database roles of MCP and the mock" in docs/runbooks/PRODUCTION_DEPLOY.md (section 4.9).
--   Until then both services keep the role they have, and say so in their log at each start.
-- * Each grant is the least with which every statement of the service runs. Tables are granted column
--   by column. A table granted whole is read as a whole row, by its position (ctid), or in every
--   column: is_listed() (V507) takes whole rows of versions, projects and tenants, so a column added to
--   one of those three later is readable, and must be, or every listing would be refused.
-- * No sequences, no default privileges: a table created later is closed. The functions both call run
--   with the caller's rights, so what those read and write is in the lists too.
-- * A statement may run for 30 seconds. The services set the same limit themselves; this one also holds
--   for a session opened with the role's password by anything else.
-- * LISTEN needs no grant.
--
-- Running it again, or on a server where the roles exist (roles belong to the server, not to one
-- database), first takes back every grant they have in this schema, then grants the lists below.
-- Their passwords and LOGIN are left as they are.
--
-- A later migration that DROPs and re-creates one of these relations, or a new statement that needs
-- another right, must GRANT again. tests/test_database_role_db.py of apiome-mcp and of apiome-mock
-- check every statement in the source as the role and fail when a grant is missing.
--
-- Needs CREATEROLE (or a superuser) when a role does not exist yet.
--
-- Lock impact: catalog changes only; no table is locked or rewritten.
--
-- Rollback notes (point the services at another role first; DROP ROLE needs every database rolled back):
--   DROP OWNED BY apiome_mcp, apiome_mock; DROP ROLE apiome_mcp, apiome_mock;

DO $$
DECLARE
  v_role text;
BEGIN
  FOREACH v_role IN ARRAY ARRAY['apiome_mcp', 'apiome_mock'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = v_role) THEN
      BEGIN
        EXECUTE format('CREATE ROLE %I NOLOGIN', v_role);
      EXCEPTION WHEN duplicate_object OR unique_violation THEN
        NULL; -- Another database of this server was migrated at the same moment.
      END;
    END IF;
  END LOOP;
END
$$;

ALTER ROLE apiome_mcp SET statement_timeout = '30s';
ALTER ROLE apiome_mock SET statement_timeout = '30s';

REVOKE ALL ON SCHEMA apiome FROM apiome_mcp, apiome_mock;
REVOKE ALL ON ALL TABLES IN SCHEMA apiome FROM apiome_mcp, apiome_mock;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA apiome FROM apiome_mcp, apiome_mock;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA apiome FROM apiome_mcp, apiome_mock;

GRANT USAGE ON SCHEMA apiome TO apiome_mcp, apiome_mock;

-- =================================================================================================
-- apiome-mcp
-- =================================================================================================

-- Whole tables: is_listed() and its kin (V507) take whole rows of the first three.
GRANT SELECT ON apiome.tenants TO apiome_mcp;
GRANT SELECT ON apiome.projects TO apiome_mcp;
GRANT SELECT ON apiome.versions TO apiome_mcp;

-- What a version holds.
GRANT SELECT (id, class_id, property_id, name, description, data, parent_id)
  ON apiome.class_properties TO apiome_mcp;
GRANT SELECT (id, version_id, name, description, schema, enabled, deleted_at) ON apiome.classes TO apiome_mcp;
GRANT SELECT ON apiome.mcp_project_listing TO apiome_mcp;
GRANT SELECT ON apiome.mcp_v_public_specs TO apiome_mcp;
GRANT SELECT (id, component_id, revision, canonical_payload)
  ON apiome.operational_component_revisions TO apiome_mcp;
GRANT SELECT (id, name, kind) ON apiome.operational_components TO apiome_mcp;
GRANT SELECT (id, version_path_id, operation) ON apiome.path_operation TO apiome_mcp;
GRANT SELECT (id, path_operation_id, summary, description, operation_id, metadata)
  ON apiome.path_operation_description TO apiome_mcp;
GRANT SELECT (path_operation_id, shared_path_parameter_id)
  ON apiome.path_operation_parameter_link TO apiome_mcp;
GRANT SELECT (path_operation_id, shared_path_request_body_id)
  ON apiome.path_operation_request_body_link TO apiome_mcp;
GRANT SELECT (path_operation_id, shared_path_response_id) ON apiome.path_operation_response_link TO apiome_mcp;
GRANT SELECT (id, name, data) ON apiome.properties TO apiome_mcp;
GRANT SELECT (id, name, in_location, summary, description, data) ON apiome.shared_path_parameter TO apiome_mcp;
GRANT SELECT (id, name, description, required) ON apiome.shared_path_request_body TO apiome_mcp;
GRANT SELECT ON apiome.shared_path_request_body_content TO apiome_mcp;
GRANT SELECT (id, status_code, description, data, class_id, inline_schema)
  ON apiome.shared_path_response TO apiome_mcp;
GRANT SELECT ON apiome.shared_path_response_content TO apiome_mcp;
GRANT SELECT (version_id, component_revision_id, local_name, deleted_at)
  ON apiome.version_component_pins TO apiome_mcp;
GRANT SELECT (id, version_id, pathname, metadata) ON apiome.version_path TO apiome_mcp;
GRANT SELECT (version_id, scheme_name, scheme_type, in_location, param_name, description)
  ON apiome.version_security_scheme TO apiome_mcp;
GRANT SELECT ON apiome.version_server TO apiome_mcp;
GRANT SELECT (project_id, version_id, name, updated_at) ON apiome.version_tags TO apiome_mcp;

-- Keys and policies. An agent key and an MCP key are told by their hash.
GRANT SELECT (id, key_hash, prefix, label, tenant_id, scope_json, expires_at, revoked_at, last_used_at,
  capability_mode, enabled_tools), UPDATE (revoked_at, last_used_at)
  ON apiome.mcp_api_keys TO apiome_mcp;
GRANT SELECT (id, tenant_id, key_hash, key_prefix, last_used_at, expires_at, enabled, deleted_at, kind,
  toolset_id, tool_allowlist), UPDATE (last_used_at)
  ON apiome.api_keys TO apiome_mcp;
GRANT SELECT (tenant_id, default_mode, allow_anonymous_mcp) ON apiome.tenant_mcp_policies TO apiome_mcp;
GRANT SELECT (tenant_id, tool_id, in_ceiling, default_enabled, anonymous_enabled)
  ON apiome.tenant_mcp_policy_tools TO apiome_mcp;

-- Agent toolsets, and the customer credentials a call to their API is made with.
GRANT SELECT (id, tenant_id, version_id, enabled, target, updated_at, body_capture_rate, body_capture_until,
  description_enrichment)
  ON apiome.agent_toolsets TO apiome_mcp;
GRANT SELECT (toolset_id, operation_key, tool_name, write_op, enabled)
  ON apiome.agent_toolset_tools TO apiome_mcp;
GRANT SELECT (toolset_id, operation_key, target_key, status, accepted_description)
  ON apiome.agent_toolset_enrichments TO apiome_mcp;
GRANT SELECT (id, tenant_id, toolset_id, server_url, kind, api_key_in, api_key_name, encrypted_secret,
  key_version)
  ON apiome.upstream_credentials TO apiome_mcp;

-- Quotas.
GRANT SELECT (id, license_type, seats) ON apiome.licenses TO apiome_mcp;
GRANT SELECT (tenant_id, license_id) ON apiome.tenant_licenses TO apiome_mcp;

-- What it writes: audit and usage rows, their daily rollups, and their deletion past the retention.
GRANT SELECT (id, at), INSERT (key_id, tool, spec_id, at, success, error), DELETE
  ON apiome.mcp_access_audit TO apiome_mcp;
GRANT SELECT (id, at), INSERT (key_id, tenant_id, tool_id, at, transport, reason), DELETE
  ON apiome.mcp_capability_denials TO apiome_mcp;
GRANT SELECT (id, used_at), INSERT (tenant_id, credential_id, toolset_id, outcome, used_at), DELETE
  ON apiome.upstream_credential_uses TO apiome_mcp;
GRANT SELECT (id, tenant_id, key_id, toolset_id, tool_name, target, invoked_at, invoked_day, latency_ms,
  outcome, request_bytes, response_bytes), INSERT (id, tenant_id, key_id, toolset_id, tool_name, target,
  invoked_at, latency_ms, outcome, error_code, http_status, request_bytes, response_bytes, sampled), DELETE
  ON apiome.agent_invocations TO apiome_mcp;
GRANT SELECT (invocation_id, captured_at), INSERT (invocation_id, tenant_id, request_body, response_body,
  request_truncated, response_truncated), DELETE
  ON apiome.agent_invocation_samples TO apiome_mcp;
GRANT SELECT, INSERT (tenant_id, day, key_id, toolset_id, tool_name, target, calls, success_calls,
  upstream_errors, validation_failures, quota_rejections, internal_errors, latency_p50_ms, latency_p95_ms,
  latency_p99_ms, latency_max_ms, latency_sum_ms, request_bytes, response_bytes, computed_at), UPDATE (calls,
  success_calls, upstream_errors, validation_failures, quota_rejections, internal_errors, latency_p50_ms,
  latency_p95_ms, latency_p99_ms, latency_max_ms, latency_sum_ms, request_bytes, response_bytes, computed_at),
  DELETE
  ON apiome.agent_invocation_daily TO apiome_mcp;
GRANT SELECT, INSERT (day, rolled_up_at), UPDATE (rolled_up_at, finalized_at)
  ON apiome.agent_invocation_rollup_days TO apiome_mcp;

-- =================================================================================================
-- apiome-mock
-- =================================================================================================

-- Whole tables: is_listed() and its kin (V507) take whole rows of the first three.
GRANT SELECT ON apiome.tenants TO apiome_mock;
GRANT SELECT ON apiome.projects TO apiome_mock;
GRANT SELECT ON apiome.versions TO apiome_mock;

-- What a version holds.
GRANT SELECT (id, class_id, property_id, name, description, data, parent_id)
  ON apiome.class_properties TO apiome_mock;
GRANT SELECT (id, version_id, name, description, schema, enabled, deleted_at) ON apiome.classes TO apiome_mock;
GRANT SELECT (id, updated_at) ON apiome.mcp_v_public_specs TO apiome_mock;
GRANT SELECT (id, component_id, revision, canonical_payload)
  ON apiome.operational_component_revisions TO apiome_mock;
GRANT SELECT (id, name, kind) ON apiome.operational_components TO apiome_mock;
GRANT SELECT (id, version_path_id, operation) ON apiome.path_operation TO apiome_mock;
GRANT SELECT (id, path_operation_id, summary, description, operation_id, metadata)
  ON apiome.path_operation_description TO apiome_mock;
GRANT SELECT (path_operation_id, shared_path_parameter_id)
  ON apiome.path_operation_parameter_link TO apiome_mock;
GRANT SELECT (path_operation_id, shared_path_request_body_id)
  ON apiome.path_operation_request_body_link TO apiome_mock;
GRANT SELECT (path_operation_id, shared_path_response_id) ON apiome.path_operation_response_link TO apiome_mock;
GRANT SELECT (id, name, data) ON apiome.properties TO apiome_mock;
GRANT SELECT (id, name, in_location, summary, description, data) ON apiome.shared_path_parameter TO apiome_mock;
GRANT SELECT (id, name, description, required) ON apiome.shared_path_request_body TO apiome_mock;
GRANT SELECT ON apiome.shared_path_request_body_content TO apiome_mock;
GRANT SELECT (id, status_code, description, data, class_id, inline_schema)
  ON apiome.shared_path_response TO apiome_mock;
GRANT SELECT ON apiome.shared_path_response_content TO apiome_mock;
GRANT SELECT (version_id, component_revision_id, local_name, deleted_at)
  ON apiome.version_component_pins TO apiome_mock;
GRANT SELECT (id, version_id, pathname, metadata) ON apiome.version_path TO apiome_mock;
GRANT SELECT (version_id, scheme_name, scheme_type, in_location, param_name, description)
  ON apiome.version_security_scheme TO apiome_mock;
GRANT SELECT ON apiome.version_server TO apiome_mock;
GRANT SELECT (project_id, version_id, updated_at) ON apiome.version_tags TO apiome_mock;

-- Keys, limits and brokers. A broker credential is ciphertext; the mock publishes with it.
GRANT SELECT (id, tenant_id, key_hash, key_prefix, expires_at, enabled, deleted_at, scopes, kind)
  ON apiome.api_keys TO apiome_mock;
GRANT SELECT (id, license_type, seats, enabled, created_at) ON apiome.licenses TO apiome_mock;
GRANT SELECT (tenant_id, user_id) ON apiome.tenant_administrators TO apiome_mock;
GRANT SELECT (user_id, license_id) ON apiome.user_entitlements TO apiome_mock;
GRANT SELECT (id, version_id, protocol, bootstrap, tls_enabled, tls_verify, sasl_mechanism,
  credential_ciphertext, key_version, client_id_prefix, rotated_at)
  ON apiome.mock_broker_bindings TO apiome_mock;

-- Pact stubs.
GRANT SELECT (id, tenant_id, provider_id, name, sources, fallback, fallback_version_id)
  ON apiome.pact_stub TO apiome_mock;
GRANT SELECT (id, tenant_id, name) ON apiome.pact_environment TO apiome_mock;
GRANT SELECT (consumer_id, provider_id, consumer_version_id, pact_version_id, created_at)
  ON apiome.pact_publication TO apiome_mock;
GRANT SELECT (id, consumer_id, provider_id, sha, content) ON apiome.pact_version TO apiome_mock;
GRANT SELECT (id, tenant_id, slug, name, main_branch, deleted_at) ON apiome.pacticipant TO apiome_mock;
GRANT SELECT (id, pacticipant_id, name) ON apiome.pacticipant_branch TO apiome_mock;
GRANT SELECT (branch_id, pacticipant_id, version_id) ON apiome.pacticipant_branch_version TO apiome_mock;
GRANT SELECT (id, pacticipant_id, number, seq, deleted_at) ON apiome.pacticipant_version TO apiome_mock;
GRANT SELECT (version_id, pacticipant_id, name) ON apiome.pacticipant_version_tag TO apiome_mock;
GRANT SELECT (tenant_id, pacticipant_id, version_id, environment_id, currently_deployed)
  ON apiome.deployed_version TO apiome_mock;
GRANT SELECT (tenant_id, pacticipant_id, version_id, environment_id, currently_supported)
  ON apiome.released_version TO apiome_mock;

-- What it writes: sessions, captures, usage, and one audit row for each capture.
GRANT SELECT (id, tenant_slug, project_slug, version_label, session_token, resource_count, total_bytes,
  expires_at, last_activity_at), INSERT (tenant_slug, project_slug, version_label, session_token, expires_at,
  last_activity_at), UPDATE (resource_count, total_bytes, expires_at, last_activity_at), DELETE
  ON apiome.mock_session TO apiome_mock;
GRANT SELECT, INSERT, UPDATE (resource, byte_size), DELETE ON apiome.mock_session_resource TO apiome_mock;
GRANT SELECT, INSERT, UPDATE (last_id), DELETE ON apiome.mock_session_counter TO apiome_mock;
GRANT SELECT, UPDATE (session_count) ON apiome.mock_session_slots TO apiome_mock;
GRANT SELECT (id, tenant_id, version_id, review_state, expires_at), INSERT (tenant_id, version_id, upstream,
  allowlist_entry, policy_digest, captured_by, operation_key, request_method, request_path, status_code,
  exchange, exchange_digest, redactions, redaction_count, schema_valid, validation_errors, expires_at)
  ON apiome.mock_capture_exchange TO apiome_mock;
GRANT SELECT (id, version_id, consumer, consumer_version, token_hash, expires_at, revoked_at)
  ON apiome.mock_consumer_capture_link TO apiome_mock;
GRANT SELECT (tenant_id, retention_days, refused_calls, last_refused_reason, last_refused_at,
  capture_allowed_cidrs), INSERT (tenant_id, refused_calls, last_refused_reason, last_refused_at), UPDATE
  (refused_calls, last_refused_reason, last_refused_at)
  ON apiome.mock_consumer_capture_settings TO apiome_mock;
GRANT SELECT (id, tenant_id, version_id, consumer, consumer_version, first_call_at, last_call_at, call_count,
  refused_count, refused, expires_at), INSERT (tenant_id, version_id, project_slug, version_label, consumer,
  consumer_version, first_call_at, last_call_at, expires_at), UPDATE (first_call_at, last_call_at, call_count,
  refused_count, refused, expires_at), DELETE
  ON apiome.mock_consumer_capture_session TO apiome_mock;
GRANT SELECT (id, expires_at), INSERT (session_id, tenant_id, captured_at, via, link_id, api_key_id, method,
  path, path_template, operation_key, status, origin, origin_detail, scenario, mock_session, request, response,
  redactions, redaction_count, expires_at, protocol), DELETE
  ON apiome.mock_consumer_capture_call TO apiome_mock;
GRANT SELECT (id, session_id, operation, paths, reports, source, last_reported_at, expires_at), INSERT
  (session_id, tenant_id, operation, paths, reports, source, first_reported_at, last_reported_at, expires_at),
  UPDATE (paths, reports, source, last_reported_at, expires_at), DELETE
  ON apiome.mock_consumer_capture_field_usage TO apiome_mock;
GRANT SELECT, INSERT, UPDATE (request_count) ON apiome.mock_usage TO apiome_mock;
GRANT SELECT, INSERT, UPDATE (published_count, rejected_count)
  ON apiome.mock_event_publish_usage TO apiome_mock;
GRANT SELECT (id, tenant_id, entry_hash, created_at), INSERT (tenant_id, actor_label, action, target, source,
  detail, prev_hash, entry_hash)
  ON apiome.access_audit TO apiome_mock;
