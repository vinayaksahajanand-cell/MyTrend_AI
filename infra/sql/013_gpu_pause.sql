-- Mytrend_AI hosted GPU controller: migration 013 (PostgreSQL 16 / Supabase). Run AFTER 001, 010, 011 and 012. IDEMPOTENT. NO password, NO outside call.
-- Applied by the OWNER with an admin connection; NOT applied by any tool in this repository. Records schema version 11. Roll back: infra/sql/rollback/013_gpu_pause_rollback.sql
--
-- Durable pause of automatic start. A readiness failure that a restart cannot fix (or a host-key mismatch, or repeated never-ready starts) is recorded HERE, in the database, so that a controller
-- restart or takeover cannot silently clear it. Rules:
--   * The table row exists with paused = false: there is NO default pause and no automatic reset.
--   * gpu_set_pause is fenced (the live controller lease) and idempotent (the first reason and time are kept; nothing is logged twice).
--   * The ONLY thing that clears the pause is gpu_clear_pause(note), which no application role may execute: the OWNER runs it with an admin connection, with a written note, and only when no
--     session is open (the Pod is verified stopped first). It also moves a baseline so that earlier failed starts are not counted again.
--   * gpu_open_session refuses ('paused') while paused, and also when the pause row is missing (fail closed). A restarted or taken-over controller therefore cannot reserve budget or start a Pod.
--   * gpu_pause_state reports the pause and consecutive_unready: closed sessions after the last session that ever became active (and after the baseline). The failure count survives a restart.

CREATE TABLE IF NOT EXISTS public.gpu_pause (
  id                  smallint PRIMARY KEY CHECK (id = 1),
  paused              boolean NOT NULL DEFAULT false,
  kind                text CHECK (kind IN ('readiness_fatal', 'readiness_persistent', 'start_failures')),
  reason              text CHECK (reason IS NULL OR length(reason) <= 200),
  session_id          bigint,
  set_by              text,
  set_fencing         bigint,
  set_at              double precision,
  cleared_at          double precision,
  cleared_by          text,
  clear_note          text CHECK (clear_note IS NULL OR length(clear_note) <= 300),
  baseline_session_id bigint NOT NULL DEFAULT 0,
  CHECK (NOT paused OR (kind IS NOT NULL AND set_at IS NOT NULL))
);
INSERT INTO public.gpu_pause (id) VALUES (1) ON CONFLICT DO NOTHING;

CREATE OR REPLACE FUNCTION public.gpu_set_pause(p_holder text, p_fencing bigint, p_session bigint, p_kind text, p_reason text) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t double precision := public.mytrend_now(); cur public.gpu_pause%ROWTYPE;
BEGIN
  IF p_kind IS NULL OR p_kind NOT IN ('readiness_fatal', 'readiness_persistent', 'start_failures') THEN RETURN jsonb_build_object('ok', false, 'reason', 'bad_argument'); END IF;
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, 0) THEN RETURN jsonb_build_object('ok', false, 'reason', 'stale_lease'); END IF;
  IF p_session IS NOT NULL AND NOT EXISTS (SELECT 1 FROM public.gpu_session WHERE id = p_session) THEN RETURN jsonb_build_object('ok', false, 'reason', 'no_session'); END IF;
  SELECT * INTO cur FROM public.gpu_pause WHERE id = 1 FOR UPDATE;
  IF NOT FOUND THEN RETURN jsonb_build_object('ok', false, 'reason', 'no_pause_row'); END IF;
  IF cur.paused THEN RETURN jsonb_build_object('ok', true, 'already', true, 'kind', cur.kind); END IF;
  UPDATE public.gpu_pause SET paused = true, kind = p_kind, reason = left(coalesce(p_reason, ''), 200), session_id = p_session, set_by = p_holder, set_fencing = p_fencing, set_at = t,
         cleared_at = NULL, cleared_by = NULL, clear_note = NULL WHERE id = 1;
  PERFORM public.gpu_log(p_session, 'gpu_paused', p_holder, p_fencing, p_kind || ': ' || left(coalesce(p_reason, ''), 200));
  RETURN jsonb_build_object('ok', true, 'already', false, 'kind', p_kind);
