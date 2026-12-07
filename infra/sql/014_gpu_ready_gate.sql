-- Mytrend_AI hosted GPU controller: migration 014 (PostgreSQL 16 / Supabase). Run AFTER 001, 003, 010, 011, 012 and 013. IDEMPOTENT. NO password, NO outside call.
-- Applied by the OWNER with an admin connection; NOT applied by any tool in this repository. Records schema version 12. Roll back: infra/sql/rollback/014_gpu_ready_gate_rollback.sql
-- Apply it with NO open GPU session and the controller stopped.
--
-- (1) READY BEFORE ACTIVE, enforced by the database. gpu_mark_ready is the ONLY route from starting/initializing to active:
--       * gpu_set_session_state refuses 'active' for a session that never was active (ready_at IS NULL): reason use_mark_ready;
--       * a trigger on gpu_session refuses ANY other write that would do it (a session starts in 'starting'; first activation needs ready_at AND ready_evidence set together; both are then immutable).
--     gpu_mark_ready checks: lease fencing, recovery done, the claim guard installed (below), no durable pause (013), session ownership and state, no unresolved provider action, and the SHAPE of the
--     evidence. SHAPE ONLY: the database cannot know whether the values are genuine. The controller derives them independently of anything it is told (worker/gpu_readiness.py, worker/gpu_controller.py).
-- (2) CLAIM GATE for a session that has not become active. gpu_claims_blocked() is also TRUE while ANY open session has ready_at IS NULL (starting, initializing, and the stopping that follows a failed
--     initialization), with NO TTL and NO lease condition: a crash cannot open it. It opens when the session becomes active (gpu_mark_ready) or ends. The 012 rule for draining/stopping is unchanged.
-- (3) CLAIM GUARD in the database, independent of worker configuration: a trigger on public.jobs refuses (SQLSTATE MT001) any queued -> processing change while gpu_claims_blocked(). Every claim path
--     of the application is such an UPDATE (worker/store_pg.py), so a worker with GPU_CLAIM_GATE_ENABLED off or unset is protected too. gpu_gate_guard_ok() reports that both triggers exist and are
--     enabled; gpu_open_session ('guard_missing') and gpu_mark_ready refuse otherwise. Superusers, the table owner and session_replication_role = replica can still bypass a trigger.

ALTER TABLE public.gpu_session ADD COLUMN IF NOT EXISTS ready_evidence jsonb;

CREATE OR REPLACE FUNCTION public.gpu_session_ready_guard() RETURNS trigger LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.state <> 'starting' OR NEW.ready_at IS NOT NULL OR NEW.ready_evidence IS NOT NULL THEN
      RAISE EXCEPTION 'a GPU session starts in state starting' USING ERRCODE = 'MT002';
    END IF;
    RETURN NEW;
  END IF;
  IF NEW.state = 'active' AND OLD.state IN ('starting', 'initializing') THEN
    IF NEW.ready_at IS NULL OR NEW.ready_evidence IS NULL OR OLD.ready_evidence IS NOT NULL THEN
      RAISE EXCEPTION 'ready_before_active: a session becomes active only through gpu_mark_ready' USING ERRCODE = 'MT002';
    END IF;
  END IF;
  IF OLD.ready_at IS NULL AND NEW.ready_at IS NOT NULL AND (NEW.state <> 'active' OR NEW.ready_evidence IS NULL) THEN
    RAISE EXCEPTION 'ready_at may only be set together with the readiness evidence' USING ERRCODE = 'MT002';
  END IF;
  IF OLD.ready_at IS NOT NULL AND NEW.ready_at IS DISTINCT FROM OLD.ready_at THEN
    RAISE EXCEPTION 'ready_at cannot change once set' USING ERRCODE = 'MT002';
  END IF;
  IF OLD.ready_evidence IS NOT NULL AND NEW.ready_evidence IS DISTINCT FROM OLD.ready_evidence THEN
    RAISE EXCEPTION 'ready_evidence cannot change once set' USING ERRCODE = 'MT002';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS gpu_session_ready_guard ON public.gpu_session;
