-- Mytrend_AI hosted GPU controller: migration 010 (PostgreSQL 16 / Supabase). Run AFTER 001_jobs.sql. IDEMPOTENT. Contains NO password, NO outside call and NO limit values.
-- Applied by the OWNER with an admin connection; NOT applied by any tool in this repository. Records schema version 8. Roll back: infra/sql/rollback/010_gpu_controller_rollback.sql
-- (read its warning first: dropping the tables erases the spend history that the daily budget is computed from).
--
-- What it stores (design: docs/GPU_LEDGER.md):
--   gpu_limits              ONE row the OWNER inserts: the ceilings (hourly rate, per-session cap, daily cap, starts per day). The migration inserts NOTHING. With no row, no session can open (fail closed).
--                           A caller may ask for LOWER limits than the row; asking for higher ones is REFUSED, never clamped. Every insert/update of the row is logged in gpu_event.
--   gpu_controller_lease    ONE row: who may operate the Pod now. Holder, fencing token (rises on every takeover), expiry on the DATABASE clock, and `recovered_fencing`
--                           (a new owner must finish crash recovery before it may open a session or send a start).
--   gpu_session             one GPU session = one start decision. The budget is RESERVED here before any start is authorized. At most ONE open session exists (unique index).
--   gpu_event               append-only log (an UPDATE or DELETE raises).
--   gpu_start_attempt       one row per start step (authorized / confirmed / refused / unknown / applied / not_applied), written by the functions only.
--   gpu_action              durable INTENT for every provider call (start / stop): intended -> authorized -> confirmed | failed | unknown -> applied | not_applied. At most one
--                           unresolved action per Pod (unique index): an unknown result is reconciled with a read-only status check, never retried blindly.
-- Every writing function takes (holder, fencing token) and checks them against the lease row INSIDE its own transaction while holding that row's lock. A controller that lost the lease
-- (expired, taken over, released) is rejected, so it can no longer change durable state. This does NOT stop a delayed HTTP request that was already on its way to the provider:
-- RunPod offers no conditional or idempotent start/stop. That limit and the reconciliation that bounds it are documented in docs/GPU_LEDGER.md.
-- All times are epoch seconds from the database clock (public.mytrend_now(), defined in 001), never from a controller's clock. Daily accounting uses the UTC day.
-- The controller role can only EXECUTE the functions listed at the end; it has no table privilege at all.

DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'mytrend_controller') THEN
    CREATE ROLE mytrend_controller LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 5;
  END IF;
END $$;

-- ---------------------------------------------------------------- tables
CREATE TABLE IF NOT EXISTS public.gpu_limits (
  id                    smallint PRIMARY KEY CHECK (id = 1),
  rate_ceiling_per_hour numeric(10,4) NOT NULL CHECK (rate_ceiling_per_hour > 0),
  session_cap_usd       numeric(10,4) NOT NULL CHECK (session_cap_usd > 0),
  daily_cap_usd         numeric(10,4) NOT NULL CHECK (daily_cap_usd > 0),
  max_starts_per_day    integer       NOT NULL CHECK (max_starts_per_day > 0),
  set_at                double precision NOT NULL DEFAULT public.mytrend_now(),
  CHECK (session_cap_usd <= daily_cap_usd)
);

CREATE TABLE IF NOT EXISTS public.gpu_controller_lease (
  name              text PRIMARY KEY CHECK (name = 'gpu-controller'),
  holder            text,
  fencing_token     bigint NOT NULL DEFAULT 0 CHECK (fencing_token >= 0),
  lease_until       double precision,
  heartbeat_at      double precision,
  recovered_fencing bigint NOT NULL DEFAULT 0
);
INSERT INTO public.gpu_controller_lease (name) VALUES ('gpu-controller') ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS public.gpu_session (
  id                bigserial PRIMARY KEY,
  pod_id            text NOT NULL CHECK (pod_id ~ '^[a-z0-9]{6,32}$'),
  controller_id     text NOT NULL,
  fencing_token     bigint NOT NULL,
  state             text NOT NULL CHECK (state IN ('starting','initializing','active','draining','stopping','ended','abandoned')),
  rate_usd_per_hour numeric(10,4) NOT NULL CHECK (rate_usd_per_hour > 0),
  reserved_usd      numeric(10,4) NOT NULL CHECK (reserved_usd >= 0),
  started_at        double precision NOT NULL,
  ready_at          double precision,
  stop_requested_at double precision,
  ended_at          double precision,
  end_reason        text CHECK (end_reason IS NULL OR length(end_reason) <= 200),
  jobs_started      integer NOT NULL DEFAULT 0 CHECK (jobs_started >= 0),
  jobs_done         integer NOT NULL DEFAULT 0 CHECK (jobs_done >= 0),
  est_cost_usd      numeric(10,4),          -- elapsed time x rate, an ESTIMATE
  billed_cost_usd   numeric(10,4),          -- entered by the owner from the provider's bill; never used for any limit
  CHECK (state NOT IN ('ended','abandoned') OR ended_at IS NOT NULL)
);
-- At most one open session, whatever the application code does.
CREATE UNIQUE INDEX IF NOT EXISTS uq_gpu_one_open_session ON public.gpu_session ((1)) WHERE state NOT IN ('ended','abandoned');
CREATE INDEX IF NOT EXISTS ix_gpu_session_started ON public.gpu_session (started_at);

