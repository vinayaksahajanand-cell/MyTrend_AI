-- ROLLBACK of infra/sql/013_gpu_pause.sql. Run by the OWNER with an admin connection ONLY.
-- READ FIRST: this DELETES the durable pause record and its history (who paused, why, who cleared it). Afterwards NOTHING stops a restarted controller from starting a Pod that failed readiness
-- before: if the pause was set for a reason that is not fixed, fix it first. Before running it: stop every controller and confirm in the provider console that the Pod is STOPPED.
-- Order: migration 014 must be rolled back FIRST (it builds on this one); this script refuses to run while schema version 12 is recorded.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM public.mytrend_schema_version WHERE version = 12) THEN
    RAISE EXCEPTION 'roll back migration 014 first (infra/sql/rollback/014_gpu_ready_gate_rollback.sql)';
  END IF;
END $$;

-- gpu_open_session: the migration-010 body, restored exactly.
CREATE OR REPLACE FUNCTION public.gpu_open_session(p_holder text, p_fencing bigint, p_pod_id text, p_rate numeric, p_req_session_cap numeric, p_req_daily_cap numeric,
                                                   p_req_max_starts integer, p_expected_job_s double precision, p_margin_usd numeric) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t double precision := public.mytrend_now(); d0 double precision; lim public.gpu_limits%ROWTYPE; l public.gpu_controller_lease%ROWTYPE;
        spent numeric; starts integer; need numeric; room numeric; reserved numeric; sid bigint;
BEGIN
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, 0) THEN RETURN jsonb_build_object('ok', false, 'reason', 'stale_lease'); END IF;
  SELECT * INTO l FROM public.gpu_controller_lease WHERE name = 'gpu-controller';
  IF l.recovered_fencing <> p_fencing THEN RETURN jsonb_build_object('ok', false, 'reason', 'recovery_pending'); END IF;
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

DROP FUNCTION IF EXISTS public.gpu_clear_pause(text);
DROP FUNCTION IF EXISTS public.gpu_pause_state();
DROP FUNCTION IF EXISTS public.gpu_set_pause(text, bigint, bigint, text, text);
DROP TABLE IF EXISTS public.gpu_pause;
DELETE FROM public.mytrend_schema_version WHERE version = 11;
