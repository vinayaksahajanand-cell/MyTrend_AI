-- Mytrend_AI event re-dispatch: migration 003 (PostgreSQL 16 / Supabase). Run AFTER 001_jobs.sql. IDEMPOTENT. Contains NO password and NO outside call.
-- (002_pg_cron_recovery.sql is an optional scheduler file, not a schema migration; this file is the next schema migration, recorded as schema version 2.)
--
-- Why: the Serverless platform delivers an event once. A job that is queued again (its worker died, it was retried, the worker shut down) or whose first event was
-- lost would wait forever. The DISPATCHER (a small sender, see docs/DISPATCH_DESIGN.md) asks the database which queued jobs are DUE for an event, sends one per job,
-- and the database remembers when and how often it did so. Selection and bookkeeping are here, in one atomic function, so several dispatchers (or a retry of the
-- same one) can never send the same job twice in the same round. Sending an event twice is harmless anyway: the worker claims a job atomically (a duplicate event
-- just reports the job's state), so this design is AT-LEAST-ONCE and relies on that.
--
-- Bounds that protect the budget: a job gets at most p_max_dispatches events in its life (default 4); the wait before the next one doubles each time
-- (p_base_delay_s * 2^(n-1): 120, 240, 480, 960 s by default); one sweep sends at most p_limit events. A job that used its last dispatch and still is not claimed
-- is failed with DISPATCH_FAILED (its photo is then deleted by the normal janitor).

ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS dispatch_count integer NOT NULL DEFAULT 0 CHECK (dispatch_count >= 0);
ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS dispatched_at double precision;
ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS dispatch_request_id text;
CREATE INDEX IF NOT EXISTS ix_jobs_dispatch ON public.jobs (created_at) WHERE state = 'queued';

-- A job that goes from processing back to queued (retry, lease recovery, shutdown) is due for a NEW event at once: forget when it was last sent. The count stays,
-- so the lifetime cap still holds. A trigger covers every code path that requeues (the store's fail, mytrend_recover_stale, any future one).
CREATE OR REPLACE FUNCTION public.mytrend_jobs_requeue_reset() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.state = 'queued' AND OLD.state = 'processing' THEN
    NEW.dispatched_at := NULL;
    NEW.dispatch_request_id := NULL;
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS mytrend_jobs_requeue_reset ON public.jobs;
CREATE TRIGGER mytrend_jobs_requeue_reset BEFORE UPDATE ON public.jobs FOR EACH ROW EXECUTE FUNCTION public.mytrend_jobs_requeue_reset();

INSERT INTO public.mytrend_schema_version (version) VALUES (2) ON CONFLICT DO NOTHING;

-- ---------------------------------------------------------------- the dispatcher's functions (SECURITY DEFINER: the caller needs EXECUTE only, no table access)
-- Maintenance first: expired leases are requeued/failed, over-age jobs are failed, jobs with no dispatch left are failed. Returns the four counts.
CREATE OR REPLACE FUNCTION public.mytrend_dispatch_maintenance(p_max_attempts integer, p_max_age_s double precision, p_base_delay_s double precision, p_max_dispatches integer)
  RETURNS TABLE (requeued integer, failed integer, expired integer, exhausted integer)
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t double precision := public.mytrend_now(); n_req integer; n_fail integer; n_exp integer; n_exh integer;
BEGIN
  SELECT r.requeued, r.failed INTO n_req, n_fail FROM public.mytrend_recover_stale(p_max_attempts) r;
  n_exp := public.mytrend_expire_old(p_max_age_s);
  -- queued, every dispatch used, and (never sent since the last requeue OR the last backoff has elapsed): nothing more will be sent, so end it
  UPDATE public.jobs SET state = 'failed', error_code = 'DISPATCH_FAILED', internal_detail = 'no worker claimed the job after all dispatches',
                         lease_until = NULL, finished_at = t, updated_at = t
   WHERE state = 'queued' AND dispatch_count >= p_max_dispatches
     AND (dispatched_at IS NULL OR dispatched_at + p_base_delay_s * power(2, dispatch_count - 1) <= t);
  GET DIAGNOSTICS n_exh = ROW_COUNT;
  RETURN QUERY SELECT n_req, n_fail, n_exp, n_exh;
END $$;

-- The atomic pick: due queued jobs, oldest first, at most p_limit; marks them as dispatched now (count + 1) in the same statement. FOR UPDATE SKIP LOCKED makes
-- concurrent sweeps take DIFFERENT jobs.
CREATE OR REPLACE FUNCTION public.mytrend_dispatch_sweep(p_limit integer, p_base_delay_s double precision, p_max_dispatches integer)
  RETURNS TABLE (job_id text, dispatch_no integer)
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t double precision := public.mytrend_now();
BEGIN
  RETURN QUERY
  WITH due AS (
    SELECT j.id FROM public.jobs j
     WHERE j.state = 'queued' AND j.dispatch_count < p_max_dispatches
       AND (j.dispatched_at IS NULL OR j.dispatched_at + p_base_delay_s * power(2, j.dispatch_count - 1) <= t)
     ORDER BY j.created_at, j.id LIMIT p_limit FOR UPDATE SKIP LOCKED),
  upd AS (
    UPDATE public.jobs j SET dispatched_at = t, dispatch_count = j.dispatch_count + 1, updated_at = t FROM due WHERE j.id = due.id
     RETURNING j.id, j.dispatch_count)
  SELECT upd.id, upd.dispatch_count FROM upd ORDER BY upd.id;
END $$;

-- After a successful send: remember the platform's request id (for tracing). Only while the job is still queued.
CREATE OR REPLACE FUNCTION public.mytrend_dispatch_record(p_id text, p_request_id text) RETURNS boolean
  LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
  WITH u AS (UPDATE public.jobs SET dispatch_request_id = left(p_request_id, 100) WHERE id = p_id AND state = 'queued' RETURNING 1) SELECT EXISTS (SELECT 1 FROM u) $$;

-- After a FAILED send (network error, platform busy): give the dispatch back, so a failed attempt to send is not counted against the job.
CREATE OR REPLACE FUNCTION public.mytrend_dispatch_release(p_id text) RETURNS boolean
  LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
  WITH u AS (UPDATE public.jobs SET dispatched_at = NULL, dispatch_count = greatest(dispatch_count - 1, 0)
              WHERE id = p_id AND state = 'queued' AND dispatched_at IS NOT NULL RETURNING 1) SELECT EXISTS (SELECT 1 FROM u) $$;

-- Monitoring without table access: how many are waiting, how long the oldest has waited, how many were failed for lack of a worker.
CREATE OR REPLACE FUNCTION public.mytrend_dispatch_stats()
  RETURNS TABLE (queued integer, processing integer, oldest_queued_age_s double precision, dispatch_failed integer)
  LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT count(*) FILTER (WHERE state = 'queued')::integer, count(*) FILTER (WHERE state = 'processing')::integer,
         (public.mytrend_now() - min(created_at) FILTER (WHERE state = 'queued'))::double precision,
         count(*) FILTER (WHERE error_code = 'DISPATCH_FAILED')::integer
    FROM public.jobs $$;

-- ---------------------------------------------------------------- the dispatcher's own role: EXECUTE on these functions only, NO access to the jobs table
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'mytrend_dispatcher') THEN
    CREATE ROLE mytrend_dispatcher LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 5;
  END IF;
END $$;

REVOKE ALL ON FUNCTION public.mytrend_dispatch_maintenance(integer, double precision, double precision, integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.mytrend_dispatch_sweep(integer, double precision, integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.mytrend_dispatch_record(text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.mytrend_dispatch_release(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.mytrend_dispatch_stats() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.mytrend_dispatch_maintenance(integer, double precision, double precision, integer) TO mytrend_dispatcher;
GRANT EXECUTE ON FUNCTION public.mytrend_dispatch_sweep(integer, double precision, integer) TO mytrend_dispatcher;
GRANT EXECUTE ON FUNCTION public.mytrend_dispatch_record(text, text) TO mytrend_dispatcher;
GRANT EXECUTE ON FUNCTION public.mytrend_dispatch_release(text) TO mytrend_dispatcher;
GRANT EXECUTE ON FUNCTION public.mytrend_dispatch_stats() TO mytrend_dispatcher;
REVOKE ALL ON public.jobs FROM mytrend_dispatcher;                                  -- explicit: it never gets table privileges

-- Supabase exposes public functions to its API roles by default; these are not for them (the roles do not exist in a plain local Postgres, hence the guard).
DO $$ BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN
    EXECUTE 'REVOKE ALL ON FUNCTION public.mytrend_dispatch_maintenance(integer, double precision, double precision, integer) FROM anon';
    EXECUTE 'REVOKE ALL ON FUNCTION public.mytrend_dispatch_sweep(integer, double precision, integer) FROM anon';
    EXECUTE 'REVOKE ALL ON FUNCTION public.mytrend_dispatch_record(text, text) FROM anon';
    EXECUTE 'REVOKE ALL ON FUNCTION public.mytrend_dispatch_release(text) FROM anon';
    EXECUTE 'REVOKE ALL ON FUNCTION public.mytrend_dispatch_stats() FROM anon';
  END IF;
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN
    EXECUTE 'REVOKE ALL ON FUNCTION public.mytrend_dispatch_maintenance(integer, double precision, double precision, integer) FROM authenticated';
    EXECUTE 'REVOKE ALL ON FUNCTION public.mytrend_dispatch_sweep(integer, double precision, integer) FROM authenticated';
    EXECUTE 'REVOKE ALL ON FUNCTION public.mytrend_dispatch_record(text, text) FROM authenticated';
    EXECUTE 'REVOKE ALL ON FUNCTION public.mytrend_dispatch_release(text) FROM authenticated';
    EXECUTE 'REVOKE ALL ON FUNCTION public.mytrend_dispatch_stats() FROM authenticated';
  END IF;
END $$;
