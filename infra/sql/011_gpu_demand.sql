-- Mytrend_AI hosted GPU controller: migration 011 (PostgreSQL 16 / Supabase). Run AFTER 001_jobs.sql and 010_gpu_controller.sql. IDEMPOTENT. NO password, NO outside call.
-- Applied by the OWNER with an admin connection; NOT applied by any tool in this repository. Records schema version 9. Roll back: infra/sql/rollback/011_gpu_demand_rollback.sql
-- One read-only function: how many jobs are queued and how many are processing. The controller role has no table access, so this is its only view of the job queue, and it shows
-- COUNTS ONLY (no job id, user, template or photo reference). A failed or missing answer is treated by the controller as "busy" (never as "idle").

CREATE OR REPLACE FUNCTION public.gpu_demand() RETURNS jsonb
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT jsonb_build_object('queued', count(*) FILTER (WHERE state = 'queued'), 'processing', count(*) FILTER (WHERE state = 'processing'), 'now', public.mytrend_now())
    FROM public.jobs WHERE state IN ('queued', 'processing') $$;

REVOKE ALL ON FUNCTION public.gpu_demand() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.gpu_demand() TO mytrend_controller;
DO $$ BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN REVOKE ALL ON FUNCTION public.gpu_demand() FROM anon; END IF;
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN REVOKE ALL ON FUNCTION public.gpu_demand() FROM authenticated; END IF;
END $$;

INSERT INTO public.mytrend_schema_version (version) VALUES (9) ON CONFLICT DO NOTHING;
