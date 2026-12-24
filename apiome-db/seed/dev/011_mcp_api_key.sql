-- Dev seed: an MCP API key for the sample tenant (REL-13, #8103).
--
-- apiome-mcp refuses every tools/list and tools/call without a key from apiome.mcp_api_keys, a
-- table of its own (apiome.api_keys, 005_api_key.sql, is the REST key). The golden path
-- (scripts/golden_path/smoke.py) and a local MCP host need one, so the seed issues one with the
-- same secret as the REST key:
--
-- Raw key (DEV ONLY — never load in production):
--   sk_devseed00000000000000000000000000000000000000000000000000000000
--
-- Send it as `Authorization: Bearer <key>`. Stored as apiome-mcp expects (apiome_mcp.mcp_auth):
-- prefix `sk_devseed00...` and bcrypt(SHA-256(secret)). The scope is the default an issued key
-- gets (no tenant or project narrowing), with the tenant's tool policy (capability_mode inherit).

INSERT INTO apiome.mcp_api_keys (id, key_hash, prefix, label, tenant_id, scope_json, created_by)
VALUES (
  '00000000-0000-4000-8000-000000000005',
  '$2b$10$y3Y756Y4WNvTgiyjrI8/eehKlKo2LeRKHQtAnvglgZtvks/plWIj.',
  'sk_devseed00...',
  'dev-seed-mcp-key',
  '00000000-0000-4000-8000-000000000002',
  '{"tenants": [], "projects": []}'::jsonb,
  '00000000-0000-4000-8000-000000000001'
)
ON CONFLICT (id) DO NOTHING;