CREATE TRIGGER gpu_session_ready_guard BEFORE INSERT OR UPDATE ON public.gpu_session FOR EACH ROW EXECUTE FUNCTION public.gpu_session_ready_guard();

-- gpu_claims_blocked: the 012 condition, verbatim, OR a session that has not become active.
CREATE OR REPLACE FUNCTION public.gpu_claims_blocked() RETURNS boolean
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT EXISTS (
    SELECT 1 FROM public.gpu_claim_gate g
      JOIN public.gpu_controller_lease l ON l.name = 'gpu-controller' AND l.holder = g.holder AND l.fencing_token = g.fencing_token
     WHERE g.blocked_until > public.mytrend_now() AND l.lease_until > public.mytrend_now()
       AND EXISTS (SELECT 1 FROM public.gpu_session s WHERE s.state IN ('draining', 'stopping') AND s.fencing_token = g.fencing_token))
  OR EXISTS (SELECT 1 FROM public.gpu_session s WHERE s.state NOT IN ('ended', 'abandoned') AND s.ready_at IS NULL) $$;

CREATE OR REPLACE FUNCTION public.mytrend_jobs_gpu_claim_guard() RETURNS trigger LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
  IF public.gpu_claims_blocked() THEN RAISE EXCEPTION 'gpu_claims_blocked' USING ERRCODE = 'MT001'; END IF;     -- an error inside gpu_claims_blocked() also fails the claim: closed
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS mytrend_jobs_gpu_claim_guard ON public.jobs;
CREATE TRIGGER mytrend_jobs_gpu_claim_guard BEFORE UPDATE OF state ON public.jobs FOR EACH ROW
  WHEN (OLD.state = 'queued' AND NEW.state = 'processing') EXECUTE FUNCTION public.mytrend_jobs_gpu_claim_guard();

CREATE OR REPLACE FUNCTION public.gpu_gate_guard_ok() RETURNS boolean
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT EXISTS (SELECT 1 FROM pg_trigger t WHERE t.tgrelid = 'public.jobs'::regclass AND t.tgname = 'mytrend_jobs_gpu_claim_guard' AND NOT t.tgisinternal AND t.tgenabled = 'O')
     AND EXISTS (SELECT 1 FROM pg_trigger t WHERE t.tgrelid = 'public.gpu_session'::regclass AND t.tgname = 'gpu_session_ready_guard' AND NOT t.tgisinternal AND t.tgenabled = 'O') $$;

