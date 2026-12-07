-- Mytrend_AI HTTP API: migration 009 (PostgreSQL 16 / Supabase). Run AFTER 007_api.sql and 008_reports.sql. IDEMPOTENT. Contains NO password and NO outside call.
-- Lets the API role `mytrend_api` delete a job, and ONLY: (a) a job of the user bound to its transaction (set_config('app.user_id', ...)), AND (b) a FINISHED job (completed or failed).
-- An active (queued or processing) job can never be deleted by the API: the GPU worker owns it. The database enforces both rules through row-level security, whatever the application code does.
-- Nothing else changes: the API role still cannot UPDATE, still cannot read internal columns, and still cannot delete reports (job_reports rows are kept as moderation records).
-- The worker role (mytrend_worker) is unchanged: it still has no DELETE. No foreign key points at public.jobs, so a delete leaves no dangling row.
-- Roll back: REVOKE DELETE ON public.jobs FROM mytrend_api; DROP POLICY mytrend_api_delete ON public.jobs;

GRANT DELETE ON public.jobs TO mytrend_api;
DROP POLICY IF EXISTS mytrend_api_delete ON public.jobs;
CREATE POLICY mytrend_api_delete ON public.jobs FOR DELETE TO mytrend_api
  USING (user_id = current_setting('app.user_id', true) AND state IN ('completed', 'failed'));

INSERT INTO public.mytrend_schema_version (version) VALUES (7) ON CONFLICT DO NOTHING;
