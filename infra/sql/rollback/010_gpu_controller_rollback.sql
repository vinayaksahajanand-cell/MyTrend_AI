-- ROLLBACK of infra/sql/010_gpu_controller.sql. Run by the OWNER with an admin connection ONLY. Lives in a subdirectory so scripts/db_migrate_check.py never lists it as a migration.
-- WARNING: dropping the tables ERASES the GPU spend history (gpu_session), which the daily budget is computed from. Without it the daily cap restarts from zero.
-- Before running: (1) STOP every hosted controller (a running controller will fail closed, but do not rely on that), (2) check the Pod is STOPPED in the provider console,
-- (3) export the tables if you want to keep them:  \copy public.gpu_session TO 'gpu_session.csv' CSV HEADER  (same for gpu_action, gpu_event, gpu_start_attempt, gpu_limits).
-- Safe order: functions and view first, then tables child-first. The role is NOT dropped (it may own a login someone still uses); drop it by hand if wanted: DROP ROLE mytrend_controller;

DROP VIEW IF EXISTS public.gpu_open_without_lease;
DROP FUNCTION IF EXISTS public.gpu_recover_actions(text, bigint);
DROP FUNCTION IF EXISTS public.gpu_reconcile_action(text, bigint, bigint, text, text);
DROP FUNCTION IF EXISTS public.gpu_resolve_action(text, bigint, bigint, text, text);
DROP FUNCTION IF EXISTS public.gpu_authorize_action(text, bigint, bigint, double precision, double precision);
DROP FUNCTION IF EXISTS public.gpu_intend_action(text, bigint, bigint, text, text, double precision);
DROP FUNCTION IF EXISTS public.gpu_record_event(text, bigint, bigint, text, text);
DROP FUNCTION IF EXISTS public.gpu_note_job(text, bigint, bigint, text);
DROP FUNCTION IF EXISTS public.gpu_adopt_session(text, bigint, bigint);
DROP FUNCTION IF EXISTS public.gpu_set_session_state(text, bigint, bigint, text, text);
DROP FUNCTION IF EXISTS public.gpu_open_session(text, bigint, text, numeric, numeric, numeric, integer, double precision, numeric);
DROP FUNCTION IF EXISTS public.gpu_budget_status();
DROP FUNCTION IF EXISTS public.gpu_mark_recovered(text, bigint);
DROP FUNCTION IF EXISTS public.gpu_release_lease(text, bigint);
DROP FUNCTION IF EXISTS public.gpu_renew_lease(text, bigint, double precision);
DROP FUNCTION IF EXISTS public.gpu_acquire_lease(text, double precision);
DROP FUNCTION IF EXISTS public.gpu_lease_ok(text, bigint, double precision);
DROP FUNCTION IF EXISTS public.gpu_log(bigint, text, text, bigint, text);
DROP FUNCTION IF EXISTS public.gpu_spend_in_day(double precision, double precision);
DROP FUNCTION IF EXISTS public.gpu_day_start(double precision);
DROP TABLE IF EXISTS public.gpu_start_attempt;
DROP TABLE IF EXISTS public.gpu_action;
DROP TRIGGER IF EXISTS gpu_event_no_change ON public.gpu_event;
DROP TABLE IF EXISTS public.gpu_event;
DROP TABLE IF EXISTS public.gpu_session;
DROP TABLE IF EXISTS public.gpu_controller_lease;
DROP TABLE IF EXISTS public.gpu_limits;
DROP FUNCTION IF EXISTS public.gpu_limits_audit();
DROP FUNCTION IF EXISTS public.gpu_event_append_only();
DELETE FROM public.mytrend_schema_version WHERE version = 8;