CREATE TABLE IF NOT EXISTS public.gpu_event (
  id            bigserial PRIMARY KEY,
  ts            double precision NOT NULL DEFAULT public.mytrend_now(),
  session_id    bigint REFERENCES public.gpu_session (id),
  kind          text NOT NULL CHECK (kind ~ '^[a-z_]{1,40}$'),
  holder        text,
  fencing_token bigint,
  detail        text CHECK (detail IS NULL OR length(detail) <= 300)
);
CREATE INDEX IF NOT EXISTS ix_gpu_event_ts ON public.gpu_event (ts);

CREATE OR REPLACE FUNCTION public.gpu_event_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'gpu_event is append-only'; END $$;
DROP TRIGGER IF EXISTS gpu_event_no_change ON public.gpu_event;
CREATE TRIGGER gpu_event_no_change BEFORE UPDATE OR DELETE ON public.gpu_event FOR EACH ROW EXECUTE FUNCTION public.gpu_event_append_only();

CREATE TABLE IF NOT EXISTS public.gpu_action (
  id            bigserial PRIMARY KEY,
  session_id    bigint REFERENCES public.gpu_session (id),
  pod_id        text NOT NULL CHECK (pod_id ~ '^[a-z0-9]{6,32}$'),
  kind          text NOT NULL CHECK (kind IN ('start','stop')),
  holder        text NOT NULL,
  fencing_token bigint NOT NULL,
  state         text NOT NULL CHECK (state IN ('intended','authorized','confirmed','failed','unknown','applied','not_applied','expired')),
  created_at    double precision NOT NULL,
  not_after     double precision NOT NULL,           -- an intent that is not authorized by then is void
  authorized_at double precision,
  deadline      double precision,                    -- the authorized provider call must be over by then (the caller's HTTP timeout is shorter than the remaining lease)
  resolved_at   double precision,
  detail        text CHECK (detail IS NULL OR length(detail) <= 300)
);
-- At most one unresolved provider action per Pod: no second start/stop can even be intended until an unknown result was reconciled.
CREATE UNIQUE INDEX IF NOT EXISTS uq_gpu_one_unresolved_action ON public.gpu_action (pod_id) WHERE state IN ('intended','authorized','unknown');

CREATE TABLE IF NOT EXISTS public.gpu_start_attempt (
  id         bigserial PRIMARY KEY,
  ts         double precision NOT NULL DEFAULT public.mytrend_now(),
  session_id bigint REFERENCES public.gpu_session (id),
  action_id  bigint REFERENCES public.gpu_action (id),
  pod_id     text NOT NULL,
  outcome    text NOT NULL CHECK (outcome IN ('authorized','confirmed','refused','unknown','applied','not_applied')),
  reason     text CHECK (reason IS NULL OR length(reason) <= 200)
);

-- Every change of the limits row is logged (a raise must be visible in the event log).
CREATE OR REPLACE FUNCTION public.gpu_limits_audit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO public.gpu_event (kind, detail)
  VALUES ('limits_changed', left(format('rate %s session %s daily %s starts %s', NEW.rate_ceiling_per_hour, NEW.session_cap_usd, NEW.daily_cap_usd, NEW.max_starts_per_day), 300));
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS gpu_limits_audit ON public.gpu_limits;
CREATE TRIGGER gpu_limits_audit AFTER INSERT OR UPDATE ON public.gpu_limits FOR EACH ROW EXECUTE FUNCTION public.gpu_limits_audit();

-- ---------------------------------------------------------------- internal helpers (not granted to the controller)
CREATE OR REPLACE FUNCTION public.gpu_day_start(p_t double precision) RETURNS double precision
  LANGUAGE sql IMMUTABLE AS $$ SELECT floor(p_t / 86400.0) * 86400.0 $$;

-- ESTIMATED spend inside the UTC day starting at p_day_start: every session's overlap with the day x its rate; an open session counts up to p_now.
CREATE OR REPLACE FUNCTION public.gpu_spend_in_day(p_day_start double precision, p_now double precision) RETURNS numeric
  LANGUAGE sql STABLE AS $$
  SELECT coalesce(sum(greatest(0::double precision, least(coalesce(s.ended_at, p_now), p_day_start + 86400.0) - greatest(s.started_at, p_day_start)) / 3600.0 * s.rate_usd_per_hour::double precision), 0)::numeric
    FROM public.gpu_session s $$;

CREATE OR REPLACE FUNCTION public.gpu_log(p_session bigint, p_kind text, p_holder text, p_fencing bigint, p_detail text) RETURNS void
  LANGUAGE sql AS $$ INSERT INTO public.gpu_event (session_id, kind, holder, fencing_token, detail) VALUES (p_session, p_kind, p_holder, p_fencing, left(p_detail, 300)) $$;

-- Locks the lease row and says whether (holder, token) is the CURRENT, UNEXPIRED owner with at least p_min_remaining seconds left. The row lock lasts to the end of the caller's
-- transaction, so every writer is serialized behind it.
CREATE OR REPLACE FUNCTION public.gpu_lease_ok(p_holder text, p_fencing bigint, p_min_remaining double precision) RETURNS boolean
  LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
DECLARE l public.gpu_controller_lease%ROWTYPE; t double precision := public.mytrend_now();
BEGIN
  SELECT * INTO l FROM public.gpu_controller_lease WHERE name = 'gpu-controller' FOR UPDATE;
  RETURN FOUND AND l.holder IS NOT NULL AND l.holder = p_holder AND l.fencing_token = p_fencing AND l.lease_until IS NOT NULL AND l.lease_until - t > p_min_remaining;
END $$;

-- ---------------------------------------------------------------- the lease
CREATE OR REPLACE FUNCTION public.gpu_acquire_lease(p_holder text, p_ttl_s double precision) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE l public.gpu_controller_lease%ROWTYPE; t double precision := public.mytrend_now(); new_tok bigint;
BEGIN
  IF p_holder IS NULL OR p_holder !~ '^[A-Za-z0-9_.:-]{8,64}$' OR p_ttl_s IS NULL OR p_ttl_s < 1 OR p_ttl_s > 3600 THEN
    RETURN jsonb_build_object('ok', false, 'reason', 'bad_argument');
  END IF;
  SELECT * INTO l FROM public.gpu_controller_lease WHERE name = 'gpu-controller' FOR UPDATE;
  IF NOT FOUND THEN RETURN jsonb_build_object('ok', false, 'reason', 'no_lease_row'); END IF;
  IF l.holder = p_holder AND l.lease_until IS NOT NULL AND l.lease_until > t THEN            -- the same live holder asks again: extend, keep the token
    UPDATE public.gpu_controller_lease SET lease_until = t + p_ttl_s, heartbeat_at = t WHERE name = 'gpu-controller';
    RETURN jsonb_build_object('ok', true, 'fencing', l.fencing_token, 'lease_until', t + p_ttl_s, 'takeover', false);
  END IF;
  IF l.lease_until IS NULL OR l.lease_until <= t THEN                                          -- free or expired: take it with a HIGHER token
    new_tok := l.fencing_token + 1;
    UPDATE public.gpu_controller_lease SET holder = p_holder, fencing_token = new_tok, lease_until = t + p_ttl_s, heartbeat_at = t WHERE name = 'gpu-controller';
    PERFORM public.gpu_log(NULL, 'lease_acquired', p_holder, new_tok, CASE WHEN l.holder IS NULL THEN 'first holder' ELSE 'takeover' END);
    RETURN jsonb_build_object('ok', true, 'fencing', new_tok, 'lease_until', t + p_ttl_s, 'takeover', l.holder IS NOT NULL);
  END IF;
  RETURN jsonb_build_object('ok', false, 'reason', 'held', 'retry_after_s', round((l.lease_until - t)::numeric, 1));
END $$;

-- Renewal works only while the lease is still unexpired: after any gap the controller must acquire again (new token) and redo crash recovery.
CREATE OR REPLACE FUNCTION public.gpu_renew_lease(p_holder text, p_fencing bigint, p_ttl_s double precision) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t double precision := public.mytrend_now();
BEGIN
  IF p_ttl_s IS NULL OR p_ttl_s < 1 OR p_ttl_s > 3600 THEN RETURN jsonb_build_object('ok', false, 'reason', 'bad_argument'); END IF;
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, 0) THEN RETURN jsonb_build_object('ok', false, 'reason', 'stale_lease'); END IF;
  UPDATE public.gpu_controller_lease SET lease_until = t + p_ttl_s, heartbeat_at = t WHERE name = 'gpu-controller';
  RETURN jsonb_build_object('ok', true, 'lease_until', t + p_ttl_s);
