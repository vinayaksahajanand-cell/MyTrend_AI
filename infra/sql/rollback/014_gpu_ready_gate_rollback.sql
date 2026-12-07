-- ROLLBACK of infra/sql/014_gpu_ready_gate.sql. Run by the OWNER with an admin connection ONLY. Run it BEFORE the 013 rollback.
-- READ FIRST: afterwards (a) the database no longer forces a session through gpu_mark_ready, (b) a never-ready session no longer blocks claims, and (c) the claim guard on public.jobs is gone, so a
-- worker without GPU_CLAIM_GATE_ENABLED can again claim jobs while a hosted session drains or stops. The stored readiness evidence is DROPPED with its column.
-- Before running it: stop every controller and confirm in the provider console that the Pod is STOPPED. No job data is touched.

DROP TRIGGER IF EXISTS mytrend_jobs_gpu_claim_guard ON public.jobs;
DROP TRIGGER IF EXISTS gpu_session_ready_guard ON public.gpu_session;
DROP FUNCTION IF EXISTS public.gpu_gate_guard_ok();
DROP FUNCTION IF EXISTS public.gpu_mark_ready(text, bigint, bigint, jsonb);
DROP FUNCTION IF EXISTS public.mytrend_jobs_gpu_claim_guard();
DROP FUNCTION IF EXISTS public.gpu_session_ready_guard();

-- gpu_claims_blocked: the migration-012 body, restored exactly.
CREATE OR REPLACE FUNCTION public.gpu_claims_blocked() RETURNS boolean
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT EXISTS (
    SELECT 1 FROM public.gpu_claim_gate g
      JOIN public.gpu_controller_lease l ON l.name = 'gpu-controller' AND l.holder = g.holder AND l.fencing_token = g.fencing_token
     WHERE g.blocked_until > public.mytrend_now() AND l.lease_until > public.mytrend_now()
       AND EXISTS (SELECT 1 FROM public.gpu_session s WHERE s.state IN ('draining', 'stopping') AND s.fencing_token = g.fencing_token)) $$;

-- gpu_set_session_state: the migration-010 body, restored exactly.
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

-- gpu_open_session: the migration-013 body, restored exactly.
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

ALTER TABLE public.gpu_session DROP COLUMN IF EXISTS ready_evidence;
DELETE FROM public.mytrend_schema_version WHERE version = 12;