END $$;

CREATE OR REPLACE FUNCTION public.gpu_pause_state() RETURNS jsonb
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT jsonb_build_object(
    'paused', p.paused, 'kind', p.kind, 'reason', p.reason, 'set_at', p.set_at, 'session_id', p.session_id,
    'consecutive_unready', (SELECT count(*) FROM public.gpu_session s
                             WHERE s.state IN ('ended', 'abandoned')
                               AND s.id > greatest(coalesce((SELECT max(r.id) FROM public.gpu_session r WHERE r.ready_at IS NOT NULL), 0), p.baseline_session_id)))
    FROM public.gpu_pause p WHERE p.id = 1 $$;

-- OWNER ONLY. Not granted to any application role (see the privilege block). Needs a written note and no open session.
CREATE OR REPLACE FUNCTION public.gpu_clear_pause(p_note text) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t double precision := public.mytrend_now(); cur public.gpu_pause%ROWTYPE; top bigint;
BEGIN
  IF p_note IS NULL OR length(btrim(p_note)) < 10 OR length(p_note) > 300 THEN RETURN jsonb_build_object('ok', false, 'reason', 'note_required'); END IF;
  SELECT * INTO cur FROM public.gpu_pause WHERE id = 1 FOR UPDATE;
  IF NOT FOUND THEN RETURN jsonb_build_object('ok', false, 'reason', 'no_pause_row'); END IF;
  IF NOT cur.paused THEN RETURN jsonb_build_object('ok', false, 'reason', 'not_paused'); END IF;
  IF EXISTS (SELECT 1 FROM public.gpu_session WHERE state NOT IN ('ended', 'abandoned')) THEN RETURN jsonb_build_object('ok', false, 'reason', 'session_open'); END IF;
  SELECT coalesce(max(id), 0) INTO top FROM public.gpu_session;
  UPDATE public.gpu_pause SET paused = false, cleared_at = t, cleared_by = session_user, clear_note = btrim(p_note), baseline_session_id = top WHERE id = 1;
  PERFORM public.gpu_log(NULL, 'gpu_pause_cleared', session_user, NULL, left(btrim(p_note), 200));
  RETURN jsonb_build_object('ok', true, 'baseline_session_id', top);
END $$;

-- gpu_open_session: the migration-010 body, plus ONE early check (marked "013"). A missing pause row counts as paused.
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

-- privileges: the controller may set the pause and read its state; NOBODY but the owner may clear it. The table is closed to every application role (RLS on, no policy).
DO $$
DECLARE r record;
BEGIN
  FOR r IN SELECT p.oid::regprocedure AS sig, p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'public' AND p.proname IN ('gpu_set_pause', 'gpu_pause_state', 'gpu_clear_pause', 'gpu_open_session') LOOP
    EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', r.sig);
    IF r.proname <> 'gpu_clear_pause' THEN EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO mytrend_controller', r.sig); END IF;
    IF r.proname = 'gpu_clear_pause' THEN
      EXECUTE format('REVOKE ALL ON FUNCTION %s FROM mytrend_controller', r.sig);
      IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'mytrend_worker') THEN EXECUTE format('REVOKE ALL ON FUNCTION %s FROM mytrend_worker', r.sig); END IF;
    END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN EXECUTE format('REVOKE ALL ON FUNCTION %s FROM anon', r.sig); END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN EXECUTE format('REVOKE ALL ON FUNCTION %s FROM authenticated', r.sig); END IF;
  END LOOP;
  REVOKE ALL ON TABLE public.gpu_pause FROM PUBLIC;
  REVOKE ALL ON TABLE public.gpu_pause FROM mytrend_controller;
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'mytrend_worker') THEN REVOKE ALL ON TABLE public.gpu_pause FROM mytrend_worker; END IF;
  ALTER TABLE public.gpu_pause ENABLE ROW LEVEL SECURITY;
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN REVOKE ALL ON TABLE public.gpu_pause FROM anon; END IF;
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN REVOKE ALL ON TABLE public.gpu_pause FROM authenticated; END IF;
END $$;

INSERT INTO public.mytrend_schema_version (version) VALUES (11) ON CONFLICT DO NOTHING;