END $$;

-- A clean shutdown: the lease expires NOW so a successor does not wait. The token stays; the successor gets a higher one.
CREATE OR REPLACE FUNCTION public.gpu_release_lease(p_holder text, p_fencing bigint) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t double precision := public.mytrend_now();
BEGIN
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, 0) THEN RETURN jsonb_build_object('ok', false, 'reason', 'stale_lease'); END IF;
  UPDATE public.gpu_controller_lease SET lease_until = t WHERE name = 'gpu-controller';
  PERFORM public.gpu_log(NULL, 'lease_released', p_holder, p_fencing, NULL);
  RETURN jsonb_build_object('ok', true);
END $$;

-- Crash recovery is complete: no unresolved provider action exists and every open session belongs to this lease generation (adopted). Only then may a session open.
CREATE OR REPLACE FUNCTION public.gpu_mark_recovered(p_holder text, p_fencing bigint) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, 0) THEN RETURN jsonb_build_object('ok', false, 'reason', 'stale_lease'); END IF;
  IF EXISTS (SELECT 1 FROM public.gpu_action WHERE state IN ('intended','authorized','unknown')) THEN RETURN jsonb_build_object('ok', false, 'reason', 'actions_pending'); END IF;
  IF EXISTS (SELECT 1 FROM public.gpu_session WHERE state NOT IN ('ended','abandoned') AND fencing_token <> p_fencing) THEN RETURN jsonb_build_object('ok', false, 'reason', 'sessions_unadopted'); END IF;
  UPDATE public.gpu_controller_lease SET recovered_fencing = p_fencing WHERE name = 'gpu-controller';
  PERFORM public.gpu_log(NULL, 'recovery_done', p_holder, p_fencing, NULL);
  RETURN jsonb_build_object('ok', true);
