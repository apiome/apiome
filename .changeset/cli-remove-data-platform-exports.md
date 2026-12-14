---
"@apiome/cli": minor
---

Removed the data-platform export targets (#8016): Apiome covers APIs only, so `apiome export sql` (and `sql-ddl`, `ddl`, `dbml`, `prisma`, `liquibase`, `flyway`), `apiome export parquet` (and `arrow`, `bigquery`, `spark`), `apiome export iceberg`, `odcs`, `dbt` and `kafka-connect` no longer resolve, and the SQL verbs' `--dialect` option is gone. Typing one now exits 2 with, for example, "SQL DDL (`sql-ddl`) export is no longer supported" instead of an unknown-format error, and its `--help` says the same. `apiome formats` and `apiome import --list` no longer list the six data-platform formats, because the REST registries they read no longer have them. `apiome export presets list|show` and `apiome export auto list` mark a preset or subscription the server has disabled because it names a removed format, with the server's reason.
