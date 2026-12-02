-- Mytrend_AI production event sender on Supabase: migration 004 (pg_net + Vault). Run AFTER 001_jobs.sql and 003_dispatch.sql. IDEMPOTENT. Contains NO secret.
-- Approved by the owner on 2026-12-01 as the production sender (docs/DISPATCH_DESIGN.md). STAGED: applying THIS file sends NOTHING:
--   * the sender function exists but nothing calls it (the schedule and the insert trigger are in 005_pg_net_schedule.sql, applied only after the checks in docs/DISPATCH_DESIGN.md section 10);
--   * the control row starts DISABLED, so even a manual call only does the maintenance (row recovery) and returns 0.
-- !! UNTESTED against the real extensions. The logic is tested locally against STAND-INS for net.http_post, net._http_response and vault.decrypted_secrets whose
-- signatures are written from memory of pg_net and Supabase Vault (UNVERIFIED). Verify on a real project before 005 (docs/DISPATCH_DESIGN.md section 10).
-- Requires: extension pg_net (schema net) and Supabase Vault (vault.decrypted_secrets) enabled; secrets 'runpod_api_key' and 'runpod_endpoint_id' stored in Vault by the owner.
--
-- Safety built in: the sender cannot be run by any role but the owner (cron runs as the owner); it is OFF until the owner enables it; it PAUSES ITSELF if the platform answered one
-- of its recent requests with a client error that will not fix itself (400, 401, 403, 404, 422), standing in for the Python dispatcher's "fatal answer stops everything";
-- it pauses if a secret is missing or malformed; a failure to queue one request gives that job's dispatch back and the others still go out; messages never contain the key.

CREATE TABLE IF NOT EXISTS public.mytrend_dispatch_control (
  id             integer PRIMARY KEY CHECK (id = 1),
  enabled        boolean NOT NULL DEFAULT false,
  paused_reason  text,
  updated_at     double precision,
  base_url       text NOT NULL DEFAULT 'https://api.runpod.ai/v2' CHECK (base_url ~ '^https://[A-Za-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._~/-]*)?$'),
  max_attempts   integer NOT NULL DEFAULT 2 CHECK (max_attempts >= 1),                   -- must equal the worker's Limits.max_attempts
  max_job_age_s  double precision NOT NULL DEFAULT 86400 CHECK (max_job_age_s >= 1),     -- must equal Limits.max_job_age_s
  base_delay_s   double precision NOT NULL DEFAULT 120 CHECK (base_delay_s >= 1),
  max_dispatches integer NOT NULL DEFAULT 4 CHECK (max_dispatches >= 1),
  per_sweep      integer NOT NULL DEFAULT 20 CHECK (per_sweep BETWEEN 1 AND 100),
  resumed_at     double precision                                                        -- set by a trigger whenever enabled goes false -> true
);
ALTER TABLE public.mytrend_dispatch_control ADD COLUMN IF NOT EXISTS resumed_at double precision;
INSERT INTO public.mytrend_dispatch_control (id, enabled, paused_reason, updated_at)
  VALUES (1, false, 'not enabled yet', public.mytrend_now()) ON CONFLICT (id) DO NOTHING;
ALTER TABLE public.mytrend_dispatch_control ENABLE ROW LEVEL SECURITY;                  -- no policy: invisible to every non-owner role
REVOKE ALL ON public.mytrend_dispatch_control FROM PUBLIC;
INSERT INTO public.mytrend_schema_version (version) VALUES (3) ON CONFLICT DO NOTHING;

-- Resuming after an auto-pause: platform answers from BEFORE the owner switched the sender back on must not pause it again at once (the failed request stays linked to its queued
-- job for a while). Whenever enabled goes from false to true, remember the moment; the auto-pause only looks at answers that arrived after it.
CREATE OR REPLACE FUNCTION public.mytrend_dispatch_control_resume() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.enabled AND NOT OLD.enabled THEN
    NEW.resumed_at := public.mytrend_now();
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS mytrend_dispatch_control_resume ON public.mytrend_dispatch_control;
CREATE TRIGGER mytrend_dispatch_control_resume BEFORE UPDATE ON public.mytrend_dispatch_control FOR EACH ROW EXECUTE FUNCTION public.mytrend_dispatch_control_resume();

-- The sender. Returns how many requests it queued with pg_net (0 when disabled or paused).
CREATE OR REPLACE FUNCTION public.mytrend_dispatch_via_pg_net() RETURNS integer
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  ctl public.mytrend_dispatch_control%ROWTYPE;
  k text; ep text; r record; rid bigint; n integer := 0; bad integer;