END $$;

-- ---------------------------------------------------------------- read-only status (no lease needed; no secret in it)
CREATE OR REPLACE FUNCTION public.gpu_budget_status() RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t double precision := public.mytrend_now(); d0 double precision; lim public.gpu_limits%ROWTYPE; l public.gpu_controller_lease%ROWTYPE; s public.gpu_session%ROWTYPE; starts integer;
BEGIN
  d0 := public.gpu_day_start(t);
  SELECT * INTO lim FROM public.gpu_limits WHERE id = 1;
  SELECT * INTO l FROM public.gpu_controller_lease WHERE name = 'gpu-controller';
  SELECT * INTO s FROM public.gpu_session WHERE state NOT IN ('ended','abandoned') LIMIT 1;
  SELECT count(*)::integer INTO starts FROM public.gpu_session WHERE started_at >= d0 AND started_at < d0 + 86400.0;
  RETURN jsonb_build_object(
    'now', t, 'day_start', d0, 'spent_usd', public.gpu_spend_in_day(d0, t), 'starts_today', starts,
    'limits', CASE WHEN lim.id IS NULL THEN NULL ELSE jsonb_build_object('rate_ceiling_per_hour', lim.rate_ceiling_per_hour, 'session_cap_usd', lim.session_cap_usd, 'daily_cap_usd', lim.daily_cap_usd, 'max_starts_per_day', lim.max_starts_per_day) END,
    'lease', jsonb_build_object('fencing', l.fencing_token, 'held', l.lease_until IS NOT NULL AND l.lease_until > t, 'remaining_s', CASE WHEN l.lease_until IS NULL THEN NULL ELSE round((l.lease_until - t)::numeric, 1) END, 'recovered_fencing', l.recovered_fencing),
    'open_session', CASE WHEN s.id IS NULL THEN NULL ELSE jsonb_build_object('id', s.id, 'pod_id', s.pod_id, 'state', s.state, 'fencing', s.fencing_token, 'rate', s.rate_usd_per_hour, 'reserved_usd', s.reserved_usd, 'started_at', s.started_at) END);
END $$;

-- ---------------------------------------------------------------- sessions and the budget reservation
-- The budget is reserved HERE, before any start is authorized. The caller asks for limits; they must not exceed the owner's ceilings (refused, not clamped).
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

