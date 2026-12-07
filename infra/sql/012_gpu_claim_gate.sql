-- Mytrend_AI hosted GPU controller: migration 012 (PostgreSQL 16 / Supabase). Run AFTER 001, 010 and 011. IDEMPOTENT. NO password, NO outside call.
-- Applied by the OWNER with an admin connection; NOT applied by any tool in this repository. Records schema version 10. Roll back: infra/sql/rollback/012_gpu_claim_gate_rollback.sql
--
-- Claim gate: while the hosted controller DRAINS or STOPS the Pod, workers must not claim new jobs. Nothing is blocked unless a worker is configured to ask (GPU_CLAIM_GATE_ENABLED, see worker/store_pg.py),
-- and only heartbeat/progress/complete/fail of jobs ALREADY claimed are untouched: running jobs finish under their existing leases, retries and fencing (no job function is changed here).
--
-- The gate can never stay stuck. gpu_claims_blocked() is true only while ALL of these hold, each judged on the database clock:
--   (1) the gate row has not expired (blocked_until, set a short time ahead and renewed by the controller each tick),
--   (2) the controller lease is unexpired and is still held by the same holder with the same fencing token,
--   (3) an open session of that same token is in state draining or stopping.
-- A crashed controller stops renewing: the gate lapses by (1) and (2) within its TTL. A takeover raises the token: (2) is false at once. A session that returns to active or ends: (3) is false at once.
-- The idle stop itself (gpu_stop_if_idle) counts queued and processing jobs inside the same transaction that moves the session to stopping, while the gate is held: a claim that started before the gate
-- became visible leaves its job counted as queued or processing until it commits, so such a job is never missed.

CREATE TABLE IF NOT EXISTS public.gpu_claim_gate (
  id            smallint PRIMARY KEY CHECK (id = 1),
  holder        text,
  fencing_token bigint NOT NULL DEFAULT 0,
  blocked_until double precision
);
INSERT INTO public.gpu_claim_gate (id) VALUES (1) ON CONFLICT DO NOTHING;

CREATE OR REPLACE FUNCTION public.gpu_claims_blocked() RETURNS boolean
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT EXISTS (
    SELECT 1 FROM public.gpu_claim_gate g
      JOIN public.gpu_controller_lease l ON l.name = 'gpu-controller' AND l.holder = g.holder AND l.fencing_token = g.fencing_token
     WHERE g.blocked_until > public.mytrend_now() AND l.lease_until > public.mytrend_now()
       AND EXISTS (SELECT 1 FROM public.gpu_session s WHERE s.state IN ('draining', 'stopping') AND s.fencing_token = g.fencing_token)) $$;

-- active -> draining and the gate, in ONE transaction. Called again while draining it only renews the gate.
CREATE OR REPLACE FUNCTION public.gpu_begin_drain(p_holder text, p_fencing bigint, p_session bigint, p_ttl_s double precision) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t double precision := public.mytrend_now(); s public.gpu_session%ROWTYPE;
BEGIN
  IF p_ttl_s IS NULL OR p_ttl_s < 5 OR p_ttl_s > 300 THEN RETURN jsonb_build_object('ok', false, 'reason', 'bad_argument'); END IF;
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, 0) THEN RETURN jsonb_build_object('ok', false, 'reason', 'stale_lease'); END IF;
  SELECT * INTO s FROM public.gpu_session WHERE id = p_session FOR UPDATE;
  IF NOT FOUND THEN RETURN jsonb_build_object('ok', false, 'reason', 'no_session'); END IF;
  IF s.fencing_token <> p_fencing THEN RETURN jsonb_build_object('ok', false, 'reason', 'not_owner'); END IF;
  IF s.state NOT IN ('active', 'draining') THEN RETURN jsonb_build_object('ok', false, 'reason', 'bad_transition', 'from', s.state); END IF;
  UPDATE public.gpu_claim_gate SET holder = p_holder, fencing_token = p_fencing, blocked_until = t + p_ttl_s WHERE id = 1;
  IF s.state = 'active' THEN
    UPDATE public.gpu_session SET state = 'draining' WHERE id = s.id;
    PERFORM public.gpu_log(s.id, 'session_draining', p_holder, p_fencing, 'claims blocked');
  END IF;
  RETURN jsonb_build_object('ok', true, 'blocked_until', t + p_ttl_s);
END $$;

