-- Mytrend_AI HTTP API: migration 007 (PostgreSQL 16 / Supabase). Run AFTER 001_jobs.sql, 003_dispatch.sql and 006_duo.sql. IDEMPOTENT. Contains NO password and NO outside call.
-- The Next.js API (web/) connects as the role `mytrend_api`: it may INSERT a queued job and SELECT a few columns, and ONLY for the user bound to its transaction
-- (set_config('app.user_id', <the signed-in user's id>, true)). It cannot update or delete anything, cannot read internal columns (worker_id, lease, internal_detail, photo keys),
-- and a query that forgets its WHERE clause still sees only that one user's rows (row-level security). With no user bound it sees nothing (fail closed).
-- State changes (claim, progress, complete, fail) stay with the GPU worker's own role, exactly as before.

DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'mytrend_api') THEN
    CREATE ROLE mytrend_api LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 20;
  END IF;
END $$;

REVOKE ALL ON public.jobs FROM mytrend_api;
GRANT SELECT (id, user_id, template_id, idem_key, state, progress, error_code, output_key, created_at, finished_at) ON public.jobs TO mytrend_api;
GRANT INSERT (id, user_id, template_id, idem_key, state, progress, attempts, input_key, input_key_2, created_at, updated_at) ON public.jobs TO mytrend_api;
GRANT EXECUTE ON FUNCTION public.mytrend_now() TO mytrend_api;                              -- the database clock stamps created_at, like the worker's own create()

DROP POLICY IF EXISTS mytrend_api_select ON public.jobs;
CREATE POLICY mytrend_api_select ON public.jobs FOR SELECT TO mytrend_api
  USING (user_id = current_setting('app.user_id', true));
DROP POLICY IF EXISTS mytrend_api_insert ON public.jobs;
CREATE POLICY mytrend_api_insert ON public.jobs FOR INSERT TO mytrend_api
  WITH CHECK (user_id = current_setting('app.user_id', true) AND state = 'queued' AND attempts = 0 AND progress = 0);

-- "My videos": newest first per user (keyset pagination on created_at, id).
CREATE INDEX IF NOT EXISTS ix_jobs_user_created ON public.jobs (user_id, created_at DESC, id DESC);

DO $$ BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN
    EXECUTE 'REVOKE ALL ON FUNCTION public.mytrend_now() FROM anon';
  END IF;
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN
    EXECUTE 'REVOKE ALL ON FUNCTION public.mytrend_now() FROM authenticated';
  END IF;
END $$;

INSERT INTO public.mytrend_schema_version (version) VALUES (5) ON CONFLICT DO NOTHING;