-- Crash recovery: the new owner takes over an open session of an EARLIER controller (only an open one, only with a lower token).
CREATE OR REPLACE FUNCTION public.gpu_adopt_session(p_holder text, p_fencing bigint, p_session bigint) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE s public.gpu_session%ROWTYPE;
BEGIN
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, 0) THEN RETURN jsonb_build_object('ok', false, 'reason', 'stale_lease'); END IF;
  SELECT * INTO s FROM public.gpu_session WHERE id = p_session FOR UPDATE;
  IF NOT FOUND THEN RETURN jsonb_build_object('ok', false, 'reason', 'no_session'); END IF;
  IF s.state IN ('ended','abandoned') THEN RETURN jsonb_build_object('ok', false, 'reason', 'session_closed'); END IF;
  IF s.fencing_token >= p_fencing THEN RETURN jsonb_build_object('ok', false, 'reason', 'not_older'); END IF;
  UPDATE public.gpu_session SET controller_id = p_holder, fencing_token = p_fencing WHERE id = s.id;
  PERFORM public.gpu_log(s.id, 'session_adopted', p_holder, p_fencing, format('from token %s', s.fencing_token));
  RETURN jsonb_build_object('ok', true, 'state', s.state);
END $$;

CREATE OR REPLACE FUNCTION public.gpu_note_job(p_holder text, p_fencing bigint, p_session bigint, p_kind text) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE s public.gpu_session%ROWTYPE;
BEGIN
  IF p_kind NOT IN ('started','done') THEN RETURN jsonb_build_object('ok', false, 'reason', 'bad_argument'); END IF;
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, 0) THEN RETURN jsonb_build_object('ok', false, 'reason', 'stale_lease'); END IF;
  SELECT * INTO s FROM public.gpu_session WHERE id = p_session FOR UPDATE;
  IF NOT FOUND THEN RETURN jsonb_build_object('ok', false, 'reason', 'no_session'); END IF;
  IF s.fencing_token <> p_fencing OR s.state IN ('ended','abandoned') THEN RETURN jsonb_build_object('ok', false, 'reason', 'not_owner'); END IF;
  UPDATE public.gpu_session SET jobs_started = jobs_started + (p_kind = 'started')::int, jobs_done = jobs_done + (p_kind = 'done')::int WHERE id = s.id;
  RETURN jsonb_build_object('ok', true);
END $$;

CREATE OR REPLACE FUNCTION public.gpu_record_event(p_holder text, p_fencing bigint, p_session bigint, p_kind text, p_detail text) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF p_kind IS NULL OR p_kind !~ '^[a-z_]{1,40}$' THEN RETURN jsonb_build_object('ok', false, 'reason', 'bad_argument'); END IF;
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, 0) THEN RETURN jsonb_build_object('ok', false, 'reason', 'stale_lease'); END IF;
  IF p_session IS NOT NULL AND NOT EXISTS (SELECT 1 FROM public.gpu_session WHERE id = p_session) THEN RETURN jsonb_build_object('ok', false, 'reason', 'no_session'); END IF;
  PERFORM public.gpu_log(p_session, p_kind, p_holder, p_fencing, p_detail);
  RETURN jsonb_build_object('ok', true);
END $$;

-- ---------------------------------------------------------------- durable action intents (the provider call itself happens in the controller, between authorize and resolve)
-- A stop may be intended without finished recovery (stopping is the safe direction); a start may not.
CREATE OR REPLACE FUNCTION public.gpu_intend_action(p_holder text, p_fencing bigint, p_session bigint, p_pod_id text, p_kind text, p_ttl_s double precision) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t double precision := public.mytrend_now(); l public.gpu_controller_lease%ROWTYPE; s public.gpu_session%ROWTYPE; a public.gpu_action%ROWTYPE; aid bigint;
BEGIN
  IF p_kind NOT IN ('start','stop') OR p_pod_id IS NULL OR p_pod_id !~ '^[a-z0-9]{6,32}$' OR p_ttl_s IS NULL OR p_ttl_s < 1 OR p_ttl_s > 600 THEN
    RETURN jsonb_build_object('ok', false, 'reason', 'bad_argument');
  END IF;
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, 0) THEN RETURN jsonb_build_object('ok', false, 'reason', 'stale_lease'); END IF;
  SELECT * INTO l FROM public.gpu_controller_lease WHERE name = 'gpu-controller';
  IF p_kind = 'start' AND l.recovered_fencing <> p_fencing THEN RETURN jsonb_build_object('ok', false, 'reason', 'recovery_pending'); END IF;
  SELECT * INTO a FROM public.gpu_action WHERE pod_id = p_pod_id AND state IN ('intended','authorized','unknown') LIMIT 1;
  IF FOUND THEN RETURN jsonb_build_object('ok', false, 'reason', 'action_pending', 'action_id', a.id, 'kind', a.kind, 'state', a.state); END IF;
  IF p_session IS NOT NULL THEN
    SELECT * INTO s FROM public.gpu_session WHERE id = p_session FOR UPDATE;
    IF NOT FOUND THEN RETURN jsonb_build_object('ok', false, 'reason', 'no_session'); END IF;
    IF s.pod_id <> p_pod_id OR s.fencing_token <> p_fencing OR s.state IN ('ended','abandoned') THEN RETURN jsonb_build_object('ok', false, 'reason', 'bad_session_state'); END IF;
    IF p_kind = 'start' AND s.state <> 'starting' THEN RETURN jsonb_build_object('ok', false, 'reason', 'bad_session_state'); END IF;
    IF p_kind = 'stop' AND s.state <> 'stopping' THEN RETURN jsonb_build_object('ok', false, 'reason', 'bad_session_state'); END IF;
  ELSE
    IF p_kind = 'start' THEN RETURN jsonb_build_object('ok', false, 'reason', 'bad_session_state'); END IF;               -- a start always belongs to a session with a reserved budget
    IF EXISTS (SELECT 1 FROM public.gpu_session WHERE state NOT IN ('ended','abandoned')) THEN RETURN jsonb_build_object('ok', false, 'reason', 'session_open'); END IF;
  END IF;
  BEGIN
    INSERT INTO public.gpu_action (session_id, pod_id, kind, holder, fencing_token, state, created_at, not_after)
    VALUES (p_session, p_pod_id, p_kind, p_holder, p_fencing, 'intended', t, t + p_ttl_s) RETURNING id INTO aid;
  EXCEPTION WHEN unique_violation THEN
    RETURN jsonb_build_object('ok', false, 'reason', 'action_pending');
  END;
  PERFORM public.gpu_log(p_session, 'action_intended', p_holder, p_fencing, format('%s #%s', p_kind, aid));
  RETURN jsonb_build_object('ok', true, 'action_id', aid, 'not_after', t + p_ttl_s);