-- Renew the gate while the session is draining or stopping (the controller calls this every tick).
CREATE OR REPLACE FUNCTION public.gpu_hold_gate(p_holder text, p_fencing bigint, p_ttl_s double precision) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t double precision := public.mytrend_now();
BEGIN
  IF p_ttl_s IS NULL OR p_ttl_s < 5 OR p_ttl_s > 300 THEN RETURN jsonb_build_object('ok', false, 'reason', 'bad_argument'); END IF;
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, 0) THEN RETURN jsonb_build_object('ok', false, 'reason', 'stale_lease'); END IF;
  IF NOT EXISTS (SELECT 1 FROM public.gpu_session WHERE state IN ('draining', 'stopping') AND fencing_token = p_fencing) THEN RETURN jsonb_build_object('ok', false, 'reason', 'no_drain'); END IF;
  UPDATE public.gpu_claim_gate SET holder = p_holder, fencing_token = p_fencing, blocked_until = t + p_ttl_s WHERE id = 1;
  RETURN jsonb_build_object('ok', true, 'blocked_until', t + p_ttl_s);
END $$;

-- draining -> stopping, ONLY if no job is queued or processing right now (counted in this transaction) and the gate is held by this controller. Otherwise nothing changes and the caller returns to active.
CREATE OR REPLACE FUNCTION public.gpu_stop_if_idle(p_holder text, p_fencing bigint, p_session bigint, p_reason text) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t double precision := public.mytrend_now(); s public.gpu_session%ROWTYPE; g public.gpu_claim_gate%ROWTYPE; q bigint; pr bigint;
BEGIN
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, 0) THEN RETURN jsonb_build_object('ok', false, 'reason', 'stale_lease'); END IF;
  SELECT * INTO s FROM public.gpu_session WHERE id = p_session FOR UPDATE;
  IF NOT FOUND THEN RETURN jsonb_build_object('ok', false, 'reason', 'no_session'); END IF;
  IF s.fencing_token <> p_fencing THEN RETURN jsonb_build_object('ok', false, 'reason', 'not_owner'); END IF;
  IF s.state <> 'draining' THEN RETURN jsonb_build_object('ok', false, 'reason', 'bad_transition', 'from', s.state); END IF;
  SELECT * INTO g FROM public.gpu_claim_gate WHERE id = 1;
  IF g.holder IS DISTINCT FROM p_holder OR g.fencing_token <> p_fencing OR g.blocked_until IS NULL OR g.blocked_until <= t THEN RETURN jsonb_build_object('ok', false, 'reason', 'gate_not_held'); END IF;
  SELECT count(*) FILTER (WHERE state = 'queued'), count(*) FILTER (WHERE state = 'processing') INTO q, pr FROM public.jobs WHERE state IN ('queued', 'processing');
  IF q > 0 OR pr > 0 THEN RETURN jsonb_build_object('ok', false, 'reason', 'busy', 'queued', q, 'processing', pr); END IF;
  UPDATE public.gpu_session SET state = 'stopping', stop_requested_at = coalesce(stop_requested_at, t) WHERE id = s.id;
  UPDATE public.gpu_claim_gate SET blocked_until = greatest(blocked_until, t + 60) WHERE id = 1;
  PERFORM public.gpu_log(s.id, 'session_stopping', p_holder, p_fencing, left(coalesce(p_reason, 'idle after drain'), 200));
  RETURN jsonb_build_object('ok', true, 'state', 'stopping');
END $$;

DO $$
DECLARE r record;
BEGIN
  FOR r IN SELECT p.oid::regprocedure AS sig, p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'public' AND p.proname IN ('gpu_claims_blocked', 'gpu_begin_drain', 'gpu_hold_gate', 'gpu_stop_if_idle') LOOP
    EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', r.sig);
    EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO mytrend_controller', r.sig);
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN EXECUTE format('REVOKE ALL ON FUNCTION %s FROM anon', r.sig); END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN EXECUTE format('REVOKE ALL ON FUNCTION %s FROM authenticated', r.sig); END IF;
  END LOOP;
  GRANT EXECUTE ON FUNCTION public.gpu_claims_blocked() TO mytrend_worker;            -- the worker can ask; it cannot read or change the gate row
  REVOKE ALL ON TABLE public.gpu_claim_gate FROM PUBLIC;
  REVOKE ALL ON TABLE public.gpu_claim_gate FROM mytrend_controller;
  REVOKE ALL ON TABLE public.gpu_claim_gate FROM mytrend_worker;
  ALTER TABLE public.gpu_claim_gate ENABLE ROW LEVEL SECURITY;
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN REVOKE ALL ON TABLE public.gpu_claim_gate FROM anon; END IF;
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN REVOKE ALL ON TABLE public.gpu_claim_gate FROM authenticated; END IF;
END $$;

INSERT INTO public.mytrend_schema_version (version) VALUES (10) ON CONFLICT DO NOTHING;