-- gpu_set_session_state: the migration-010 body, plus ONE check after the transition table (marked "014").
CREATE OR REPLACE FUNCTION public.gpu_set_session_state(p_holder text, p_fencing bigint, p_session bigint, p_new text, p_reason text) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t double precision := public.mytrend_now(); s public.gpu_session%ROWTYPE; allowed boolean; terminal boolean;
BEGIN
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, 0) THEN RETURN jsonb_build_object('ok', false, 'reason', 'stale_lease'); END IF;
  SELECT * INTO s FROM public.gpu_session WHERE id = p_session FOR UPDATE;
  IF NOT FOUND THEN RETURN jsonb_build_object('ok', false, 'reason', 'no_session'); END IF;
  IF s.fencing_token <> p_fencing THEN RETURN jsonb_build_object('ok', false, 'reason', 'not_owner'); END IF;          -- a session of an earlier controller must be adopted first
  allowed := CASE s.state
    WHEN 'starting'     THEN p_new IN ('initializing','stopping','ended','abandoned')
    WHEN 'initializing' THEN p_new IN ('active','stopping','ended','abandoned')
    WHEN 'active'       THEN p_new IN ('draining','stopping','ended','abandoned')
    WHEN 'draining'     THEN p_new IN ('active','stopping','ended','abandoned')
    WHEN 'stopping'     THEN p_new IN ('ended','abandoned')
    ELSE false END;
  IF NOT allowed THEN RETURN jsonb_build_object('ok', false, 'reason', 'bad_transition', 'from', s.state); END IF;
  IF p_new = 'active' AND s.ready_at IS NULL THEN RETURN jsonb_build_object('ok', false, 'reason', 'use_mark_ready'); END IF;      -- 014
  terminal := p_new IN ('ended','abandoned');
  IF terminal AND EXISTS (SELECT 1 FROM public.gpu_action WHERE session_id = s.id AND state IN ('intended','authorized','unknown')) THEN
    RETURN jsonb_build_object('ok', false, 'reason', 'action_pending');                    -- the cost of a possibly-running Pod is never closed while a provider call is unresolved
  END IF;
  UPDATE public.gpu_session SET state = p_new,
         ready_at = CASE WHEN p_new = 'active' AND ready_at IS NULL THEN t ELSE ready_at END,
         stop_requested_at = CASE WHEN p_new = 'stopping' AND stop_requested_at IS NULL THEN t ELSE stop_requested_at END,
         ended_at = CASE WHEN terminal THEN t ELSE ended_at END,
         end_reason = CASE WHEN terminal THEN left(p_reason, 200) ELSE end_reason END,
         est_cost_usd = CASE WHEN terminal THEN round(((t - started_at) / 3600.0)::numeric * rate_usd_per_hour, 4) ELSE est_cost_usd END
   WHERE id = s.id;
  PERFORM public.gpu_log(s.id, 'session_' || p_new, p_holder, p_fencing, p_reason);
  RETURN jsonb_build_object('ok', true, 'state', p_new);
END $$;

-- The ONLY route to the first activation.
CREATE OR REPLACE FUNCTION public.gpu_mark_ready(p_holder text, p_fencing bigint, p_session bigint, p_evidence jsonb) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t double precision := public.mytrend_now(); s public.gpu_session%ROWTYPE; l public.gpu_controller_lease%ROWTYPE;
BEGIN
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, 0) THEN RETURN jsonb_build_object('ok', false, 'reason', 'stale_lease'); END IF;
  SELECT * INTO l FROM public.gpu_controller_lease WHERE name = 'gpu-controller';
  IF l.recovered_fencing <> p_fencing THEN RETURN jsonb_build_object('ok', false, 'reason', 'recovery_pending'); END IF;
  IF NOT public.gpu_gate_guard_ok() THEN RETURN jsonb_build_object('ok', false, 'reason', 'guard_missing'); END IF;
  IF (SELECT paused FROM public.gpu_pause WHERE id = 1) IS NOT FALSE THEN RETURN jsonb_build_object('ok', false, 'reason', 'paused'); END IF;
  SELECT * INTO s FROM public.gpu_session WHERE id = p_session FOR UPDATE;
  IF NOT FOUND THEN RETURN jsonb_build_object('ok', false, 'reason', 'no_session'); END IF;
  IF s.fencing_token <> p_fencing THEN RETURN jsonb_build_object('ok', false, 'reason', 'not_owner'); END IF;
  IF s.state <> 'initializing' OR s.ready_at IS NOT NULL THEN RETURN jsonb_build_object('ok', false, 'reason', 'bad_transition', 'from', s.state); END IF;
  IF EXISTS (SELECT 1 FROM public.gpu_action WHERE session_id = s.id AND state IN ('intended','authorized','unknown')) THEN RETURN jsonb_build_object('ok', false, 'reason', 'action_pending'); END IF;
  IF p_evidence IS NULL OR jsonb_typeof(p_evidence) <> 'object' OR length(p_evidence::text) > 1500
     OR coalesce(p_evidence->>'manifest_sha256', '') !~ '^[0-9a-f]{64}$'
     OR coalesce(p_evidence->>'agent_sha256', '') !~ '^[0-9a-f]{64}$'
     OR coalesce(p_evidence->>'host_key_fingerprint', '') !~ '^SHA256:[A-Za-z0-9+/]{43}$'
     OR coalesce(p_evidence->>'pod_boot', '') !~ '^[A-Za-z0-9:._-]{8,128}$'
     OR coalesce(p_evidence->>'models_checked', '') !~ '^[0-9]{1,3}$' OR (p_evidence->>'models_checked')::integer < 1 THEN
    RETURN jsonb_build_object('ok', false, 'reason', 'bad_evidence');
  END IF;
  UPDATE public.gpu_session SET state = 'active', ready_at = t, ready_evidence = p_evidence WHERE id = s.id;
  PERFORM public.gpu_log(s.id, 'session_active', p_holder, p_fencing, format('verified: %s models, boot %s', p_evidence->>'models_checked', left(p_evidence->>'pod_boot', 40)));
  RETURN jsonb_build_object('ok', true, 'state', 'active');