BEGIN
  SELECT * INTO ctl FROM public.mytrend_dispatch_control WHERE id = 1;
  IF NOT FOUND THEN RETURN 0; END IF;
  PERFORM public.mytrend_dispatch_maintenance(ctl.max_attempts, ctl.max_job_age_s, ctl.base_delay_s, ctl.max_dispatches);   -- row recovery is always safe, even when paused
  IF NOT ctl.enabled THEN RETURN 0; END IF;

  -- auto-pause: a client error from the platform for one of our recent requests (since the owner last resumed the sender) will not fix itself; stop spending and wait for the owner
  SELECT count(*) INTO bad
    FROM net._http_response h JOIN public.jobs j ON j.dispatch_request_id = 'pgnet:' || h.id::text
   WHERE h.created > now() - interval '15 minutes' AND h.created > to_timestamp(coalesce(ctl.resumed_at, 0)) AND h.status_code IN (400, 401, 403, 404, 422);
  IF bad > 0 THEN
    UPDATE public.mytrend_dispatch_control SET enabled = false, paused_reason = 'the platform answered with a client error (check the key and the endpoint)', updated_at = public.mytrend_now() WHERE id = 1;
    RAISE WARNING 'mytrend dispatch paused: client error answers from the platform';
    RETURN 0;
  END IF;

  SELECT decrypted_secret INTO k  FROM vault.decrypted_secrets WHERE name = 'runpod_api_key';
  SELECT decrypted_secret INTO ep FROM vault.decrypted_secrets WHERE name = 'runpod_endpoint_id';
  IF k IS NULL OR ep IS NULL OR k = '' OR k ~ '[[:cntrl:]]' OR ep !~ '^[A-Za-z0-9]{6,40}$' THEN
    UPDATE public.mytrend_dispatch_control SET enabled = false, paused_reason = 'a Vault secret is missing or malformed', updated_at = public.mytrend_now() WHERE id = 1;
    RAISE WARNING 'mytrend dispatch paused: a Vault secret is missing or malformed';
    RETURN 0;
  END IF;

  FOR r IN SELECT * FROM public.mytrend_dispatch_sweep(ctl.per_sweep, ctl.base_delay_s, ctl.max_dispatches) LOOP
    BEGIN
      rid := net.http_post(url := ctl.base_url || '/' || ep || '/run',
                           body := jsonb_build_object('input', jsonb_build_object('job_id', r.job_id)),
                           headers := jsonb_build_object('Authorization', 'Bearer ' || k, 'Content-Type', 'application/json'),
                           timeout_milliseconds := 10000);
      PERFORM public.mytrend_dispatch_record(r.job_id, 'pgnet:' || rid::text);
      n := n + 1;
    EXCEPTION WHEN OTHERS THEN
      PERFORM public.mytrend_dispatch_release(r.job_id);                                   -- could not queue the request: give the dispatch back
      RAISE WARNING 'mytrend dispatch: a request could not be queued (sqlstate %)', SQLSTATE;   -- never the message: it could echo the key
    END;
  END LOOP;
  RETURN n;
END $$;

-- Owner helpers (the control row is also plain SQL: UPDATE public.mytrend_dispatch_control SET enabled = true, paused_reason = NULL WHERE id = 1;)
CREATE OR REPLACE FUNCTION public.mytrend_dispatch_pause(p_reason text) RETURNS void
  LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
  UPDATE public.mytrend_dispatch_control SET enabled = false, paused_reason = left(coalesce(p_reason, 'paused by the owner'), 200), updated_at = public.mytrend_now() WHERE id = 1 $$;

-- The insert-time fast path (used by 005; it never makes an INSERT fail).
CREATE OR REPLACE FUNCTION public.mytrend_dispatch_after_insert() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  BEGIN
    PERFORM public.mytrend_dispatch_via_pg_net();
  EXCEPTION WHEN OTHERS THEN
    RAISE WARNING 'mytrend dispatch on insert failed (sqlstate %)', SQLSTATE;
  END;
  RETURN NULL;
END $$;

REVOKE ALL ON FUNCTION public.mytrend_dispatch_via_pg_net() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.mytrend_dispatch_pause(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.mytrend_dispatch_after_insert() FROM PUBLIC;

-- Supabase exposes public functions to its API roles by default; these are for the owner and cron only.
DO $$ BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN
    EXECUTE 'REVOKE ALL ON FUNCTION public.mytrend_dispatch_via_pg_net() FROM anon';
    EXECUTE 'REVOKE ALL ON FUNCTION public.mytrend_dispatch_pause(text) FROM anon';
    EXECUTE 'REVOKE ALL ON FUNCTION public.mytrend_dispatch_after_insert() FROM anon';
    EXECUTE 'REVOKE ALL ON public.mytrend_dispatch_control FROM anon';
  END IF;
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN
    EXECUTE 'REVOKE ALL ON FUNCTION public.mytrend_dispatch_via_pg_net() FROM authenticated';
    EXECUTE 'REVOKE ALL ON FUNCTION public.mytrend_dispatch_pause(text) FROM authenticated';
    EXECUTE 'REVOKE ALL ON FUNCTION public.mytrend_dispatch_after_insert() FROM authenticated';
    EXECUTE 'REVOKE ALL ON public.mytrend_dispatch_control FROM authenticated';
  END IF;
END $$;