END $$;

-- Authorize-before-send: succeeds only if the caller STILL owns the lease with at least (call timeout + margin) seconds left, so a call made with that timeout is over before the lease can be taken over.
CREATE OR REPLACE FUNCTION public.gpu_authorize_action(p_holder text, p_fencing bigint, p_action bigint, p_call_timeout_s double precision, p_margin_s double precision) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t double precision := public.mytrend_now(); a public.gpu_action%ROWTYPE; s public.gpu_session%ROWTYPE;
BEGIN
  IF p_call_timeout_s IS NULL OR p_call_timeout_s < 1 OR p_call_timeout_s > 120 OR p_margin_s IS NULL OR p_margin_s < 0 OR p_margin_s > 120 THEN
    RETURN jsonb_build_object('ok', false, 'reason', 'bad_argument');
  END IF;
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, 0) THEN RETURN jsonb_build_object('ok', false, 'reason', 'stale_lease'); END IF;
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, p_call_timeout_s + p_margin_s) THEN RETURN jsonb_build_object('ok', false, 'reason', 'lease_too_short'); END IF;
  SELECT * INTO a FROM public.gpu_action WHERE id = p_action FOR UPDATE;
  IF NOT FOUND THEN RETURN jsonb_build_object('ok', false, 'reason', 'no_action'); END IF;
  IF a.fencing_token <> p_fencing OR a.state <> 'intended' THEN RETURN jsonb_build_object('ok', false, 'reason', 'bad_state', 'state', a.state); END IF;
  IF t > a.not_after THEN
    UPDATE public.gpu_action SET state = 'expired', resolved_at = t, detail = 'intent not authorized in time' WHERE id = a.id;
    PERFORM public.gpu_log(a.session_id, 'action_expired', p_holder, p_fencing, a.kind || ' #' || a.id);
    RETURN jsonb_build_object('ok', false, 'reason', 'expired');
  END IF;
  IF a.session_id IS NOT NULL THEN
    SELECT * INTO s FROM public.gpu_session WHERE id = a.session_id FOR UPDATE;
    IF s.state IN ('ended','abandoned') OR (a.kind = 'start' AND s.state <> 'starting') OR (a.kind = 'stop' AND s.state <> 'stopping') THEN
      UPDATE public.gpu_action SET state = 'expired', resolved_at = t, detail = 'session changed before authorization' WHERE id = a.id;
      RETURN jsonb_build_object('ok', false, 'reason', 'session_changed');
    END IF;
  END IF;
  UPDATE public.gpu_action SET state = 'authorized', authorized_at = t, deadline = t + p_call_timeout_s WHERE id = a.id;
  IF a.kind = 'start' THEN
    INSERT INTO public.gpu_start_attempt (session_id, action_id, pod_id, outcome) VALUES (a.session_id, a.id, a.pod_id, 'authorized');
  END IF;
  PERFORM public.gpu_log(a.session_id, 'action_authorized', p_holder, p_fencing, a.kind || ' #' || a.id);
  RETURN jsonb_build_object('ok', true, 'deadline', t + p_call_timeout_s, 'lease_remaining_s', round(((SELECT lease_until FROM public.gpu_controller_lease WHERE name = 'gpu-controller') - t)::numeric, 1));