END $$;

-- gpu_open_session: the migration-013 body, plus ONE check (marked "014"): no session opens while the database guard is missing or disabled.
CREATE OR REPLACE FUNCTION public.gpu_open_session(p_holder text, p_fencing bigint, p_pod_id text, p_rate numeric, p_req_session_cap numeric, p_req_daily_cap numeric,
                                                   p_req_max_starts integer, p_expected_job_s double precision, p_margin_usd numeric) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t double precision := public.mytrend_now(); d0 double precision; lim public.gpu_limits%ROWTYPE; l public.gpu_controller_lease%ROWTYPE;
        spent numeric; starts integer; need numeric; room numeric; reserved numeric; sid bigint;
BEGIN
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, 0) THEN RETURN jsonb_build_object('ok', false, 'reason', 'stale_lease'); END IF;
  SELECT * INTO l FROM public.gpu_controller_lease WHERE name = 'gpu-controller';
  IF l.recovered_fencing <> p_fencing THEN RETURN jsonb_build_object('ok', false, 'reason', 'recovery_pending'); END IF;
  IF (SELECT paused FROM public.gpu_pause WHERE id = 1) IS NOT FALSE THEN RETURN jsonb_build_object('ok', false, 'reason', 'paused'); END IF;      -- 013
  IF NOT public.gpu_gate_guard_ok() THEN RETURN jsonb_build_object('ok', false, 'reason', 'guard_missing'); END IF;                                  -- 014
  IF p_pod_id IS NULL OR p_pod_id !~ '^[a-z0-9]{6,32}$' OR p_rate IS NULL OR p_rate <= 0 OR p_req_session_cap IS NULL OR p_req_session_cap <= 0 OR p_req_daily_cap IS NULL OR p_req_daily_cap <= 0
     OR p_req_max_starts IS NULL OR p_req_max_starts <= 0 OR p_expected_job_s IS NULL OR p_expected_job_s < 0 OR p_margin_usd IS NULL OR p_margin_usd < 0 THEN
    RETURN jsonb_build_object('ok', false, 'reason', 'bad_argument');
  END IF;
  SELECT * INTO lim FROM public.gpu_limits WHERE id = 1;
  IF NOT FOUND THEN RETURN jsonb_build_object('ok', false, 'reason', 'no_limits'); END IF;
  IF p_rate > lim.rate_ceiling_per_hour THEN RETURN jsonb_build_object('ok', false, 'reason', 'rate_above_ceiling'); END IF;
  IF p_req_session_cap > lim.session_cap_usd OR p_req_daily_cap > lim.daily_cap_usd OR p_req_max_starts > lim.max_starts_per_day THEN
    RETURN jsonb_build_object('ok', false, 'reason', 'policy_above_ceiling');
  END IF;
  IF EXISTS (SELECT 1 FROM public.gpu_session WHERE state NOT IN ('ended','abandoned')) THEN RETURN jsonb_build_object('ok', false, 'reason', 'session_open'); END IF;
  d0 := public.gpu_day_start(t);
  SELECT count(*)::integer INTO starts FROM public.gpu_session WHERE started_at >= d0 AND started_at < d0 + 86400.0;
  IF starts >= p_req_max_starts THEN RETURN jsonb_build_object('ok', false, 'reason', 'daily_start_limit', 'starts_today', starts); END IF;
  spent := public.gpu_spend_in_day(d0, t);
  need := (p_expected_job_s / 3600.0)::numeric * p_rate + p_margin_usd;                      -- room for startup plus at least one job
  room := p_req_daily_cap - spent;
  IF room < need THEN RETURN jsonb_build_object('ok', false, 'reason', 'daily_budget', 'spent_usd', spent); END IF;
  reserved := least(p_req_session_cap, room);
  IF reserved < need THEN RETURN jsonb_build_object('ok', false, 'reason', 'session_budget', 'spent_usd', spent); END IF;
  BEGIN
    INSERT INTO public.gpu_session (pod_id, controller_id, fencing_token, state, rate_usd_per_hour, reserved_usd, started_at)
    VALUES (p_pod_id, p_holder, p_fencing, 'starting', p_rate, round(reserved, 4), t) RETURNING id INTO sid;
  EXCEPTION WHEN unique_violation THEN
    RETURN jsonb_build_object('ok', false, 'reason', 'session_open');
  END;
  PERFORM public.gpu_log(sid, 'session_opened', p_holder, p_fencing, format('reserved %s of room %s, spent %s', round(reserved, 4), round(room, 4), round(spent, 4)));
  RETURN jsonb_build_object('ok', true, 'session_id', sid, 'reserved_usd', round(reserved, 4), 'spent_usd', round(spent, 4), 'starts_today', starts + 1);
