-- Mytrend_AI shared job state: migration 001 (PostgreSQL 16 / Supabase). IDEMPOTENT: safe to run more than once.
-- Applied by the OWNER in the Supabase SQL editor (or any admin connection). Contains NO password: set the worker role's password separately (docs/SUPABASE_SETUP.md).
-- The columns and rules mirror worker/jobs.py (SQLite); times are epoch seconds (double precision) taken from the DATABASE clock, never from a worker's clock.

CREATE TABLE IF NOT EXISTS public.jobs (
  id              text PRIMARY KEY CHECK (id ~ '^[0-9a-f]{24}$'),
  user_id         text NOT NULL,
  template_id     text NOT NULL,
  idem_key        text NOT NULL,
  state           text NOT NULL CHECK (state IN ('queued','processing','completed','failed')),
  progress        integer NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
  attempts        integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  input_key       text,
  output_key      text,
  error_code      text,
  internal_detail text,
  worker_id       text,
  lease_until     double precision,
  created_at      double precision NOT NULL,
  updated_at      double precision NOT NULL,
  started_at      double precision,
  finished_at     double precision,
  input_deleted   integer NOT NULL DEFAULT 0 CHECK (input_deleted IN (0,1))
);
COMMENT ON TABLE public.jobs IS 'Mytrend_AI render jobs. Source of truth for job state; files live in object storage (R2).';

-- Duplicate prevention: at most one LIVE (queued/processing/completed) job per idempotency key. A failed job does not block a new one.
CREATE UNIQUE INDEX IF NOT EXISTS uq_jobs_idem_live ON public.jobs (idem_key) WHERE state IN ('queued','processing','completed');
CREATE INDEX IF NOT EXISTS ix_jobs_state_created ON public.jobs (state, created_at);
CREATE INDEX IF NOT EXISTS ix_jobs_user_state ON public.jobs (user_id, state);
CREATE INDEX IF NOT EXISTS ix_jobs_lease ON public.jobs (lease_until) WHERE state = 'processing';

CREATE TABLE IF NOT EXISTS public.mytrend_schema_version (version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now());
INSERT INTO public.mytrend_schema_version (version) VALUES (1) ON CONFLICT DO NOTHING;

-- ---------------------------------------------------------------- the one clock every lease uses
CREATE OR REPLACE FUNCTION public.mytrend_now() RETURNS double precision
  LANGUAGE sql VOLATILE AS $$ SELECT extract(epoch FROM clock_timestamp())::double precision $$;

-- ---------------------------------------------------------------- recovery and expiry (called by the worker's janitor AND by pg_cron, see 002_pg_cron_recovery.sql)
-- A job whose lease has expired is requeued while it has attempts left, otherwise failed with WORKER_LOST. p_max_attempts must equal the worker's Limits.max_attempts.
CREATE OR REPLACE FUNCTION public.mytrend_recover_stale(p_max_attempts integer)
  RETURNS TABLE (requeued integer, failed integer) LANGUAGE plpgsql AS $$
DECLARE t double precision := public.mytrend_now(); n_failed integer; n_requeued integer;
BEGIN
  WITH f AS (
    UPDATE public.jobs SET state = 'failed', error_code = 'WORKER_LOST', internal_detail = 'worker stopped (lease expired)',
                           lease_until = NULL, finished_at = t, updated_at = t
     WHERE state = 'processing' AND lease_until < t AND attempts >= p_max_attempts RETURNING 1)
  SELECT count(*) INTO n_failed FROM f;
  WITH r AS (
    UPDATE public.jobs SET state = 'queued', progress = 0, worker_id = NULL, lease_until = NULL, error_code = 'WORKER_LOST',
                           internal_detail = 'worker stopped (lease expired)', updated_at = t
     WHERE state = 'processing' AND lease_until < t AND attempts < p_max_attempts RETURNING 1)
  SELECT count(*) INTO n_requeued FROM r;
  RETURN QUERY SELECT n_requeued, n_failed;
END $$;

-- Backstop: a job still queued/processing after p_max_age_s is failed (EXPIRED) so its photo can be deleted. p_max_age_s must equal Limits.max_job_age_s.
CREATE OR REPLACE FUNCTION public.mytrend_expire_old(p_max_age_s double precision)
  RETURNS integer LANGUAGE plpgsql AS $$
DECLARE t double precision := public.mytrend_now(); n integer;
BEGIN
  UPDATE public.jobs SET state = 'failed', error_code = 'EXPIRED', internal_detail = 'job exceeded maximum age',
                         worker_id = NULL, lease_until = NULL, finished_at = t, updated_at = t
   WHERE state IN ('queued','processing') AND created_at < t - p_max_age_s;
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END $$;

-- ---------------------------------------------------------------- the worker's own database role: least privilege
-- LOGIN without a password here; the owner sets it (ALTER ROLE ... PASSWORD ...) outside this file. No superuser, no BYPASSRLS, no DDL.
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'mytrend_worker') THEN
    CREATE ROLE mytrend_worker LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 20;
  END IF;
END $$;

REVOKE ALL ON public.jobs FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON public.jobs TO mytrend_worker;                    -- no DELETE, TRUNCATE, REFERENCES or TRIGGER
REVOKE ALL ON public.mytrend_schema_version FROM PUBLIC;
REVOKE ALL ON FUNCTION public.mytrend_now() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.mytrend_recover_stale(integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.mytrend_expire_old(double precision) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.mytrend_now() TO mytrend_worker;
GRANT EXECUTE ON FUNCTION public.mytrend_recover_stale(integer) TO mytrend_worker;
GRANT EXECUTE ON FUNCTION public.mytrend_expire_old(double precision) TO mytrend_worker;

-- Row-level security: ON, with ONE policy for the worker role. Any other role without its own policy (Supabase's anon and authenticated included) sees and changes nothing.
ALTER TABLE public.jobs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS mytrend_worker_all ON public.jobs;
CREATE POLICY mytrend_worker_all ON public.jobs FOR ALL TO mytrend_worker USING (true) WITH CHECK (true);

-- Supabase grants new public tables to its API roles by default; take that away (these roles do not exist in a plain local Postgres, hence the guard).
DO $$ BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN
    EXECUTE 'REVOKE ALL ON public.jobs FROM anon';
    EXECUTE 'REVOKE ALL ON public.mytrend_schema_version FROM anon';
  END IF;
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN
    EXECUTE 'REVOKE ALL ON public.jobs FROM authenticated';
    EXECUTE 'REVOKE ALL ON public.mytrend_schema_version FROM authenticated';
  END IF;
END $$;