END $$;

-- The controller reports what the provider answered: confirmed, failed (a definite refusal: nothing happened) or unknown (timeout, network, 5xx, any answer that does not prove the effect).
CREATE OR REPLACE FUNCTION public.gpu_resolve_action(p_holder text, p_fencing bigint, p_action bigint, p_outcome text, p_detail text) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t double precision := public.mytrend_now(); a public.gpu_action%ROWTYPE;
BEGIN
  IF p_outcome NOT IN ('confirmed','failed','unknown') THEN RETURN jsonb_build_object('ok', false, 'reason', 'bad_argument'); END IF;
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, 0) THEN RETURN jsonb_build_object('ok', false, 'reason', 'stale_lease'); END IF;
  SELECT * INTO a FROM public.gpu_action WHERE id = p_action FOR UPDATE;
  IF NOT FOUND THEN RETURN jsonb_build_object('ok', false, 'reason', 'no_action'); END IF;
  IF a.fencing_token <> p_fencing OR a.state <> 'authorized' THEN RETURN jsonb_build_object('ok', false, 'reason', 'bad_state', 'state', a.state); END IF;
  UPDATE public.gpu_action SET state = p_outcome, resolved_at = CASE WHEN p_outcome = 'unknown' THEN NULL ELSE t END, detail = left(p_detail, 300) WHERE id = a.id;
  IF a.kind = 'start' THEN
    INSERT INTO public.gpu_start_attempt (session_id, action_id, pod_id, outcome, reason)
    VALUES (a.session_id, a.id, a.pod_id, CASE p_outcome WHEN 'failed' THEN 'refused' ELSE p_outcome END, left(p_detail, 200));
  END IF;
  PERFORM public.gpu_log(a.session_id, 'action_' || p_outcome, p_holder, p_fencing, a.kind || ' #' || a.id);
  RETURN jsonb_build_object('ok', true, 'state', p_outcome);
END $$;

-- Reconciliation of an UNKNOWN action from a read-only status check done by the caller: applied, not_applied, or pending (not decided yet: nothing changes).
CREATE OR REPLACE FUNCTION public.gpu_reconcile_action(p_holder text, p_fencing bigint, p_action bigint, p_verdict text, p_detail text) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t double precision := public.mytrend_now(); a public.gpu_action%ROWTYPE;
BEGIN
  IF p_verdict NOT IN ('applied','not_applied','pending') THEN RETURN jsonb_build_object('ok', false, 'reason', 'bad_argument'); END IF;
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, 0) THEN RETURN jsonb_build_object('ok', false, 'reason', 'stale_lease'); END IF;
  SELECT * INTO a FROM public.gpu_action WHERE id = p_action FOR UPDATE;
  IF NOT FOUND THEN RETURN jsonb_build_object('ok', false, 'reason', 'no_action'); END IF;
  IF a.state <> 'unknown' THEN RETURN jsonb_build_object('ok', false, 'reason', 'bad_state', 'state', a.state); END IF;
  IF p_verdict = 'pending' THEN
    PERFORM public.gpu_log(a.session_id, 'reconcile_pending', p_holder, p_fencing, left(a.kind || ' #' || a.id || ' ' || coalesce(p_detail, ''), 300));
    RETURN jsonb_build_object('ok', true, 'state', 'unknown');
  END IF;
  UPDATE public.gpu_action SET state = p_verdict, resolved_at = t, detail = left(p_detail, 300) WHERE id = a.id;
  IF a.kind = 'start' THEN
    INSERT INTO public.gpu_start_attempt (session_id, action_id, pod_id, outcome, reason) VALUES (a.session_id, a.id, a.pod_id, p_verdict, left(p_detail, 200));
  END IF;
  PERFORM public.gpu_log(a.session_id, 'action_' || p_verdict, p_holder, p_fencing, a.kind || ' #' || a.id);
  RETURN jsonb_build_object('ok', true, 'state', p_verdict);
END $$;

