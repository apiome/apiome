# Review guidelines

What a code review of Apiome always checks, beside `AGENTS.md`. Ouroboros reads this file from `main`, so a pull request
can't change the rules that it is reviewed by.

- **Database tables:** ids are UUIDs, and rows are disabled, not deleted: `enabled`, `created_on`, `updated_on`, `deleted_on`.
  User accounts are disabled too.
- **MCP is read-only.** A tool that writes is a P0, whatever switch guards it. Writes go through the REST API
  ([decision 2](../docs/decisions/0002-mcp-is-read-only.md)).
- **References** are "resolved" or "unresolved" in names, messages and pages, never "missing" or "not found".
