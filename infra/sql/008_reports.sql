-- Mytrend_AI HTTP API: migration 008 (PostgreSQL 16 / Supabase): the in-app "report this video" button. Run AFTER 007_api.sql. IDEMPOTENT. Contains NO password and NO outside call.
-- The API role `mytrend_api` may INSERT a report and SELECT its own reports, nothing else: a report must be about a job of the SAME user (checked by the database, not only by the API),
-- one report per user per job (a repeat is a no-op), it cannot update or delete a report, and it cannot read other users' reports (row-level security on `app.user_id`).
-- Reviewing reports (status open -> reviewed / dismissed / actioned) is an operator task done with the admin role; there is deliberately no moderation endpoint yet.

CREATE TABLE IF NOT EXISTS public.job_reports (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  job_id      text NOT NULL CHECK (job_id ~ '^[0-9a-f]{24}$'),
  user_id     text NOT NULL,
  template_id text NOT NULL,
  reason      text NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 200),             -- (PostgreSQL text cannot hold NUL; the API also refuses control characters)
  status      text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'reviewed', 'dismissed', 'actioned')),
  created_at  double precision NOT NULL,
  UNIQUE (job_id, user_id)                                    -- no FK to jobs on purpose: the job rows are pruned after the retention period, a report must outlive them
);
CREATE INDEX IF NOT EXISTS ix_job_reports_status ON public.job_reports (status, created_at);

ALTER TABLE public.job_reports ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.job_reports FROM PUBLIC;
DO $$ BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN EXECUTE 'REVOKE ALL ON public.job_reports FROM anon'; END IF;
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN EXECUTE 'REVOKE ALL ON public.job_reports FROM authenticated'; END IF;
END $$;

REVOKE ALL ON public.job_reports FROM mytrend_api;
GRANT SELECT (id, job_id, user_id, status, created_at) ON public.job_reports TO mytrend_api;
GRANT INSERT (job_id, user_id, template_id, reason, created_at) ON public.job_reports TO mytrend_api;

DROP POLICY IF EXISTS mytrend_api_reports_select ON public.job_reports;
CREATE POLICY mytrend_api_reports_select ON public.job_reports FOR SELECT TO mytrend_api
  USING (user_id = current_setting('app.user_id', true));
DROP POLICY IF EXISTS mytrend_api_reports_insert ON public.job_reports;
CREATE POLICY mytrend_api_reports_insert ON public.job_reports FOR INSERT TO mytrend_api
  WITH CHECK (user_id = current_setting('app.user_id', true) AND status = 'open'
              AND EXISTS (SELECT 1 FROM public.jobs j WHERE j.id = job_reports.job_id AND j.user_id = job_reports.user_id));

INSERT INTO public.mytrend_schema_version (version) VALUES (6) ON CONFLICT DO NOTHING;
