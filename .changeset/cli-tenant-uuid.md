---
"@apiome/cli": patch
---

A tenant given as a UUID (`--tenant <uuid>` or `APIOME_TENANT_ID=<uuid>`) works again: the lookup asked for more tenants per page than the server allows, so every tenant-scoped command failed with a validation error. A UUID that matches none of your tenants is refused and never selects another tenant, even when you belong to only one, and `--tenant <uuid>` on `spec export` and the `export` commands exports from that tenant instead of the configured one. `apiome repository refresh` takes `--limit` up to 200, the server's maximum; larger values were accepted and then rejected by the server.