-- First step of recovery: an action an EARLIER controller authorized and never reported (its deadline passed or its token is older) is UNKNOWN (it may or may not have reached the provider);
-- an intent that was never authorized is void. Returns the unknown actions that need a read-only status check.
CREATE OR REPLACE FUNCTION public.gpu_recover_actions(p_holder text, p_fencing bigint) RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE t double precision := public.mytrend_now(); res jsonb; n1 integer; n2 integer;
BEGIN
  IF NOT public.gpu_lease_ok(p_holder, p_fencing, 0) THEN RETURN jsonb_build_object('ok', false, 'reason', 'stale_lease'); END IF;
  UPDATE public.gpu_action SET state = 'unknown', detail = 'authorized by an earlier owner and never reported'
   WHERE state = 'authorized' AND (deadline < t OR fencing_token < p_fencing);
  GET DIAGNOSTICS n1 = ROW_COUNT;
  UPDATE public.gpu_action SET state = 'expired', resolved_at = t, detail = 'intent never authorized'
   WHERE state = 'intended' AND (not_after < t OR fencing_token < p_fencing);
  GET DIAGNOSTICS n2 = ROW_COUNT;
  SELECT coalesce(jsonb_agg(jsonb_build_object('id', id, 'kind', kind, 'pod_id', pod_id, 'session_id', session_id, 'authorized_at', authorized_at) ORDER BY id), '[]'::jsonb) INTO res
    FROM public.gpu_action WHERE state = 'unknown';
  IF n1 + n2 > 0 THEN                                                                           -- logged only when something changed: the controller calls this every tick
    PERFORM public.gpu_log(NULL, 'actions_recovered', p_holder, p_fencing, format('%s changed, %s unknown', n1 + n2, jsonb_array_length(res)));
  END IF;
  RETURN jsonb_build_object('ok', true, 'unknown', res);
END $$;

-- ---------------------------------------------------------------- alert source: an open session while nobody holds the lease (read by the owner / a watchdog with an admin-granted role)
CREATE OR REPLACE VIEW public.gpu_open_without_lease AS
  SELECT s.id AS session_id, s.pod_id, s.state, s.started_at, l.lease_until, public.mytrend_now() - l.lease_until AS lease_expired_for_s
    FROM public.gpu_session s CROSS JOIN public.gpu_controller_lease l
   WHERE s.state NOT IN ('ended','abandoned') AND (l.lease_until IS NULL OR l.lease_until < public.mytrend_now());

-- ---------------------------------------------------------------- privileges: the controller role gets EXECUTE on the public functions and NOTHING else
DO $$
DECLARE r record; pub text[] := ARRAY['gpu_acquire_lease','gpu_renew_lease','gpu_release_lease','gpu_mark_recovered','gpu_budget_status','gpu_open_session','gpu_set_session_state',
                                      'gpu_adopt_session','gpu_note_job','gpu_record_event','gpu_intend_action','gpu_authorize_action','gpu_resolve_action','gpu_reconcile_action','gpu_recover_actions'];
BEGIN
  FOR r IN SELECT p.oid::regprocedure AS sig, p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'public' AND p.proname LIKE 'gpu\_%' LOOP
    EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', r.sig);
    IF r.proname = ANY (pub) THEN EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO mytrend_controller', r.sig); END IF;
  END LOOP;
  FOR r IN SELECT unnest(ARRAY['gpu_limits','gpu_controller_lease','gpu_session','gpu_event','gpu_start_attempt','gpu_action','gpu_open_without_lease']) AS t LOOP
    EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC', r.t);
    EXECUTE format('REVOKE ALL ON TABLE public.%I FROM mytrend_controller', r.t);
    IF r.t <> 'gpu_open_without_lease' THEN
      EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', r.t);              -- no policy = no row visible to any role that is not the owner (defence in depth next to the REVOKEs)
    END IF;
  END LOOP;
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN
    FOR r IN SELECT p.oid::regprocedure AS sig FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'public' AND p.proname LIKE 'gpu\_%' LOOP
      EXECUTE format('REVOKE ALL ON FUNCTION %s FROM anon', r.sig);
    END LOOP;
    FOR r IN SELECT unnest(ARRAY['gpu_limits','gpu_controller_lease','gpu_session','gpu_event','gpu_start_attempt','gpu_action','gpu_open_without_lease']) AS t LOOP
      EXECUTE format('REVOKE ALL ON TABLE public.%I FROM anon', r.t);
    END LOOP;
  END IF;
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN
    FOR r IN SELECT p.oid::regprocedure AS sig FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'public' AND p.proname LIKE 'gpu\_%' LOOP
      EXECUTE format('REVOKE ALL ON FUNCTION %s FROM authenticated', r.sig);
    END LOOP;
    FOR r IN SELECT unnest(ARRAY['gpu_limits','gpu_controller_lease','gpu_session','gpu_event','gpu_start_attempt','gpu_action','gpu_open_without_lease']) AS t LOOP
      EXECUTE format('REVOKE ALL ON TABLE public.%I FROM authenticated', r.t);
    END LOOP;
  END IF;
END $$;

INSERT INTO public.mytrend_schema_version (version) VALUES (8) ON CONFLICT DO NOTHING;
