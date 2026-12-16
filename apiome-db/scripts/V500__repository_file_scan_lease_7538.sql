-- A lease-expiry path for repository file-scan jobs (JOB-1.8, #7906; fixes #7538).
--
-- A scan job claimed as `running` by a worker that then stopped (restart, OOM kill, deploy) stayed
-- there forever, and `enqueue_repository_file_scan_job_if_idle` skips a (repository, branch) with a
-- `running` job, so every later push webhook for that branch queued nothing. apiome-rest now applies
-- the job contract's stuck-job rule to the table at the start of every scan tick
-- (Database.reclaim_stale_repository_file_scan_jobs): a job `running` longer than its tenant's scan
-- budget plus APIOME_REPOSITORY_FILE_SCAN_LEASE_MARGIN_SECONDS is re-queued when its branch has a
-- resume cursor, and failed otherwise.
--
-- The claim stamps `started_at`, so the lease is measured from it. This script adds the index that
-- scan reads: `running` jobs by `started_at`, oldest first. `running` rows are only the scans in
-- flight, so the index stays a handful of entries while finished jobs accumulate in the table.
--
-- Lock impact: CREATE INDEX takes a SHARE lock on apiome.tenant_repository_file_scan_jobs for the
-- build, blocking writes to it (new scan jobs, claims, results) for that time. The partial index
-- reads the table once and keeps only `running` rows; on a large table build it ahead with
--   CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_tenant_repo_file_scan_jobs_running
--     ON apiome.tenant_repository_file_scan_jobs (started_at) WHERE status = 'running';
-- and this script then finds it in place.
--
-- Rollback notes:
--   DROP INDEX IF EXISTS apiome.idx_tenant_repo_file_scan_jobs_running;
--   The reclaim still works without it, by a scan of the table.

SET search_path TO apiome, public;

CREATE INDEX IF NOT EXISTS idx_tenant_repo_file_scan_jobs_running
    ON apiome.tenant_repository_file_scan_jobs (started_at)
    WHERE status = 'running';

COMMENT ON INDEX apiome.idx_tenant_repo_file_scan_jobs_running IS
    'Scan jobs in flight by claim time: the lease-expiry scan of the repository file-scan tick (#7538, #7906)';
