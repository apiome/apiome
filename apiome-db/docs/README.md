# apiome-db documentation

Migrations, seed data, the admin CLI and backups are documented in
[`apiome-db/README.md`](../README.md). Apply migrations only with `apiome-db migrate`: it records
each script in the history table and refuses to run over a database whose history is missing. Never
run the scripts by hand.

- Deploy, upgrade and roll back: [`PRODUCTION_DEPLOY.md`](../../docs/runbooks/PRODUCTION_DEPLOY.md)
- Back up and restore: [`BACKUP_AND_DR.md`](../../docs/runbooks/BACKUP_AND_DR.md). Restore into a
  new database, never into the live one.
- Duplicate accounts found by `V180`: [`EMAIL_CANONICALIZATION_RUNBOOK.md`](./EMAIL_CANONICALIZATION_RUNBOOK.md)