END $$;

-- privileges: the controller may call gpu_mark_ready and gpu_gate_guard_ok; no worker, anon or authenticated role may. The trigger functions are not callable by anybody.
DO $$
DECLARE r record;
BEGIN
  FOR r IN SELECT p.oid::regprocedure AS sig, p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'public' AND p.proname IN ('gpu_mark_ready', 'gpu_gate_guard_ok', 'gpu_session_ready_guard', 'mytrend_jobs_gpu_claim_guard', 'gpu_set_session_state', 'gpu_open_session', 'gpu_claims_blocked') LOOP
    EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', r.sig);
    IF r.proname IN ('gpu_mark_ready', 'gpu_gate_guard_ok', 'gpu_set_session_state', 'gpu_open_session', 'gpu_claims_blocked') THEN EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO mytrend_controller', r.sig); END IF;
    IF r.proname = 'gpu_claims_blocked' THEN EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO mytrend_worker', r.sig); END IF;                -- as in 012
    IF r.proname IN ('gpu_mark_ready', 'gpu_gate_guard_ok', 'gpu_session_ready_guard', 'mytrend_jobs_gpu_claim_guard') AND EXISTS (SELECT FROM pg_roles WHERE rolname = 'mytrend_worker') THEN
      EXECUTE format('REVOKE ALL ON FUNCTION %s FROM mytrend_worker', r.sig);
    END IF;
    IF r.proname IN ('gpu_session_ready_guard', 'mytrend_jobs_gpu_claim_guard') THEN EXECUTE format('REVOKE ALL ON FUNCTION %s FROM mytrend_controller', r.sig); END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN EXECUTE format('REVOKE ALL ON FUNCTION %s FROM anon', r.sig); END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN EXECUTE format('REVOKE ALL ON FUNCTION %s FROM authenticated', r.sig); END IF;
  END LOOP;
END $$;

INSERT INTO public.mytrend_schema_version (version) VALUES (12) ON CONFLICT DO NOTHING;
